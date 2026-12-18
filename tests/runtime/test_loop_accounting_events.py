"""Actual activity/preparation producers commit new-mode accounting atomically."""

import sqlite3
import unittest

from contracts.accounting_events_v1 import decode_accounting_event, encode_accounting_event
from contracts.validation import loads
from devflow.infrastructure.sqlite.repositories.accounting import read_loop_accounting
from devflow.runtime.activity import RunActivityService
from devflow.application.common.errors import StorageError
from tests.runtime import test_logical_preparation as logical
from tests.runtime import test_loop_active_time as active


def events(database, run_id):
    with database.snapshot() as reader:
        rows = reader.execute("SELECT * FROM run_events WHERE run_id=? AND type='accounting.updated' ORDER BY seq",
                              (run_id,)).fetchall()
        return [dict(row) | {"payload": loads(row["payload"])} for row in rows]


class LoopActivityEventTests(unittest.TestCase):
    def setUp(self):
        self.f = active.LoopActiveTimeTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.failure = self.f.make_failure()
        self.activity = RunActivityService(self.f.scheduler, self.f.timer, coordinator=self.failure.coordinator,
                                          models=self.failure.models, tools=self.failure.tools)
        with self.f.db.transaction() as tx:
            self.activity.before_reservation(tx, self.f.identity)
            tx.commit()

    def test_activity_ticks_and_original_close_emit_once_without_legacy_time_limit(self):
        f = self.f
        initial = events(f.db, f.identity.run_id)
        self.assertEqual(len(initial), 1)
        self.assertEqual(initial[0]["payload"]["consumed"]["active_seconds"], 0)
        f.now += 10_000_125_000_000
        result = self.activity.checkpoint(f.identity)
        recorded = events(f.db, f.identity.run_id)
        self.assertEqual(len(recorded), 2)
        self.assertEqual(recorded[0], initial[0])
        self.assertEqual(recorded[-1]["payload"]["consumed"]["active_seconds"], 10_000.125)
        self.assertEqual(decode_accounting_event(encode_accounting_event(recorded[-1])), recorded[-1])
        self.assertEqual(self.activity.checkpoint(f.identity), result)
        self.assertEqual(events(f.db, f.identity.run_id), recorded)
        with f.db.transaction() as tx:
            self.activity.close_pause(tx, f.identity, {"original": "owner proof fixture"})
            tx.commit()
        closed = events(f.db, f.identity.run_id)
        self.assertEqual(len(closed), 3)
        with f.db.transaction() as tx:
            self.activity.close_pause(tx, f.identity, {"original": "owner proof fixture"})
            tx.commit()
        self.assertEqual(events(f.db, f.identity.run_id), closed)
        with f.db.snapshot() as reader:
            self.assertEqual(closed[-1]["payload"], read_loop_accounting(reader, f.identity.run_id))
            self.assertIsNone(reader.execute("SELECT 1 FROM run_events WHERE run_id=? AND type='budget.updated'",
                                             (f.identity.run_id,)).fetchone())
        self.assertEqual(f.health.snapshot().status, "healthy")

    def test_event_failure_rolls_back_elapsed_and_broadcasts_original_storage_fault(self):
        f = self.f
        before = f.snapshot()
        original_events = events(f.db, f.identity.run_id)
        with f.db.transaction() as tx:
            tx.execute("CREATE TRIGGER reject_new_accounting BEFORE INSERT ON run_events "
                       "WHEN NEW.schema_version=3 BEGIN SELECT RAISE(ABORT,'injected accounting failure'); END")
            tx.commit()
        f.now += 5_000_000_000
        with self.assertRaises(sqlite3.IntegrityError):
            self.activity.checkpoint(f.identity)
        self.assertEqual(f.snapshot(), before)
        self.assertEqual(events(f.db, f.identity.run_id), original_events)
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.failure.coordinator._closed)


class LogicalPreparationEventTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = logical.LogicalPreparationTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.setUp()

    async def test_original_step_receipt_and_event_count_once_without_limit_event_or_attempt(self):
        f = self.f
        first_request = f.role_request("role_one")
        first = await f.prepare(first_request)
        recorded = events(f.db, f.identity.run_id)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["payload"]["consumed"]["logical_steps"], 1)
        self.assertEqual(await f.prepare(first_request), first)
        self.assertEqual(events(f.db, f.identity.run_id), recorded)
        await f.prepare(f.role_request("role_two"))
        at_limit = events(f.db, f.identity.run_id)
        self.assertEqual([item["payload"]["consumed"]["logical_steps"] for item in at_limit], [1, 2])
        limit = await f.prepare(f.role_request("role_three"))
        self.assertEqual(limit.consumed_loops, 2)
        self.assertEqual(events(f.db, f.identity.run_id), at_limit)
        self.assertTrue(all(item["payload"]["consumed"]["model_attempts"] == 0 for item in at_limit))

    async def test_failed_event_cannot_commit_new_logical_step_or_receipt(self):
        f = self.f
        request = f.role_request("failed_event_role")
        with f.db.transaction() as tx:
            tx.execute("CREATE TRIGGER reject_prepared_event BEFORE INSERT ON run_events "
                       "WHEN NEW.schema_version=3 BEGIN SELECT RAISE(ABORT,'injected prepared failure'); END")
            tx.commit()
        with self.assertRaises((StorageError, sqlite3.DatabaseError)):
            await f.prepare(request)
        with f.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM model_steps WHERE run_id=?",
                                             (f.identity.run_id,)).fetchone()[0], 0)
            self.assertIsNone(reader.execute("SELECT 1 FROM command_receipts WHERE scope=?",
                                             ("logical_step:" + f.identity.run_id,)).fetchone())
        self.assertEqual(events(f.db, f.identity.run_id), [])
        self.assertEqual(f.health.snapshot().status, "storage_fault")
