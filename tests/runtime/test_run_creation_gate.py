"""Run creation uses the same maintenance and storage health boundaries."""

from concurrent.futures import ThreadPoolExecutor
import threading
import unittest
from unittest.mock import patch

from devflow.runtime.health import HealthGate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.runs import RunCreationError, RunService
from tests.runtime import test_runs


class RunCreationGateTests(unittest.TestCase):
    def setUp(self):
        self.f = test_runs.RunCreationTests("test_creation_commits_message_input_config_events_and_receipt")
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.f.service = RunService(self.f.db, self.f.metadata, observe_root=self.f.observe, health=self.health)

    def test_closed_ingress_and_maintenance_precede_external_observation(self):
        f = self.f
        with self.health.lifecycle.hold_ingress() as held:
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                f.prepare()
            held.require_held()
        self.health.hold("capture")
        with self.assertRaisesRegex(AdmissionDenied, "BACKEND_NOT_READY"):
            f.prepare()
        self.assertEqual(f.observations, 0)
        self.assertEqual(f.count("runs"), 0)

    def test_preflight_remains_registered_until_original_observer_returns(self):
        f = self.f
        entered, release = threading.Event(), threading.Event()

        def observe(path):
            entered.set()
            self.assertTrue(release.wait(5))
            return f.observe(path)

        f.service = RunService(f.db, f.metadata, observe_root=observe, health=self.health)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(f.prepare)
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Original preflight was still active")
                self.health.hold("maintenance")
            finally:
                release.set()
            with self.assertRaisesRegex(AdmissionDenied, "BACKEND_NOT_READY"):
                future.result(5)
        self.assertEqual(f.count("runs"), 0)

    def test_maintenance_between_preflight_and_commit_rolls_back_all_creation_facts(self):
        f = self.f
        prepared = f.prepare()
        original = f.service._messages.create

        def close_after_message(tx, message):
            result = original(tx, message)
            self.health.hold("maintenance")
            return result

        with patch.object(f.service._messages, "create", side_effect=close_after_message):
            with self.assertRaisesRegex(AdmissionDenied, "BACKEND_NOT_READY"):
                f.service.create("session", f.request, idempotency_key="new", prepared=prepared)
        for table in ("runs", "messages", "run_configurations", "run_inputs", "run_events", "command_receipts"):
            self.assertEqual(f.count(table), 0, table)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_expected_conflicts_do_not_poison_shared_health(self):
        f = self.f
        created = f.create()
        with self.assertRaises(IdempotencyConflict):
            f.service.create("session", {**f.request, "text": "changed"}, idempotency_key="create-one")
        self.assertEqual(self.health.snapshot().status, "healthy")
        f.configurations.revoke("provider", expected_version=1)
        self.assertEqual(f.service.create("session", f.request, idempotency_key="create-one"), created)
        with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_REVOKED"):
            f.create(key="new")
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_real_source_sql_error_broadcasts_before_return(self):
        f = self.f
        stopped = []

        class Owner:
            def stop(self):
                stopped.append(True)

        owner = Owner()
        self.health.register_fault_handler(owner.stop)
        original = f.service.recheck

        def source_fault(tx, *args):
            original(tx, *args)
            tx.execute("SELECT * FROM missing_creation_source").fetchall()

        import sqlite3
        with patch.object(f.service, "recheck", side_effect=source_fault):
            with self.assertRaises(sqlite3.OperationalError):
                f.create()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(stopped, [True])
        self.assertEqual(f.count("runs"), 0)


if __name__ == "__main__":
    unittest.main()
