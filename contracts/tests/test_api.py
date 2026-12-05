"""Public boundary tests: clients cannot overwrite server-owned control facts."""

from copy import deepcopy
import unittest

from contracts.api import validate_http_request, validate_http_response
from contracts.events import validate_sse_event
from contracts.validation import ContractError, ROOT, read_json, validate, validate_run_invariants


def run_example():
    return {
        "id": "run_demo", "session_id": "session_demo", "workspace_id": "workspace_demo",
        "status": "running", "version": 3, "execution_mode": "controlled_local",
        "pause_status": "active", "pause_generation": 0, "received_input_seq": 0,
        "applied_input_seq": 0, "context_revision": 0, "blocking_approval_id": None,
        "blocking_question_id": None, "last_event_seq": 4, "validation_status": "not_run",
        "retry_of_run_id": None, "created_at": "2026-12-05T00:00:00Z", "finished_at": None,
    }


def approval_example():
    return {
        "id": "approval_demo", "run_id": "run_demo", "call_id": "call_demo", "approval_revision": 1,
        "version": 1, "status": "pending", "decision": None, "context_revision": 0, "based_input_seq": 0,
        "binding_hash": "a" * 64, "expires_at": None,
        "review": {
            "tool_name": "execute_process", "tool_version": 1, "arguments_hash": "b" * 64,
            "arguments_display": {"mode": "inline", "fields": [
                {"path": "/command/mode", "value": {"type": "text", "value": "direct"}},
                {"path": "/command/executable", "value": {"type": "text", "value": "python"}},
                {"path": "/command/argv/0", "value": {"type": "text", "value": "--version"}},
                {"path": "/cwd", "value": {"type": "text", "value": "."}},
                {"path": "/timeout_seconds", "value": {"type": "number", "value": 30}},
                {"path": "/max_output_bytes", "value": {"type": "number", "value": 4096}},
            ]},
            "cwd": ".", "execution_policy_digest": "c" * 64, "policy_summary": "Supervised local process; explicit approval required.",
            "permissions": [{"capability": "process_execute", "scope": "process", "description": "Launch the displayed interpreter and arguments in this workspace."}],
            "redaction_policy_version": "redaction_v1",
        },
    }


