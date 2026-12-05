"""HTTP v2 profile, provenance, isolation and frozen v1 compatibility tests."""

from copy import deepcopy
import unittest

from contracts.api import validate_http_request, validate_http_response
from contracts.tests.test_api import http_examples, run_example
from contracts.validation import ContractError, ROOT, read_json, validate, validate_run_invariants


MODEL = {"provider_id": "openai", "model_id": "configured-model", "api_profile": "openai.responses.v1"}
PROVENANCE = {
    "source_model_step_id": "step_demo", "source_attempt_id": "attempt_demo",
    "source_input_entry_id": None, "based_input_seq": 0, "context_revision": 0,
    "usage_class": "process", "superseded_reason": None,
}


def examples_v2():
    cases = http_examples()

    def upgrade(value):
        if isinstance(value, dict):
            if {"execution_mode", "pause_generation", "received_input_seq", "session_id"} <= value.keys():
                value.update(MODEL)
            if {"role", "content_offset", "session_id"} <= value.keys():
                value.update(PROVENANCE)
            for item in value.values():
                upgrade(item)
        elif isinstance(value, list):
            for item in value:
                upgrade(item)

    for operation, case in cases.items():
        if operation != "streamRunEvents":
            upgrade(case)
    cases["createRun"]["body"]["model"] = dict(MODEL)
    cases["getHealth"]["response"].update(api_version=2, event_schema_version=2)
    for artifact in cases["listArtifacts"]["response"]["items"]:
        artifact.update(classification="redacted_projection", source_artifact_id="artifact_source", projection_rule_version=1)
    return cases


