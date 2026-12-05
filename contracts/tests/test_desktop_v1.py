from copy import deepcopy
import unittest

from contracts.desktop_v1 import desktop_from_json, desktop_to_json, validate_desktop
from contracts.validation import ContractError


class DesktopContractTests(unittest.TestCase):
    def test_projection_offsets_are_code_points_and_round_trip(self):
        page = {
            "protocol_version": 1, "run_id": "run_one", "artifact_id": "projection_one", "sha256": "a" * 64,
            "classification": "redacted_projection", "size_bytes": 7, "offset": 0,
            "next_offset": 2, "total_code_points": 3, "text": "a\U0001f600", "truncated": True,
            "projection_rule_version": 1,
        }
        self.assertEqual(desktop_from_json("ProjectionPage", desktop_to_json("ProjectionPage", page)), page)
        for changes in ({"next_offset": 5}, {"truncated": False}, {"text": ""}, {"classification": "restricted_raw"}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_desktop("ProjectionPage", {**page, **changes})

    def test_ready_cannot_mask_unhealthy_or_incompatible_backend(self):
        ready = {"protocol_version": 1, "instance_id": "instance_one", "phase": "ready", "health": "healthy",
                 "health_revision": 1, "compatible": True, "admission_open": True, "reason_code": None}
        validate_desktop("Readiness", ready)
        for changes in ({"health": "reconciling"}, {"compatible": False}, {"phase": "reconciling"}, {"reason_code": "ERROR"}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_desktop("Readiness", {**ready, **changes})

    def test_shutdown_requires_all_drain_facts_and_evidence(self):
        facts = dict.fromkeys(("graph_writers_stopped", "model_requests_stopped", "processes_stopped",
                              "reservations_settled", "business_flushed", "checkpoint_flushed", "artifacts_flushed"), True)
        safe = {"protocol_version": 1, "instance_id": "instance_one", "request_id": "stop_one",
                "phase": "safe_to_exit", "safe_to_exit": True, "active_runs": [], "drain": facts,
                "evidence_refs": ["evidence_one"]}
        validate_desktop("ShutdownStatus", safe)
        for name in facts:
            invalid = deepcopy(safe)
            invalid["drain"][name] = False
            with self.subTest(name=name), self.assertRaises(ContractError):
                validate_desktop("ShutdownStatus", invalid)
        for changes in ({"evidence_refs": []}, {"active_runs": [{"run_id": "r", "status": "waiting_input", "pause_status": "paused"}]}):
            with self.assertRaises(ContractError):
                validate_desktop("ShutdownStatus", {**safe, **changes})

    def test_decode_rejects_duplicate_members_non_utf8_and_unknown_fields(self):
        for document in (b'{"api":1,"api":2}', '{}'.encode("utf-16"), b'"\xff"'):
            with self.subTest(document=document), self.assertRaises(ContractError):
                desktop_from_json("Versions", document)
        with self.assertRaises(ContractError):
            validate_desktop("ProjectionReadRequest", {"run_id": "run", "artifact_id": "a", "sha256": "a" * 64,
                                                      "offset": 0, "limit": 1, "path": "C:/secret"})


if __name__ == "__main__":
    unittest.main()
