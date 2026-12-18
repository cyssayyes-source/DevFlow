from unittest import TestCase
from unittest.mock import Mock

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.queued_cancellation import QueuedCancellationLedger, cancel_queued, try_cancel_queued


class QueuedCancellationTests(TestCase):
    def setUp(self):
        self.row = dict(
            id="run",
            status="queued",
            execution_epoch=0,
            worker_id=None,
            started_at=None,
            result_message_id=None,
            applied_input_seq=0,
            blocking_approval_id=None,
            blocking_question_id=None,
            session_id="session",
            context_revision=4,
            version=2,
        )
        self.ledger = Mock(spec=QueuedCancellationLedger)
        self.ledger.has_history.return_value = False

    def test_execution_markers_deny_shortcut_before_history_lookup(self):
        for key, value in dict(
            status="running",
            execution_epoch=1,
            worker_id="worker",
            started_at="start",
            result_message_id="result",
            applied_input_seq=1,
            blocking_approval_id="approval",
            blocking_question_id="question",
        ).items():
            with self.subTest(key=key), self.assertRaises(AdmissionDenied):
                cancel_queued(self.ledger, self.row | {key: value}, "now")
        self.assertEqual(self.ledger.mock_calls, [])

    def test_history_blocks_writes(self):
        self.ledger.has_history.return_value = True
        with self.assertRaises(AdmissionDenied):
            cancel_queued(self.ledger, self.row, "now")
        self.ledger.cancel_inputs_and_run.assert_not_called()
        self.ledger.finish.assert_not_called()

    def test_shutdown_leaves_ineligible_run_for_active_cancellation(self):
        self.ledger.has_history.return_value = True
        self.assertIsNone(try_cancel_queued(self.ledger, self.row, "now"))
        self.ledger.has_history.assert_called_once_with("run")
        self.ledger.cancel_inputs_and_run.assert_not_called()
        self.ledger.finish.assert_not_called()

    def test_final_message_matches_receipt(self):
        response = cancel_queued(self.ledger, self.row, "now")
        self.ledger.cancel_inputs_and_run.assert_called_once_with("run", "RUN_CANCELLED_BEFORE_START", "now")
        self.ledger.has_history.assert_called_once_with("run")
        message, now = self.ledger.finish.call_args.args
        self.assertEqual(now, "now")
        self.assertEqual(message["content"], "Cancelled before execution started.")
        self.assertNotIn("content_ref", message)
        self.assertEqual(
            response, dict(run_id="run", status="cancelled", run_version=3, result_message_id=message["id"])
        )