class HttpV2Tests(unittest.TestCase):
    def test_all_operations_resolve_v2_requests_responses_and_errors(self):
        cases = examples_v2()
        document = read_json(ROOT / "openapi.v2.json")
        operations = {operation["operationId"] for path in document["paths"].values() for method, operation in path.items() if method in {"get", "post"}}
        self.assertEqual(set(cases), operations)
        self.assertEqual(document["servers"], [{"url": "/api/v2"}])
        self.assertEqual(document["x-devflow-contract-versions"], {"api": 2, "events": 2, "questions": 1, "hitl": 1, "tools": 1})
        error = {"request_id": "request_demo", "error": {"code": "UNAUTHENTICATED", "message": "Authentication required", "retryable": False, "details": {}}}
        for operation, case in cases.items():
            with self.subTest(operation=operation):
                validate_http_request(operation, case.get("body"), headers=case.get("headers"), path_params={"id": case["id"]} if "id" in case else None, query=case.get("query"), version=2)
                if operation != "streamRunEvents":
                    validate_http_response(operation, case["status"], case["response"], version=2)
                validate_http_response(operation, 401, error, version=2)

    def test_default_v1_is_unchanged_and_versions_do_not_mix(self):
        old, new = http_examples()["createRun"], examples_v2()["createRun"]
        validate_http_response("createRun", 201, old["response"])
        validate_http_response("createRun", 201, new["response"], version=2)
        for body, version in ((old["response"], 2), (new["response"], 1)):
            with self.assertRaises(ContractError):
                validate_http_response("createRun", 201, body, version=version)
        for version in (True, False, 0, 3, "2"):
            with self.subTest(version=version), self.assertRaises(ContractError) as raised:
                validate_http_response("getHealth", 200, examples_v2()["getHealth"]["response"], version=version)
            self.assertEqual(raised.exception.code, "UNSUPPORTED_CONTRACT_VERSION")

    def test_model_selection_is_explicit_bound_and_secret_free(self):
        case = examples_v2()["createRun"]
        for profile in (MODEL, {"provider_id": "deepseek", "model_id": "user-configured", "api_profile": "deepseek.chat-completions.v1"}):
            validate("api.schema.json", {**case["body"], "model": profile}, "CreateRunRequest", version=2)
        for model in (
            {key: value for key, value in MODEL.items() if key != "api_profile"},
            {**MODEL, "api_profile": "deepseek.chat-completions.v1"},
            {**MODEL, "api_key": "private-value"},
            {**MODEL, "provider_id": "unregistered"},
        ):
            with self.subTest(model=model), self.assertRaises(ContractError):
                validate("api.schema.json", {**case["body"], "model": model}, "CreateRunRequest", version=2)

    def test_source_pair_role_and_usage_are_independent_of_text_completeness(self):
        message = examples_v2()["listMessages"]["response"]["items"][0]
        for changes in ({"status": "final"}, {"status": "final", "usage_class": "superseded", "superseded_reason": "new_input"}):
            validate("api.schema.json", {**message, **changes}, "Message", version=2)
        for changes in (
            {"source_attempt_id": None}, {"source_model_step_id": None},
            {"source_input_entry_id": "input_demo"}, {"role": "user"},
            {"usage_class": "run_result"}, {"usage_class": "superseded"},
            {"superseded_reason": "new_input"}, {"based_input_seq": None},
        ):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate("api.schema.json", {**message, **changes}, "Message", version=2)
        initial = {**message, "role": "user", "run_id": None, "source_model_step_id": None, "source_attempt_id": None, "based_input_seq": None, "context_revision": None}
        validate("api.schema.json", initial, "Message", version=2)

    def test_snapshot_rejects_future_context_stale_result_and_foreign_input(self):
        snapshot = examples_v2()["getRun"]["response"]
        for field in ("based_input_seq", "context_revision"):
            bad = deepcopy(snapshot)
            bad["messages"]["items"][0][field] = 1
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_http_response("getRun", 200, bad, version=2)
        result = deepcopy(snapshot)
        result["question"] = None
        result["run"].update(status="succeeded", blocking_question_id=None, result_message_id="message_demo", finished_at="2026-12-05T00:01:00Z")
        result["messages"]["items"][0].update(status="final", usage_class="run_result")
        validate_http_response("getRun", 200, result, version=2)
        for changes in ({"usage_class": "process"}, {"usage_class": "superseded", "superseded_reason": "new_input"}):
            bad = deepcopy(result)
            bad["messages"]["items"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_http_response("getRun", 200, bad, version=2)
        bad = deepcopy(result)
        bad["run"]["context_revision"] = bad["inputs"]["context_revision"] = 1
        with self.assertRaises(ContractError):
            validate_http_response("getRun", 200, bad, version=2)
        bad = deepcopy(snapshot)
        bad["question"] = None
        bad["run"].update(status="running", blocking_question_id=None, received_input_seq=1)
        entry = examples_v2()["listInputs"]["response"]["items"][0]
        bad["inputs"].update(items=[entry], received_input_seq=1)
        bad["messages"]["items"][0].update(role="user", source_model_step_id=None, source_attempt_id=None, source_input_entry_id=entry["id"])
        with self.assertRaises(ContractError):
            validate_http_response("getRun", 200, bad, version=2)
        bad["messages"]["items"][0]["id"] = entry["message_id"]
        validate_http_response("getRun", 200, bad, version=2)

    def test_public_artifacts_are_classified_projections_with_distinct_sources(self):
        page = examples_v2()["listArtifacts"]["response"]
        validate_http_response("listArtifacts", 200, page, version=2)
        for changes in ({"classification": "restricted_raw"}, {"source_artifact_id": None}, {"source_artifact_id": page["items"][0]["id"]}, {"projection_rule_version": None}, {"path": "private/path"}):
            bad = deepcopy(page)
            bad["items"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_http_response("listArtifacts", 200, bad, version=2)

    def test_public_projections_reject_raw_continuation_and_framework_fields(self):
        snapshot = examples_v2()["getRun"]["response"]
        for section in ("root", "run", "message"):
            for field in ("continuation_ref", "reasoning_content", "output_items", "graph_thread_id"):
                bad = deepcopy(snapshot)
                target = bad if section == "root" else bad["run"] if section == "run" else bad["messages"]["items"][0]
                target[field] = "private-value"
                with self.subTest(section=section, field=field), self.assertRaises(ContractError) as raised:
                    validate_http_response("getRun", 200, bad, version=2)
                self.assertNotIn("private-value", str(raised.exception))

    def test_run_invariants_apply_to_v2_and_existing_v1(self):
        validate_run_invariants(run_example())
        validate_run_invariants({**run_example(), **MODEL}, version=2)
        with self.assertRaises(ContractError):
            validate_run_invariants({**run_example(), **MODEL, "applied_input_seq": 1}, version=2)
        for status in ("succeeded", "failed", "cancelled"):
            terminal = {**run_example(), **MODEL, "status": status, "finished_at": "2026-12-05T00:01:00Z"}
            with self.subTest(status=status), self.assertRaises(ContractError):
                validate_run_invariants(terminal, version=2)
            validate_run_invariants({**terminal, "result_message_id": "message_result"}, version=2)


if __name__ == "__main__":
    unittest.main()
