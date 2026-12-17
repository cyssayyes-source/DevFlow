"""Pause policy decisions run without SQLite or a lifecycle service."""

import unittest
from unittest.mock import Mock, create_autospec

from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.runs.control import PauseCommand, PauseFacts, PauseLedger, stage_pause


class PauseCommandTests(unittest.TestCase):
    def setUp(self):
        self.ledger = create_autospec(PauseLedger, instance=True)
        self.ledger.original.return_value = None
        self.ledger.has_claim.return_value = False
        self.ledger.facts.return_value = PauseFacts("running", 3, "active", 4, None, None)
        self.timestamp = Mock(return_value="now")
        self.command = PauseCommand("run", 4, "pause", "pause")

    def stage(self):
        return stage_pause(self.ledger, self.command, self.timestamp)

    def test_pause_stages_requested_status_and_receipt(self):
        receipt = self.stage()
        self.assertEqual((receipt.pause_status, receipt.run_version, receipt.pause_generation), ("requested", 4, 5))
        self.ledger.transition.assert_called_once_with("run", "requested", 5, "now")
        self.ledger.store.assert_called_once_with(self.command, receipt, "now")

    def test_original_receipt_replays_before_current_run_facts(self):
        self.ledger.original.return_value = Mock(run_version=4)
        self.assertIs(self.stage(), self.ledger.original.return_value)
        self.ledger.facts.assert_not_called()
        self.timestamp.assert_not_called()

    def test_queued_pause_requires_claim_absence_and_is_immediately_paused(self):
        self.ledger.facts.return_value = PauseFacts("queued", 0, "active", 0, None, None)
        self.command = PauseCommand("run", 0, "pause", "pause")
        receipt = stage_pause(self.ledger, self.command, self.timestamp)
        self.assertEqual((receipt.pause_status, receipt.run_version), ("paused", 1))
        self.ledger.has_claim.assert_called_once_with("run")
        self.ledger.transition.assert_called_once_with("run", "paused", 1, "now")

    def test_queued_pause_rejects_an_impossible_live_claim(self):
        self.ledger.facts.return_value = PauseFacts("queued", 0, "active", 0, None, None)
        self.command = PauseCommand("run", 0, "pause", "pause")
        self.ledger.has_claim.return_value = True
        with self.assertRaisesRegex(StorageError, "Queued Run unexpectedly holds a claim"):
            self.stage()
        self.ledger.store.assert_not_called()

    def test_terminal_run_rejects_new_command(self):
        self.ledger.facts.return_value = PauseFacts("failed", 9, "active", 5, None, None)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_TERMINAL_OR_MISSING"):
            self.stage()
        self.ledger.store.assert_not_called()

    def test_continue_withdraws_pending_pause_and_advances_generation(self):
        self.ledger.facts.return_value = PauseFacts("running", 3, "requested", 4, None, None)
        self.command = PauseCommand("run", 4, "continue", "continue")
        receipt = self.stage()
        self.assertTrue(receipt.changed)
        self.ledger.transition.assert_called_once_with("run", "active", 5, "now")
        self.ledger.store.assert_called_once_with(self.command, receipt, "now")

    def test_new_pause_while_paused_records_no_change(self):
        self.ledger.facts.return_value = PauseFacts("running", 3, "paused", 4, None, None)
        receipt = self.stage()
        self.assertFalse(receipt.changed)
        self.assertEqual((receipt.run_version, receipt.pause_generation), (3, 4))
        self.ledger.transition.assert_not_called()
        self.ledger.store.assert_called_once_with(self.command, receipt, "now")

    def test_stale_generation_rejects_before_transition(self):
        self.command = PauseCommand("run", 3, "stale", "pause")
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_GENERATION_CONFLICT"):
            self.stage()
        self.ledger.transition.assert_not_called()
        self.ledger.store.assert_not_called()
