"""Actual stopped graph and immutable summary request; no step or model send."""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_input import CompactionInputError
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_context import CompactionContextService
from devflow.runtime.compaction_requests import CompactionModelRequests
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.stopped_compaction import StoppedCompactionPreparation
from tests.runtime.test_stopped_compaction import _StoppedCompactionFixture
from tests.runtime import test_logical_preparation as logical_support


class CompactionRequestTests(_StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    async def request(self, units=None):
        if units is None:
            _, units = await self.original_units()
        return await self.preparation.prepare_request(self.position, unit_ids=units)

    def request_row(self):
        with self.db.snapshot() as connection:
            return connection.execute("SELECT * FROM compaction_model_requests").fetchone()

    async def test_original_request_is_durable_reentrant_and_keeps_task_and_step_ledgers(self):
        before = self.rows("runs", "workspace_claims", "graph_segments", "agent_role_requests",
                           "agent_role_configurations", "model_steps", "model_attempts", "run_events")
        result = await self.request()
        self.assertIsInstance(result, CompactionRequest)
        row = self.request_row()
        binding = loads(row["binding"])
        self.assertEqual(row["id"], result.summary_request.request_id)
        self.assertEqual(row["task_request_id"], result.original_request.request_id)
        self.assertEqual(sha256(row["binding"].encode()).hexdigest(), row["binding_hash"])
        self.assertEqual(result.decision_ref, "compaction_request_" + row["binding_hash"])
        self.assertEqual(binding["context_ref"], asdict(result.context_ref))
        self.assertEqual(binding["boundary"]["position"], loads(canonical_bytes(asdict(self.position))))
        with self.db.snapshot() as connection:
            context = connection.execute("SELECT * FROM compaction_contexts WHERE assembly_id=?", (row["id"],)).fetchone()
            original = loads(context["binding"])
            self.assertEqual(result.summary_request.purpose_ref, original["original"]["selection_id"])
            self.assertEqual(result.binding_sha256, context["binding_hash"])
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(before, self.rows(*before))
        committed = self.rows("compaction_model_requests", "generic_context_assemblies", "artifacts", "command_receipts")
        self.preparation = StoppedCompactionPreparation(self.coordinator, CompactionContextService(self.runtime))
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("republish")):
            self.assertEqual(await self.request(), result)
        self.assertEqual(committed, self.rows(*committed))
        self.assertEqual(await self.driver.inspect(), self.position)
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))

    async def test_changed_selection_refuses_without_replacing_the_request(self):
        _, units = await self.original_units()
        result = await self.request(units)
        before = self.rows("compaction_model_requests", "compaction_contexts", "model_steps", "model_attempts")
        with self.assertRaises(IdempotencyConflict):
            await self.request(units[:1])
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(before, self.rows(*before))
        self.assertEqual(await self.request(units), result)

    async def test_last_limit_does_not_register_a_summary_or_hide_the_original_limit(self):
        for identifier in ("previous_one", "previous_two"):
            role = logical_support.LogicalPreparationTests.role_request(self, identifier)
            await self.runtime.prepare_logical_model_step(self.identity, role)
        before = self.rows("model_steps", "model_attempts", "compaction_contexts", "compaction_model_requests", "artifacts")
        with patch.object(CompactionModelRequests, "_prepare", side_effect=AssertionError("prepare past limit")):
            limited = await self.request(("unused",))
            self.assertIsInstance(limited, ModelLoopLimit)
            self.assertEqual((limited.consumed_loops, limited.max_loops), (2, 2))
            self.assertEqual(await self.request(("unused",)), limited)
        self.assertEqual(before, self.rows(*before))

    async def test_registration_abort_rolls_back_only_new_request_and_faults_source_owner(self):
        _, units = await self.original_units()
        await self.preparation.prepare_compaction(self.position, unit_ids=units)
        before = self.rows("compaction_contexts", "model_steps", "model_attempts", "workspace_claims")
        with self.db.transaction() as tx:
            tx.execute("CREATE TRIGGER reject_summary_request AFTER INSERT ON compaction_model_requests "
                       "BEGIN SELECT RAISE(ABORT,'injected request storage failure'); END")
            tx.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            await self.request(units)
        self.assertIsNone(self.request_row())
        self.assertEqual(before, self.rows(*before))
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)

    async def test_late_source_change_before_registration_keeps_no_summary_request(self):
        _, units = await self.original_units()
        prepare = self.contexts._prepare

        def change(material):
            registered = prepare(material)
            self.runtime.inputs.guidance("loop", {"kind": "guidance", "text": "New original input"},
                                         idempotency_key="changed_before_summary")
            return registered

        with patch.object(self.contexts, "_prepare", side_effect=change):
            with self.assertRaises(AdmissionDenied):
                await self.request(units)
        self.assertIsNone(self.request_row())
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(self.rows("model_steps", "model_attempts"), {"model_steps": [], "model_attempts": []})

    async def test_original_binding_corruption_is_source_fault_and_not_rebuilt(self):
        _, units = await self.original_units()
        result = await self.request(units)
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_compaction_model_request")
            tx.execute("UPDATE compaction_model_requests SET binding='[]' WHERE id=?", (result.summary_request.request_id,))
            tx.commit()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("rebuild damaged request")):
            with self.assertRaisesRegex(StorageError, "COMPACTION_MODEL_REQUEST_CORRUPT"):
                await self.request(units)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.request_row()["binding"], "[]")
        self.assertTrue(self.coordinator._closed)

    async def test_cancelled_waiters_keep_original_registration_until_commit(self):
        _, units = await self.original_units()
        await self.preparation.prepare_compaction(self.position, unit_ids=units)
        entered, release = Event(), Event()
        execute = SqliteUnitOfWork.execute

        def blocking(tx, statement, parameters=()):
            cursor = execute(tx, statement, parameters)
            if statement.startswith("INSERT INTO compaction_model_requests"):
                entered.set()
                if not release.wait(20):
                    raise AssertionError("Registration barrier was not released")
            return cursor

        with patch.object(SqliteUnitOfWork, "execute", new=blocking):
            caller = asyncio.create_task(self.request(units))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                for _ in range(2):
                    owner.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Active registration lost its lifecycle owner")
                self.assertIsNone(self.request_row())
            finally:
                release.set()
                await asyncio.gather(caller, return_exceptions=True)
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.shield(owner)
        row = self.request_row()
        self.assertIsNotNone(row)
        result = await self.request(units)
        self.assertEqual(result.decision_ref, "compaction_request_" + row["binding_hash"])
        self.assertEqual(tuple(self.request_row()), tuple(row))
        self.assertEqual(self.rows("model_steps", "model_attempts"), {"model_steps": [], "model_attempts": []})

    async def test_sql_binding_and_immutability_and_old_send_gate_remain(self):
        result = await self.request()
        for statement in ("UPDATE compaction_model_requests SET binding_hash='" + "0" * 64 + "'",
                          "DELETE FROM compaction_model_requests"):
            with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
                tx.execute(statement)
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER retained_compaction_model_request")
            tx.execute("DELETE FROM compaction_model_requests")
            # The existing context cannot be rebound to another original task.
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute("INSERT INTO compaction_model_requests VALUES(?,?,?,?,?,?,?,?,?)", (
                    result.summary_request.request_id, self.identity.run_id, "foreign_task", "{}", "{}", "{}", "{}", "0" * 64, "now"))
        self.assertIsNotNone(self.request_row())
        _, units = await self.original_units()
        context = await self.preparation.prepare_compaction(self.position, unit_ids=units)
        with self.assertRaisesRegex(AdmissionDenied, "DISPATCH_NOT_ENABLED"):
            context.dispatch.require_sendable()
        self.assertEqual(self.rows("model_steps", "model_attempts"), {"model_steps": [], "model_attempts": []})

    async def test_invalid_unit_selection_is_not_a_storage_fault(self):
        with self.assertRaises(ValueError):
            await self.request(())
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertIsNone(self.request_row())
        self.assertIsInstance(await self.request(), CompactionRequest)


class CompactionRequestCapacityTests(_StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    history_padding = "x" * 34000

    async def test_whole_valid_material_over_capacity_preserves_health_and_original_request(self):
        original, units = await self.original_units()
        before = self.rows("runs", "workspace_claims", "model_steps", "model_attempts", "graph_segments",
                           "compaction_model_requests", "compaction_contexts")
        with self.assertRaises(CompactionInputError):
            await self.preparation.prepare_request(self.position, unit_ids=units)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.coordinator._closed)
        self.assertEqual(before, self.rows(*before))
        self.assertEqual(await self.prepare_original(), original)
