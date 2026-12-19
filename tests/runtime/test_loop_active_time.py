"""Actual nullable-limit accounting without pretending a production Run exists."""

from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.failure import RunFailureService
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.runtime.tools import ReadOnlyToolGateway
from tests.runtime.loop_limits_support import insert_loop_run
from tests.runtime.support import RuntimeFixture
from tests.runtime import test_active_time as active


class LoopActiveTimeTests(RuntimeFixture, unittest.TestCase):
    apply = active.ActiveTimeTests.apply
    snapshot = active.ActiveTimeTests.snapshot
    close = active.ActiveTimeTests.close
    history = active.ActiveTimeTests.history

    def setUp(self):
        self.setup_runtime()
        template = self.new_run()
        run_id = insert_loop_run(self.db, template["id"])
        self.scheduler.clock = lambda: datetime(2040, 1, 1, tzinfo=timezone.utc)
        self.identity = self.scheduler.schedule(run_id)
        self.now = 100 * active.NS
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.now)
        self.timer.configure(self.identity)

    def test_unbounded_intervals_preserve_measurement_and_exclude_idle(self):
        self.assertIsNone(self.snapshot()["limit_ns"])
        self.timer.configure(self.identity)
        self.apply(self.timer.begin)
        self.now += 10_000 * active.NS
        self.apply(self.timer.require_available)
        first = self.apply(self.timer.checkpoint)
        self.assertEqual(first["total_ns"], 10_000 * active.NS)
        self.assertEqual(self.apply(self.timer.checkpoint), first)
        self.close()
        self.now += 1_000_000 * active.NS
        self.assertEqual(self.apply(self.timer.checkpoint)["total_ns"], first["total_ns"])
        self.apply(self.timer.begin)
        self.now += 5 * active.NS
        final = self.close("human")
        self.assertEqual(final["total_ns"], 10_005 * active.NS)
        self.assertIsNone(final["limit_ns"])
        self.assertEqual(len(self.history()), 2)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT active_seconds FROM budget_accounts WHERE run_id='loop'").fetchone()[0], 10_005)

    def test_rollback_and_foreign_owner_cannot_lose_or_rebase_time(self):
        self.apply(self.timer.begin)
        original = self.snapshot()
        self.now += 10_000 * active.NS
        self.close(commit=False)
        self.assertEqual(self.snapshot(), original)
        fresh = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.now)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_OWNER_LOST"):
            self.apply(fresh.require_available)
        self.now += active.NS
        self.assertEqual(self.close("terminal")["total_ns"], 10_001 * active.NS)
        with patch.object(self.timer, "_clock", side_effect=AssertionError("Closed receipt must not read clock")):
            self.close("terminal")

    def test_unbounded_does_not_remove_integer_overflow_protection(self):
        self.now = 0
        self.apply(self.timer.begin)
        self.now = active.MAX_NS - 10
        self.close()
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.now)
        self.now = 0
        self.apply(self.timer.begin)
        before = self.snapshot()
        self.now = 20
        for operation in (self.timer.checkpoint, self.timer.require_available):
            with self.subTest(operation=operation.__name__), self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_OVERFLOW"):
                self.apply(operation)
        self.assertEqual(self.snapshot(), before)

    def test_persisted_limit_must_match_original_policy(self):
        before = self.snapshot()
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_active_time_mode")
            tx.execute("UPDATE active_time_runs SET limit_ns=1 WHERE run_id='loop'")
            with self.assertRaisesRegex(StorageError, "ACTIVE_TIME_LIMIT_MISMATCH"):
                self.timer.snapshot(tx, self.identity)
        self.assertEqual(self.snapshot(), before)

    def make_failure(self):
        def unexpected(*args):
            raise AssertionError("Accounting cannot dispatch graph, provider or tool")
        coordinator = GraphCoordinator(self.scheduler, unexpected)
        models = ModelGateway(self.db, self.scheduler, self.store, unexpected,
                              source_check=unexpected, checkpoint_check=unexpected)
        tools = ReadOnlyToolGateway(self.scheduler, self.service, self.catalog_manager.metadata,
                                    self.store, bindings=())
        return RunFailureService(self.scheduler, self.store, coordinator=coordinator,
            models=models, tools=tools, projection_policy=ApprovalRedactionPolicy("loop-accounting-v1", 1))

    def test_removed_time_caps_cannot_create_failure_intent_or_stop_owner(self):
        failure = self.make_failure()
        self.apply(self.timer.begin)
        self.now += 10_000 * active.NS
        before = self.snapshot()
        with self.db.snapshot() as reader:
            original = "\n".join(reader.iterdump())
        for operation, code in ((failure.request_active_failure, "RUN_ACTIVE_TIME_NOT_CONFIGURED"),
                                (failure.request_deadline_failure, "RUN_DEADLINE_NOT_CONFIGURED")):
            with self.subTest(operation=operation.__name__), self.assertRaisesRegex(AdmissionDenied, code):
                operation(self.identity)
        with self.db.snapshot() as reader:
            self.assertEqual("\n".join(reader.iterdump()), original)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(failure.coordinator._closed)
        self.assertNotIn(self.identity, failure.models._stopped)
        self.assertNotIn(self.identity, failure.tools._stopped)
        self.assertEqual(self.close("terminal")["total_ns"], 10_000 * active.NS)

    def test_corrupt_source_still_broadcasts_failure(self):
        failure = self.make_failure()
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_configuration")
            tx.execute("UPDATE run_configurations SET config_hash=? WHERE run_id='loop'", ("0" * 64,))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "RUN_LIMITS_CORRUPT"):
            failure.request_deadline_failure(self.identity)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(failure.coordinator._closed)
        self.assertTrue(failure.models._closed)
        self.assertTrue(failure.tools._closed)


if __name__ == "__main__":
    unittest.main()
