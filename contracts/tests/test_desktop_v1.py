from copy import deepcopy
import json
import unittest

from contracts.desktop_v1 import desktop_from_json, desktop_to_json, validate_desktop
from contracts.validation import ContractError
from contracts.validation import SCHEMA_ROOT, read_json


class DesktopContractTests(unittest.TestCase):
    def test_projection_and_nested_version_floats_are_rejected_before_use(self):
        request = {"run_id": "run", "artifact_id": "artifact", "sha256": "a" * 64, "offset": 0, "limit": 1}
        for field in ("offset", "limit"):
            invalid = {**request, field: float(request[field])}
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_desktop("ProjectionReadRequest", invalid)
            with self.assertRaises(ContractError):
                desktop_from_json("ProjectionReadRequest", json.dumps(invalid).encode())
        versions = dict.fromkeys(("api", "event", "hitl", "question", "tools", "graph"), [2])
        for field in versions:
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_desktop("SupportedVersions", {**versions, field: [2.0]})

    def test_errors_are_stable_codes_without_untrusted_detail(self):
        error = {"protocol_version": 1, "error_code": "AUTHENTICATION_REQUIRED"}
        self.assertEqual(desktop_from_json("Error", desktop_to_json("Error", error)), error)
        for changes in ({"error_code": "unknown"}, {"detail": "private path"}, {"protocol_version": 2}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_desktop("Error", {**error, **changes})

    def test_http_metadata_declares_success_and_each_error_mapping(self):
        schema = read_json(SCHEMA_ROOT / "desktop-v1" / "desktop.schema.json")
        transport = schema["x-devflow-http"]
        self.assertEqual(transport["success_status"], 200)
        self.assertEqual(transport["content_type"], "application/json")
        self.assertEqual(transport["cache_control"], "no-store")
        mapped = [code for values in transport["error_statuses"].values() for code in values]
        self.assertCountEqual(mapped, schema["$defs"]["Error"]["properties"]["error_code"]["enum"])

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
