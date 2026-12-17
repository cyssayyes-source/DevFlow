from unittest import TestCase

from devflow.application.tool_execution.settle import patch_status


class PatchSettlementTests(TestCase):
    def test_known_outcomes_require_complete_ordered_results(self) -> None:
        for first, second, expected in (
            ("applied", "applied", "applied"),
            ("applied", "not_applied", "partial"),
            ("failed", "not_applied", "failed"),
            ("applied", "unknown", "unknown"),
            ("applied", "started", "unknown"),
            ("planned", "not_applied", "unknown"),
        ):
            with self.subTest(first=first, second=second):
                self.assertEqual(patch_status(("a", "b"), (("a", first), ("b", second))), expected)

    def test_missing_extra_or_reordered_evidence_cannot_succeed(self) -> None:
        self.assertEqual(patch_status((), ()), "unknown")
        for ids in ((), ("a",), ("a", "a"), ("b", "a"), ("a", "b", "c")):
            with self.subTest(ids=ids):
                results = tuple((identifier, "applied") for identifier in ids)
                self.assertEqual(patch_status(("a", "b"), results), "unknown")
