"""Fast checks of cancellation command ordering without SQLite or a running graph."""

import unittest
from unittest.mock import Mock, create_autospec

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.cancel import CancellationLedger, stage_cancel


class CancelCommandTests(unittest.TestCase):
    def setUp(self):
        self.ledger = create_autospec(CancellationLedger, instance=True)
        self.ledger.prior.return_value = None
        self.identity = {"run_id": "run", "execution_epoch": 2}
        self.owned = Mock(return_value={"status": "running", "version": 4})
        self.timestamp = Mock(return_value="now")

    def stage(self):
        return stage_cancel(
            self.ledger,
            self.identity,
            expected_run_version=4,
            idempotency_key="command",
            owned_run=self.owned,
            timestamp=self.timestamp,
        )

    def test_ownership_failure_precedes_receipt_lookup(self):
        self.owned.side_effect = AdmissionDenied("EXECUTION_IDENTITY_CONFLICT")
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_IDENTITY_CONFLICT"):
            self.stage()
        self.ledger.prior.assert_not_called()
        self.ledger.store.assert_not_called()

    def test_original_receipt_survives_version_change_without_writes(self):
        self.owned.return_value = {"status": "cancelled", "version": 6}
        self.ledger.prior.return_value = {"status": "cancelling", "run_version": 5}
        self.assertEqual(self.stage(), self.ledger.prior.return_value)
        self.owned.assert_called_once_with()
        self.timestamp.assert_not_called()
        self.ledger.mark_cancelling.assert_not_called()
        self.ledger.store.assert_not_called()

    def test_new_command_rejects_stale_version_before_writes(self):
        self.owned.return_value = {"status": "running", "version": 5}
        with self.assertRaisesRegex(AdmissionDenied, "RUN_VERSION_CONFLICT"):
            self.stage()
        self.ledger.mark_cancelling.assert_not_called()
        self.ledger.store.assert_not_called()

    def test_terminal_command_records_receipt_without_transition(self):
        for status in ("succeeded", "failed", "cancelled"):
            with self.subTest(status=status):
                self.owned.return_value = {"status": status, "version": 4}
                response = self.stage()
                self.assertEqual((response["status"], response["run_version"]), (status, 4))
                self.ledger.mark_cancelling.assert_not_called()
                self.ledger.store.assert_called_with(
                    "command", {"identity": self.identity, "expected_run_version": 4}, 200, response, "now"
                )
