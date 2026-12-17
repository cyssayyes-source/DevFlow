from dataclasses import replace
from unittest import TestCase

from devflow.application.tool_execution.settle import AdoptionBasis


class ToolAdoptionTests(TestCase):
    def test_only_current_run_and_input_can_adopt(self) -> None:
        basis = AdoptionBasis("running", 7, "worker", None, None, 5, 5, 2, None, None)

        def matches(current: AdoptionBasis) -> bool:
            return current.matches(epoch=7, worker_id="worker", input_seq=5, revision=2)

        self.assertTrue(matches(basis))
        for stale in (
            replace(basis, status="failed"),
            replace(basis, execution_epoch=8),
            replace(basis, worker_id="successor"),
            replace(basis, cancel_requested_at="now"),
            replace(basis, stop_reason="deadline"),
            replace(basis, received_input_seq=6),
            replace(basis, applied_input_seq=4),
            replace(basis, received_input_seq=6, applied_input_seq=6),
            replace(basis, context_revision=3),
            replace(basis, blocking_approval_id="approval"),
            replace(basis, blocking_question_id="question"),
        ):
            with self.subTest(basis=stale):
                self.assertFalse(matches(stale))
