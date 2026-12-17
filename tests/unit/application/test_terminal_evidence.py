from unittest import TestCase

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.finalize import require_settled


class TerminalEvidenceTests(TestCase):
    def test_unknown_or_live_process_blocks_cancellation(self):
        for disposed, outcome in [(0, "failed"), (1, None), (1, "unknown")]:
            process = dict(reservation_id="r", disposed=disposed, outcome=outcome)
            with (
                self.subTest(process=process),
                self.assertRaisesRegex(AdmissionDenied, "^CANCELLATION_PROCESS_UNSETTLED$"),
            ):
                require_settled("CANCELLATION", [process], [], None)

    def test_unsettled_files_block_failure(self):
        for status in ("planned", "started", "unknown"):
            with self.subTest(status=status), self.assertRaisesRegex(AdmissionDenied, "^FAILURE_FILE_UNSETTLED$"):
                require_settled("FAILURE", [], [{"status": status}], None)

    def test_remaining_reservations_block_failure(self):
        for tokens, seconds in [(1, 0), (0, 1)]:
            account = dict(reserved_tokens=tokens, reserved_seconds=seconds)
            with self.subTest(account=account), self.assertRaisesRegex(AdmissionDenied, "^FAILURE_BUDGET_UNSETTLED$"):
                require_settled("FAILURE", [], [], account)

    def test_settled_and_unreserved_processes_are_safe(self):
        require_settled(
            "FAILURE",
            [dict(reservation_id=None), dict(reservation_id="r", disposed=1, outcome="failed")],
            [{"status": "applied"}],
            dict(reserved_tokens=0, reserved_seconds=0),
        )
