from copy import deepcopy
import unittest

from contracts.tools import validate_tool_arguments, validate_tool_result
from contracts.validation import ContractError, ROOT, read_json, validate


def artifact():
    return {"artifact_id": "artifact_demo", "sha256": "a" * 64, "size_bytes": 100, "classification": "restricted_raw"}


def result(data, outcome="succeeded"):
    return {"call_id": "call_demo", "tool_version": 1, "outcome": outcome, "summary": "Observed result", "data": data,
            "artifact_refs": [], "error_code": None if outcome == "succeeded" else "TOOL_FAILED", "evidence": [], "truncated": False}


def observation(state="stopped", exit_code=0):
    return {"state": state, "identity": {"backend_id": "backend_demo", "pid": 123, "created_at": "2026-12-05T00:00:00Z", "identity_ref": "process-opaque"},
            "exit_code": exit_code, "observed_at": "2026-12-05T00:00:01Z", "evidence_ref": artifact()}


class ToolContractTests(unittest.TestCase):
    def test_schema_fixtures(self):
        for fixture in read_json(ROOT / "fixtures" / "tools.json"):
            with self.subTest(name=fixture["name"]):
                if fixture["valid"]:
                    validate(fixture["schema"], fixture["value"], fixture["definition"])
                else:
                    with self.assertRaises(ContractError):
                        validate(fixture["schema"], fixture["value"], fixture["definition"])

    def test_all_six_registered_tools_accept_examples(self):
        catalog = read_json(ROOT / "tools.json")
        fixtures = read_json(ROOT / "fixtures" / "tools.json")[:6]
        self.assertEqual({tool["name"] for tool in catalog["tools"]}, {"list_files", "read_file", "search_text", "apply_patch", "execute_process", "git_observe"})
        for tool, fixture in zip(catalog["tools"], fixtures, strict=True):
            validate_tool_arguments(tool["name"], tool["version"], fixture["value"])

    def test_unknown_tool_version_and_boolean_version_rejected(self):
        for name, version in (("missing", 1), ("list_files", 2), ("list_files", True)):
            with self.assertRaises(ContractError):
                validate_tool_arguments(name, version, {"path": ".", "recursive": False, "max_entries": 10})

    def test_workspace_paths_are_canonical_but_do_not_claim_filesystem_safety(self):
        for path in ("../secret", "a/../../secret", "C:/secret", "\\\\server\\share", "/etc/passwd", "a//b", "a/./b", "CON.txt", "a/b. ", "a:b"):
            with self.subTest(path=path), self.assertRaises(ContractError):
                validate_tool_arguments("read_file", 1, {"path": path, "start_line": 1, "max_lines": 10})

    def test_model_cannot_override_control_plane_fields(self):
        base = {"command": {"mode": "direct", "executable": "python", "argv": []}, "cwd": ".", "timeout_seconds": 10, "max_output_bytes": 1000}
        for field in ("approved", "execution_mode", "recovery_class", "environment", "journal", "reservation_id"):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_tool_arguments("execute_process", 1, {**base, field: True})

    def test_patch_aliases_and_oversized_utf8_payloads_rejected(self):
        operation = {"path": "a.txt", "operation": "create", "before": {"exists": False, "sha256": None}, "patch": "+line"}
        with self.assertRaises(ContractError):
            validate_tool_arguments("apply_patch", 1, {"operations": [operation, {**operation, "path": "A.txt"}]})
        operations = [{**operation, "path": f"file{index}.txt", "patch": "\u4e2d" * 65536} for index in range(6)]
        with self.assertRaises(ContractError):
            validate_tool_arguments("apply_patch", 1, {"operations": operations})

    def test_result_binds_tool_version_call_and_data_type(self):
        payload = result({"entries": [], "next_cursor": None})
        validate_tool_result("list_files", 1, payload, call_id="call_demo")
        for changes in ({"call_id": "call_other"}, {"tool_version": 2}, {"data": {"matches": []}}):
            with self.assertRaises(ContractError):
                validate_tool_result("list_files", 1, {**payload, **changes}, call_id="call_demo")

    def test_process_success_requires_stopped_zero_exit_evidence(self):
        payload = result({"stdout": "", "stderr": "", "observation": observation()})
        validate_tool_result("execute_process", 1, payload, call_id="call_demo")
        for state, exit_code in (("running", None), ("unknown", None), ("stopped", 1)):
            invalid = deepcopy(payload)
            invalid["data"]["observation"] = observation(state, exit_code)
            with self.assertRaises(ContractError):
                validate_tool_result("execute_process", 1, invalid, call_id="call_demo")
        with self.assertRaises(ContractError):
            validate_tool_result("execute_process", 1, result(None, "failed"), call_id="call_demo")

    def test_partial_patch_preserves_applied_results_and_cannot_claim_success(self):
        data = {"change_set_id": "change_demo", "status": "partial", "files": [
            {"path": "a.txt", "status": "applied", "observed_after": {"exists": True, "sha256": "a" * 64}},
            {"path": "b.txt", "status": "not_applied", "observed_after": {"exists": False, "sha256": None}}]}
        validate_tool_result("apply_patch", 1, result(data, "failed"), call_id="call_demo")
        for status in ("applied", "failed", "unknown"):
            with self.assertRaises(ContractError):
                validate_tool_result("apply_patch", 1, result({**data, "status": status}, "failed"), call_id="call_demo")
        with self.assertRaises(ContractError):
            validate_tool_result("apply_patch", 1, result(data), call_id="call_demo")

    def test_unknown_result_requires_evidence(self):
        with self.assertRaises(ContractError):
            validate_tool_result("apply_patch", 1, result(None, "unknown"), call_id="call_demo")

    def test_successful_read_must_match_requested_byte_precondition(self):
        arguments = {"path": "a.txt", "start_line": 1, "max_lines": 10, "expected_sha256": "a" * 64}
        data = {"path": "a.txt", "start_line": 1, "lines": ["line"], "sha256": "b" * 64, "encoding": "utf-8"}
        with self.assertRaises(ContractError):
            validate_tool_result("read_file", 1, result(data), call_id="call_demo", arguments=arguments)

    def test_applied_delete_cannot_report_a_remaining_file(self):
        arguments = {"operations": [{"path": "a.txt", "operation": "delete", "before": {"exists": True, "sha256": "a" * 64}}]}
        data = {"change_set_id": "change_demo", "status": "applied", "files": [{"path": "a.txt", "status": "applied", "observed_after": {"exists": True, "sha256": "a" * 64}}]}
        with self.assertRaises(ContractError):
            validate_tool_result("apply_patch", 1, result(data), call_id="call_demo", arguments=arguments)


if __name__ == "__main__":
    unittest.main()