def http_examples():
    """Concrete producer/consumer fixtures for every public HTTP operation."""
    shared = read_json(ROOT / "fixtures" / "events-questions.json")
    run = run_example()
    workspace = {"id": "workspace_demo", "name": "Demo", "canonical_root": "D:/code/demo", "created_at": run["created_at"]}
    session = {"id": "session_demo", "workspace_id": "workspace_demo", "title": "Demo", "created_at": run["created_at"], "archived_at": None, "current_run": None}
    message = {"id": "message_demo", "session_id": "session_demo", "run_id": "run_demo", "role": "assistant", "status": "draft", "version": 1, "content_offset": 2, "created_at": run["created_at"], "content": "A\U0001f600"}
    input_entry = {"id": "input_demo", "run_id": "run_demo", "input_seq": 1, "kind": "guidance", "message_id": "message_input", "received_at": run["created_at"], "status": "received", "payload_hash": "a" * 64, "text": "Preserve compatibility."}
    question = shared["question"]
    input_page = {"items": [], "next_after_input_seq": None, "received_input_seq": 0, "applied_input_seq": 0, "context_revision": 0}
    budget = shared["event_payloads"]["budget.updated"]
    snapshot = {
        "run": {**run, "status": "waiting_input", "blocking_question_id": question["question_id"]},
        "question": question, "approval": None, "inputs": input_page,
        "messages": {"items": [message], "next_cursor": None}, "budget": budget,
        "tools": [], "changes": [], "validation_records": [],
        "next_tools_cursor": None, "next_changes_cursor": None, "next_validation_cursor": None,
    }
    approval = {**approval_example(), "status": "approved", "decision": "approve", "decided_at": run["created_at"], "version": 2}
    answer_input = {key: value for key, value in input_entry.items() if key != "text"}
    answer_input.update({"kind": "answer", "question_id": question["question_id"], "question_revision": 1, "disposition": "submitted", "values": shared["answer"]["values"]})
    write_headers = {"Idempotency-Key": "request_demo", "X-DevFlow-HITL-Version": "1"}
    create_run_body = {"text": "Fix the parser.", "execution_mode": "controlled_local", "model": {"provider_id": "configured_provider", "model_id": "configured_model"}, "budget": budget["limits"]}
    event = {**shared["envelope"], "type": "run.created", "payload": shared["event_payloads"]["run.created"]}
    cases = {
        "getHealth": {"status": 200, "response": {"status": "healthy", "durable": True, "admission_open": True, "api_version": 1, "event_schema_version": 1, "question_schema_version": 1, "capabilities": ["hitl.v1"]}},
        "createWorkspace": {"body": {"name": "Demo", "root": "D:/code/demo"}, "status": 201, "response": workspace},
        "createSession": {"body": {"workspace_id": "workspace_demo", "title": "Demo"}, "status": 201, "response": session},
        "listSessions": {"query": {"limit": 50}, "status": 200, "response": {"items": [{**session, "current_run": run}], "next_cursor": None}},
        "listMessages": {"id": "session_demo", "query": {"limit": 20}, "status": 200, "response": {"items": [message], "next_cursor": None}},
        "createRun": {"id": "session_demo", "body": create_run_body, "headers": write_headers, "status": 201, "response": {**run, "status": "queued"}},
        "getRun": {"id": "run_demo", "status": 200, "response": snapshot},
        "streamRunEvents": {"id": "run_demo", "query": {"after_seq": 17}, "headers": {"Last-Event-ID": "run_demo:17"}, "status": 200, "response": {"id": "run_demo:18", "event": "run.created", "data": event}},
        "pauseRun": {"id": "run_demo", "body": {"expected_pause_generation": 0}, "headers": write_headers, "status": 202, "response": {"run": {**run, "pause_status": "requested", "pause_generation": 1}, "blocking_reasons": ["manual_pause"]}},
        "continueRun": {"id": "run_demo", "body": {"expected_pause_generation": 1}, "headers": write_headers, "status": 202, "response": {"run": {**run, "pause_generation": 2}, "blocking_reasons": []}},
        "submitGuidance": {"id": "run_demo", "body": {"kind": "guidance", "text": input_entry["text"]}, "headers": write_headers, "status": 201, "response": {"input": input_entry, "run": {**run, "received_input_seq": 1}}},
        "listInputs": {"id": "run_demo", "query": {"after_input_seq": 0, "limit": 100}, "status": 200, "response": {**input_page, "items": [input_entry], "received_input_seq": 1}},
        "answerQuestion": {"id": "question_demo", "body": shared["answer"], "headers": write_headers, "status": 202, "response": {"input": answer_input, "run": {**run, "received_input_seq": 1, "blocking_question_id": "question_demo"}, "resume_intent_id": "intent_demo"}},
        "cancelRun": {"id": "run_demo", "body": {"expected_run_version": 3}, "headers": write_headers, "status": 202, "response": {**run, "status": "cancelling"}},
        "decideApproval": {"id": "approval_demo", "body": {"decision": "approve", "approval_revision": 1, "expected_run_version": 3, "expected_approval_version": 1}, "headers": write_headers, "status": 202, "response": {"approval": approval, "run": {**run, "blocking_approval_id": "approval_demo"}, "resume_intent_id": "intent_demo"}},
        "recoverRun": {"id": "run_demo", "body": {"action": "recheck", "expected_run_version": 3}, "headers": write_headers, "status": 202, "response": {**run, "status": "recovering"}},
        "retryRun": {"id": "run_demo", "body": {"expected_run_version": 3}, "headers": write_headers, "status": 201, "response": {**run, "id": "run_retry", "status": "queued", "retry_of_run_id": "run_demo"}},
        "listArtifacts": {"id": "run_demo", "query": {"limit": 100}, "status": 200, "response": {"items": [{"id": "artifact_demo", "run_id": "run_demo", "kind": "redacted_log", "content_hash": "d" * 64, "size": 128, "created_at": run["created_at"]}], "next_cursor": None}},
        "getCurrentValidation": {"id": "run_demo", "status": 200, "response": {"run_id": "run_demo", "current_validation_status": "not_run", "as_of": run["created_at"], "scope_hash": None, "environment_hash": None, "reasons": [], "records": [], "next_cursor": None}},
    }
    return deepcopy(cases)


