"""Guard the synthetic benchmark itself. The test suite never needs credentials."""

import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_history import prepare_compaction_history
from tests.context import compaction_benchmark as bench


class BenchmarkTests(unittest.TestCase):
    def test_fixed_cases_and_distinct_answers(self):
        corpus = list(bench.cases())
        self.assertEqual(len({case.name for case in corpus}), 30)
        self.assertEqual(len({canonical_bytes(case.answer) for case in corpus}), 30)
        self.assertTrue(all(len(case.result.encode()) > 10000 for case in corpus))

    def test_offline_comparison_counts_compaction_once_and_preserves_applied_input(self):
        case = next(bench.cases())
        with patch.object(bench, "send", side_effect=AssertionError("offline evaluation dispatched a request")):
            rows = [bench.evaluate(case, arm) for arm in bench.ARMS]
        self.assertEqual([r["missing"] for r in rows], [["limit"], [], [], []])
        self.assertEqual([len(r["calls"]) for r in rows], [4, 4, 5, 5])
        self.assertEqual([r["references"] for r in rows], [None, None, True, True])
        for row in rows:
            self.assertIsNone(row["answer_checks"])
            self.assertEqual(row["input"], sum(call["input"] for call in row["calls"]))
        self.assertIsNone(bench.aggregate(rows)["short"]["answers_passed"])

    def test_unknown_reference_or_modified_quote_does_not_pass_audit(self):
        case = next(bench.cases())
        _, args = bench.evidence(case, True)
        value = prepare_compaction_history(body=bench.scripted_body(args), **args).content
        view = loads(value)
        view["unverified_model_narrative"]["decisions"][0]["refs"] = ["r999"]
        self.assertFalse(bench.locate(canonical_bytes(view), args, True))
        view = loads(value)
        view["sources"][0]["quote"] = "fabricated"
        self.assertFalse(bench.locate(canonical_bytes(view), args, True))
