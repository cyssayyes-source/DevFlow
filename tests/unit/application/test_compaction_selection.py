from unittest import TestCase

from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.compaction import contiguous_indices


class CompactionSelectionPolicyTests(TestCase):
    def test_preserves_order_of_an_interior_contiguous_selection(self):
        units = [{"unit_id": name} for name in ("first", "middle", "next", "last")]
        self.assertEqual(contiguous_indices(units, ("middle", "next")), [1, 2])

    def test_rejects_gaps_reordering_unknown_and_empty_selections(self):
        units = [{"unit_id": name} for name in ("first", "middle", "last")]
        for ids in (("first", "last"), ("middle", "first"), ("unknown",), ()):
            with self.subTest(ids=ids), self.assertRaisesRegex(AdmissionDenied, "COMPACTION_CONTIGUOUS_UNITS_REQUIRED"):
                contiguous_indices(units, ids)