class ApiSchemaTests(unittest.TestCase):
    def test_creation_requires_explicit_execution_and_configuration(self):
        body = {
            "text": "Fix the failing parser test.", "execution_mode": "controlled_local",
            "model": {"provider_id": "configured_provider", "model_id": "configured_model"},
            "budget": {
                "max_model_attempts": 40, "max_attempts_per_step": 3, "max_total_tokens": 200000,
                "max_output_tokens_per_attempt": 4096, "max_active_seconds": 1800,
                "deadline_seconds": 86400, "max_graph_steps": 200,
            },
        }
        validate("api.schema.json", body, "CreateRunRequest")
        for missing in ("execution_mode", "model", "budget"):
            with self.subTest(missing=missing), self.assertRaises(ContractError):
                validate("api.schema.json", {key: value for key, value in body.items() if key != missing}, "CreateRunRequest")
        unsafe = deepcopy(body)
        unsafe["model"]["api_key"] = "must-not-be-persisted"
        with self.assertRaises(ContractError):
            validate("api.schema.json", unsafe, "CreateRunRequest")

    def test_pause_uses_its_generation_not_run_version(self):
        validate("api.schema.json", {"expected_pause_generation": 0}, "PauseRequest")
        for body in ({"expected_run_version": 2}, {"expected_pause_generation": -1}, {"expected_pause_generation": 1, "approve": True}):
            with self.subTest(body=body), self.assertRaises(ContractError):
                validate("api.schema.json", body, "PauseRequest")

    def test_guidance_cannot_become_an_answer_or_override_watermarks(self):
        validate("api.schema.json", {"kind": "guidance", "text": "Keep the public API compatible."}, "GuidanceRequest")
        for addition in ({"applied_input_seq": 7}, {"expected_run_version": 1}, {"decision": "approve"}):
            with self.subTest(addition=addition), self.assertRaises(ContractError):
                validate("api.schema.json", {"kind": "guidance", "text": "test", **addition}, "GuidanceRequest")
        with self.assertRaises(ContractError):
            validate("api.schema.json", {"kind": "answer", "text": "yes"}, "GuidanceRequest")

    def test_approval_requires_both_resource_versions_and_revision(self):
        body = {"decision": "approve", "approval_revision": 2, "expected_run_version": 7, "expected_approval_version": 1}
        validate("api.schema.json", body, "ApprovalDecisionRequest")
        for missing in body:
            with self.subTest(missing=missing), self.assertRaises(ContractError):
                validate("api.schema.json", {key: value for key, value in body.items() if key != missing}, "ApprovalDecisionRequest")
        with self.assertRaises(ContractError):
            validate("api.schema.json", {**body, "decision": "refresh"}, "ApprovalDecisionRequest")

    def test_recovery_requires_evidence_and_has_no_force_escape(self):
        validate("api.schema.json", {"action": "recheck", "expected_run_version": 9}, "RecoveryRequest")
        resolution = {"action": "resolve_call", "expected_run_version": 9, "call_id": "call_demo", "judgment": "stopped", "evidence_refs": ["artifact_demo"], "explanation": "Process identity was checked."}
        validate("api.schema.json", resolution, "RecoveryRequest")
        for body in ({"action": "resolve_call", "expected_run_version": 9}, {"action": "recheck", "expected_run_version": 9, "force": True}, {**resolution, "evidence_refs": []}):
            with self.subTest(body=body), self.assertRaises(ContractError):
                validate("api.schema.json", body, "RecoveryRequest")

    def test_bounded_pages_and_redacted_errors(self):
        validate("api.schema.json", {"items": [], "next_cursor": None}, "SessionPage")
        workspace = {"id": "workspace_demo", "name": "Demo", "canonical_root": "D:/code/demo", "created_at": "2026-12-05T00:00:00Z"}
        validate("api.schema.json", workspace, "Workspace")
        session = {"id": "session_demo", "workspace_id": workspace["id"], "title": "Demo", "created_at": workspace["created_at"], "archived_at": None, "current_run": None}
        with self.assertRaises(ContractError):
            validate("api.schema.json", {"items": [session] * 101, "next_cursor": None}, "SessionPage")
        error = {"request_id": "request_demo", "error": {"code": "VERSION_CONFLICT", "message": "Resource changed", "retryable": False, "details": {"current_version": 5}}}
        validate("api.schema.json", error, "ErrorResponse")
        error["error"]["details"]["environment"] = {"SECRET": "not-allowed"}
        with self.assertRaises(ContractError):
            validate("api.schema.json", error, "ErrorResponse")

    def test_run_waits_are_exclusive_and_input_watermarks_are_ordered(self):
        run = run_example()
        validate_run_invariants(run)
        for changes in (
            {"blocking_approval_id": "approval_demo", "blocking_question_id": "question_demo"},
            {"status": "waiting_input"},
            {"received_input_seq": 1, "applied_input_seq": 2},
            {"version": 9007199254740992},
            {"created_at": "2026-12-05T00:00:00"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_run_invariants({**run, **changes})

    def test_success_requires_active_control_complete_inputs_and_final_result(self):
        run = {**run_example(), "status": "succeeded", "finished_at": "2026-12-05T00:01:00Z", "result_message_id": "message_final"}
        validate_run_invariants(run)
        for changes in ({"pause_status": "paused"}, {"received_input_seq": 1}, {"cancel_requested_at": "2026-12-05T00:00:30Z"}, {"result_message_id": None}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_run_invariants({**run, **changes})

    def test_skipped_input_has_no_values_and_unapplied_input_has_a_reason(self):
        entry = {"id": "input_demo", "run_id": "run_demo", "input_seq": 1, "kind": "answer", "message_id": "message_demo", "received_at": "2026-12-05T00:00:00Z", "status": "received", "payload_hash": "a" * 64, "question_id": "question_demo", "question_revision": 1, "disposition": "skipped"}
        validate("api.schema.json", entry, "InputEntry")
        with self.assertRaises(ContractError):
            validate("api.schema.json", {**entry, "values": {}}, "InputEntry")
        with self.assertRaises(ContractError):
            validate("api.schema.json", {**entry, "status": "not_applied"}, "InputEntry")
        validate("api.schema.json", {**entry, "status": "not_applied", "not_applied_reason": "application_unconfirmed"}, "InputEntry")

    def test_message_content_or_snapshot_reference_is_complete(self):
        message = {"id": "message_demo", "session_id": "session_demo", "run_id": "run_demo", "role": "assistant", "status": "draft", "version": 1, "content_offset": 0, "created_at": "2026-12-05T00:00:00Z", "content": ""}
        validate("api.schema.json", message, "Message")
        with self.assertRaises(ContractError):
            validate("api.schema.json", {**message, "content_ref": "artifact_demo", "content_hash": "a" * 64}, "Message")
        with self.assertRaises(ContractError):
            validate("api.schema.json", {**message, "status": "partial"}, "Message")


class HttpContractTests(unittest.TestCase):
    def test_every_operation_has_valid_request_and_success_fixture(self):
        cases = http_examples()
        document = read_json(ROOT / "openapi.json")
        operations = {operation["operationId"] for path in document["paths"].values() for method, operation in path.items() if method in {"get", "post"}}
        self.assertEqual(set(cases), operations)
        self.assertEqual(len(cases), 19)
        for operation, case in cases.items():
            with self.subTest(operation=operation):
                validate_http_request(operation, case.get("body"), headers=case.get("headers"), path_params={"id": case["id"]} if "id" in case else None, query=case.get("query"))
                if operation == "streamRunEvents":
                    frame = case["response"]
                    validate_sse_event(frame["id"], frame["event"], frame["data"])
                    with self.assertRaises(ContractError) as raised:
                        validate_http_response(operation, case["status"], frame)
                    self.assertEqual(raised.exception.code, "STREAM_VALIDATION_REQUIRED")
                else:
                    validate_http_response(operation, case["status"], case["response"])

    def test_every_operation_resolves_its_error_contract(self):
        error = {"request_id": "request_demo", "error": {"code": "UNAUTHENTICATED", "message": "Authentication required", "retryable": False, "details": {}}}
        for operation in http_examples():
            with self.subTest(operation=operation):
                validate_http_response(operation, 401, error)
                with self.assertRaises(ContractError):
                    validate_http_response(operation, 401, {"error": "unstructured error"})

    def test_required_headers_versions_and_parameter_locations(self):
        case = http_examples()["pauseRun"]
        for headers in ({}, {"Idempotency-Key": "request_demo"}, {**case["headers"], "X-DevFlow-HITL-Version": "0"}, {**case["headers"], "Idempotency-Key": ""}):
            with self.subTest(headers=headers), self.assertRaises(ContractError):
                validate_http_request("pauseRun", case["body"], headers=headers, path_params={"id": "run_demo"})
        validate_http_request("pauseRun", case["body"], headers={key.lower(): value for key, value in case["headers"].items()}, path_params={"id": "run_demo"})
        with self.assertRaises(ContractError):
            validate_http_request("pauseRun", case["body"], headers=case["headers"], query={"id": "run_demo"})
        with self.assertRaises(ContractError):
            validate_http_request("pauseRun", case["body"], headers={**case["headers"], "idempotency-key": "duplicate"}, path_params={"id": "run_demo"})

    def test_bounds_unknown_parameters_and_body_fields(self):
        for query in ({"limit": 0}, {"limit": 101}, {"limit": "10"}, {"force": True}):
            with self.subTest(query=query), self.assertRaises(ContractError):
                validate_http_request("listSessions", query=query)
        with self.assertRaises(ContractError):
            validate_http_request("getHealth", {"force": True})
        case = http_examples()["submitGuidance"]
        with self.assertRaises(ContractError):
            validate_http_request("submitGuidance", {**case["body"], "decision": "approve"}, headers=case["headers"], path_params={"id": "run_demo"})

    def test_sse_cursor_header_and_query_must_agree(self):
        for headers, query in (({"Last-Event-ID": "run_other:4"}, {}), ({"Last-Event-ID": "run_demo:4"}, {"after_seq": 5}), ({"Last-Event-ID": "run_demo:0"}, {})):
            with self.subTest(headers=headers, query=query), self.assertRaises(ContractError):
                validate_http_request("streamRunEvents", headers=headers, path_params={"id": "run_demo"}, query=query)

    def test_status_codes_and_response_variants_match(self):
        cases = http_examples()
        with self.assertRaises(ContractError):
            validate_http_response("createRun", 201, {**cases["createRun"]["response"], "status": "running"})
        for status in (201, 302, 600, "200", True):
            with self.subTest(status=status), self.assertRaises(ContractError):
                validate_http_response("getHealth", status, cases["getHealth"]["response"])
        with self.assertRaises(ContractError):
            validate_http_response("getHealth", 503, cases["getHealth"]["response"])
        validate_http_response("getHealth", 503, {**cases["getHealth"]["response"], "status": "storage_fault", "durable": False, "admission_open": False})
        with self.assertRaises(ContractError):
            validate_http_response("pauseRun", 200, cases["pauseRun"]["response"])
        paused = deepcopy(cases["pauseRun"]["response"])
        paused["run"]["pause_status"] = "paused"
        validate_http_response("pauseRun", 200, paused)

    def test_snapshot_watermarks_ownership_and_codepoint_offsets(self):
        good = http_examples()["getRun"]["response"]
        bad = deepcopy(good)
        bad["inputs"]["received_input_seq"] = 1
        with self.assertRaises(ContractError):
            validate_http_response("getRun", 200, bad)
        for section, field, value in (("question", "run_id", "run_other"), ("question", "question_id", "question_other"), ("question", "context_revision", 1)):
            with self.subTest(section=section, field=field), self.assertRaises(ContractError):
                bad = deepcopy(good)
                bad[section][field] = value
                validate_http_response("getRun", 200, bad)
        for field, value in (("run_id", "run_other"), ("session_id", "session_other"), ("content_offset", 3)):
            with self.subTest(field=field), self.assertRaises(ContractError):
                bad = deepcopy(good)
                bad["messages"]["items"][0][field] = value
                validate_http_response("getRun", 200, bad)

    def test_input_pages_cannot_skip_or_falsify_application(self):
        good = http_examples()["listInputs"]["response"]
        for change in ({"status": "applied"}, {"input_seq": 2}):
            with self.subTest(change=change), self.assertRaises(ContractError):
                bad = deepcopy(good)
                bad["items"][0].update(change)
                validate_http_response("listInputs", 200, bad)
        bad = deepcopy(good)
        bad["received_input_seq"] = 3
        bad["items"].append({**bad["items"][0], "id": "input_next", "input_seq": 3})
        with self.assertRaises(ContractError):
            validate_http_response("listInputs", 200, bad)

    def test_approval_review_is_bound_typed_and_never_raw_artifact(self):
        response = http_examples()["decideApproval"]["response"]
        reference = {"mode": "reference", "content_ref": {"artifact_id": "artifact_review", "sha256": "e" * 64, "size_bytes": 256, "classification": "redacted_projection"}}
        response["approval"]["review"]["arguments_display"] = reference
        validate_http_response("decideApproval", 202, response)
        reference["content_ref"]["classification"] = "restricted_raw"
        with self.assertRaises(ContractError):
            validate_http_response("decideApproval", 202, response)
        response = http_examples()["decideApproval"]["response"]
        fields = response["approval"]["review"]["arguments_display"]["fields"]
        fields.append(deepcopy(fields[0]))
        with self.assertRaises(ContractError):
            validate_http_response("decideApproval", 202, response)
        response = http_examples()["decideApproval"]["response"]
        response["approval"]["run_id"] = "run_other"
        with self.assertRaises(ContractError):
            validate_http_response("decideApproval", 202, response)


if __name__ == "__main__":
    unittest.main()
