from unittest import TestCase

from dataclasses import replace

from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.ports import CommandReceipt
from devflow.application.context.compaction import contiguous_indices, require_matching_selection_receipt, require_reserved_segment


class CompactionSelectionPolicyTests(TestCase):
    def test_preserves_order_of_an_interior_contiguous_selection(self):
        units = [{"unit_id": name} for name in ("first", "middle", "next", "last")]
        self.assertEqual(contiguous_indices(units, ("middle", "next")), [1, 2])

    def test_rejects_gaps_reordering_unknown_and_empty_selections(self):
        units = [{"unit_id": name} for name in ("first", "middle", "last")]
        for ids in (("first", "last"), ("middle", "first"), ("unknown",), ()):
            with self.subTest(ids=ids), self.assertRaisesRegex(AdmissionDenied, "COMPACTION_CONTIGUOUS_UNITS_REQUIRED"):
                contiguous_indices(units, ids)


    def test_receipt_requires_same_body_and_created_status(self):
        response = {"sha256": "digest", "format": "devflow.compaction-source-selection.v1"}
        receipt = CommandReceipt("scope", "key", "request-hash", 201, response, "now")
        require_matching_selection_receipt(receipt, response)
        for tampered in (
            replace(receipt, response_status=200),
            replace(receipt, response_body=response | {"sha256": "other"}),
        ):
            with self.subTest(tampered=tampered), self.assertRaisesRegex(StorageError, "COMPACTION_SELECTION_CORRUPT"):
                require_matching_selection_receipt(tampered, response)


    def test_dispatch_requires_a_single_live_reservation(self):
        live = {"status": "reserved", "finished_at": None}
        code = "COMPACTION_DISPATCH_SEGMENT_REQUIRED"
        require_reserved_segment([live], code)
        for rows in ([], [live, live], [live | {"status": "unknown"}], [live | {"finished_at": "now"}]):
            with self.subTest(rows=rows), self.assertRaisesRegex(AdmissionDenied, code):
                require_reserved_segment(rows, code)
