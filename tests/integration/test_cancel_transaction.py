"""Cancellation intent stages atomically with caller-owned business changes."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.tools import ReadOnlyToolGateway
from tests.runtime.support import RuntimeFixture


class CancelTransactionTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.run = self.new_run()
        self.identity = self.scheduler.schedule(self.run["id"])
        self.version = self.service.get(self.run["id"])["version"]

        def forbidden(*args):
            raise AssertionError("Cancellation intent does not dispatch execution")

        self.coordinator = GraphCoordinator(self.scheduler, forbidden)
        self.models = ModelGateway(self.db, self.scheduler, self.store, forbidden,
            source_check=forbidden, checkpoint_check=forbidden)
        self.tools = ReadOnlyToolGateway(self.scheduler, self.service,
            self.catalog_manager.metadata, self.store, bindings=())
        self.cancellation = RunCancellationService(self.scheduler, self.store,
            coordinator=self.coordinator, models=self.models, tools=self.tools,
            projection_policy=ApprovalRedactionPolicy("cancel_transaction_v1", 1))

    def facts(self):
        with self.db.snapshot() as connection:
            return {table: tuple(tuple(row) for row in connection.execute(
                "SELECT * FROM " + table + " ORDER BY rowid")) for table in (
                "runs", "sessions", "messages", "run_events", "command_receipts", "workspace_claims")}

    def test_helper_leaves_cancel_and_callers_change_uncommitted_until_outer_commit(self):
        before = self.facts()
        with patch.object(self.cancellation, "signal_stop", side_effect=AssertionError("No early signal")):
            with self.db.transaction() as tx:
                tx.execute("UPDATE sessions SET title='Atomic caller change' WHERE id='first'")
                response = self.cancellation.request_cancel_in(tx, self.identity,
                    expected_run_version=self.version, idempotency_key="atomic-cancel")
                staged = tx.execute("SELECT status,version,cancel_requested_at FROM runs WHERE id=?",
                    (self.run["id"],)).fetchone()
                self.assertEqual((staged["status"], staged["version"]), ("cancelling", self.version + 1))
                self.assertIsNotNone(staged["cancel_requested_at"])
                self.assertEqual(response["status"], "cancelling")
                self.assertEqual(tx.execute("SELECT count(*) FROM command_receipts WHERE scope=?",
                    ("cancel:" + self.run["id"],)).fetchone()[0], 1)
                self.assertEqual(self.facts(), before)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.models._stopped)
        self.assertFalse(self.tools._stopped)

    def test_helper_commits_original_receipt_for_public_replay_and_conflict(self):
        with patch.object(self.cancellation, "signal_stop", side_effect=AssertionError("No helper signal")):
            with self.db.transaction() as tx:
                response = self.cancellation.request_cancel_in(tx, self.identity,
                    expected_run_version=self.version, idempotency_key="original-cancel")
                tx.commit()
        before = self.facts()
        signal = self.cancellation.signal_stop

        def signal_after_commit(identity):
            self.assertEqual(self.facts(), before)
            signal(identity)

        with patch.object(self.cancellation, "signal_stop", side_effect=signal_after_commit) as stopped:
            self.assertEqual(self.cancellation.request_cancel(self.identity,
                expected_run_version=self.version, idempotency_key="original-cancel"), response)
            stopped.assert_called_once_with(self.identity)
            with self.assertRaises(IdempotencyConflict):
                self.cancellation.request_cancel(self.identity,
                    expected_run_version=self.version + 1, idempotency_key="original-cancel")
            stopped.assert_called_once_with(self.identity)
        self.assertEqual(self.facts(), before)
        self.assertIn(self.identity, self.models._stopped)
        self.assertIn(self.identity, self.tools._stopped)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_helper_rejects_invalid_parameters_identity_and_version_without_writes(self):
        before = self.facts()
        cases = (
            (self.identity, True, "invalid-version", ContractError, None),
            (self.identity, self.version, "", ValueError, None),
            (replace(self.identity, execution_epoch=self.identity.execution_epoch + 1),
                self.version, "wrong-epoch", AdmissionDenied, "EXECUTION_IDENTITY_CONFLICT"),
            (self.identity, self.version + 1, "stale-version", AdmissionDenied, "RUN_VERSION_CONFLICT"),
        )
        with patch.object(self.cancellation, "signal_stop", side_effect=AssertionError("No helper signal")):
            for identity, version, key, error, code in cases:
                with self.subTest(key=key), self.db.transaction() as tx, self.assertRaises(error) as raised:
                    self.cancellation.request_cancel_in(tx, identity,
                        expected_run_version=version, idempotency_key=key)
                if code is not None:
                    self.assertEqual(raised.exception.code, code)
                self.assertEqual(self.facts(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
