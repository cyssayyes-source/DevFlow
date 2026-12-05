from copy import deepcopy
import unittest

from contracts.modules import validate_model_input, validate_model_output, validate_module_request, validate_module_response
from contracts.validation import ContractError, ROOT, read_json, registry, schema_uri, validate


def context():
    return {"run_id": "run_demo", "workspace_id": "workspace_demo", "execution_epoch": 2, "context_revision": 0, "based_input_seq": 0}


def position():
    return {"graph_thread_id": "devflow:run:run_demo", "graph_version": "graph_v1", "state_schema_version": 1, "checkpoint_ref": "checkpoint-opaque"}


def artifact():
    return {"artifact_id": "artifact_demo", "sha256": "a" * 64, "size_bytes": 100, "classification": "restricted_raw"}


def invocation():
    return {"name": "list_files", "version": 1, "arguments": {"path": ".", "recursive": False, "max_entries": 10}}


def message(role="user", **fields):
    return {"role": role, "content": "Message", "tool_calls": [], "tool_call_id": None, "tool_outcome": None, **fields}


class ModuleContractTests(unittest.TestCase):
    def test_schema_fixtures(self):
        for fixture in read_json(ROOT / "fixtures" / "modules.json"):
            with self.subTest(name=fixture["name"]):
                if fixture["valid"]:
                    validate(fixture["schema"], fixture["value"], fixture["definition"])
                else:
                    with self.assertRaises(ContractError):
                        validate(fixture["schema"], fixture["value"], fixture["definition"])

    def test_every_module_contract_has_resolvable_request_response_and_failure(self):
        catalog = read_json(ROOT / "modules.json")
        validate("modules.schema.json", catalog)
        identities = [item["id"] for item in catalog["contracts"]]
        self.assertEqual(len(set(identities)), len(identities))
        self.assertTrue({"runtime.begin_tool", "graph.advance", "graph.resume", "graph.apply_inputs", "tools.execute", "model.generate", "model.request", "execution.capabilities", "execution.prepare", "execution.start", "execution.stop", "execution.inspect", "execution.collect", "execution.dispose", "workspace.inspect", "workspace.write", "storage.append_events"}.issubset(identities))
        for item in catalog["contracts"]:
            for key in ("request_schema", "response_schema"):
                registry().resolver().lookup(schema_uri(item[key]))
            validate(item["response_schema"], {"status": "error", "error_code": "BOUNDARY_REJECTED", "summary": "Rejected", "retryable": False, "evidence_ref": None})

    def test_graph_continuation_cannot_fabricate_interrupt_or_change_thread(self):
        request = {"context": context(), "position": position(), "continuation_id": "continuation_demo", "mode": "boundary", "pause_generation": 0}
        validate_module_request("graph.advance", request)
        for changed in ({**request, "intent": {}}, {**request, "position": {**position(), "graph_thread_id": "devflow:run:other"}}, {**request, "position": {**position(), "checkpoint_ref": None}}):
            with self.assertRaises(ContractError):
                validate_module_request("graph.advance", changed)

    def test_resume_requires_matching_checkpoint_epoch_and_wait_kind(self):
        request = {"context": context(), "position": position(), "dispatch_epoch": 2, "intent": {"intent_id": "intent_demo", "wait_kind": "question", "approval_id": None, "question_id": "question_demo", "wait_revision": 1, "kind": "answer", "expected_interrupt_ref": "interrupt-opaque", "expected_checkpoint_ref": "checkpoint-opaque", "payload_ref": "entry_demo"}}
        validate_module_request("graph.resume", request)
        for field, value in (("expected_checkpoint_ref", "old-checkpoint"), ("kind", "decision"), ("approval_id", "approval_other")):
            changed = deepcopy(request)
            changed["intent"][field] = value
            with self.assertRaises(ContractError):
                validate_module_request("graph.resume", changed)
        with self.assertRaises(ContractError):
            validate_module_request("graph.resume", {**request, "dispatch_epoch": 1})

    def test_input_batch_is_fixed_and_confirmation_has_the_new_watermark(self):
        request = {"context": context(), "position": position(), "batch_id": "batch_demo", "from_seq": 1, "to_seq": 2, "previous_context_revision": 0, "context_revision": 1, "input_ids_hash": "a" * 64, "inputs_ref": artifact()}
        response = {"status": "checkpoint_saved", "context": {**context(), "based_input_seq": 2, "context_revision": 1}, "batch_id": "batch_demo", "from_seq": 1, "to_seq": 2, "input_ids_hash": "a" * 64, "checkpoint_ref": "new-checkpoint"}
        validate_module_response("graph.apply_inputs", response, request=request)
        for changes in ({"from_seq": 0}, {"to_seq": 0}, {"context_revision": 2}, {"previous_context_revision": 1}):
            with self.assertRaises(ContractError):
                validate_module_request("graph.apply_inputs", {**request, **changes})
        with self.assertRaises(ContractError):
            validate_module_response("graph.apply_inputs", {**response, "context": context()}, request=request)

    def test_tool_execution_cannot_change_the_reserved_plan(self):
        plan = {"context": context(), "call_id": "call_demo", "invocation": invocation(), "arguments_hash": "a" * 64, "execution_policy_digest": "b" * 64, "cwd": ".", "preconditions_ref": artifact()}
        reservation = {"status": "reserved", "context": context(), "call_id": "call_demo", "reservation_id": "reservation_demo", "run_version": 3, "execution_policy_digest": "b" * 64}
        validate_module_request("tools.execute", {"plan": plan, "reservation": reservation})
        for changes in ({"call_id": "other_call"}, {"execution_policy_digest": "c" * 64}, {"context": {**context(), "execution_epoch": 1}}):
            with self.assertRaises(ContractError):
                validate_module_request("tools.execute", {"plan": plan, "reservation": {**reservation, **changes}})

    def test_capabilities_cannot_downgrade_mode_or_contradict_themselves(self):
        request = {"backend_id": "backend_demo", "execution_mode": "isolated_container"}
        response = {"status": "verified", "backend_id": "backend_demo", "execution_mode": "isolated_container", "supported": ["filesystem_read"], "unsupported": ["git_observation"], "environment_digest": "a" * 64, "checked_at": "2026-12-05T00:00:00Z"}
        validate_module_response("execution.capabilities", response, request=request)
        for changes in ({"execution_mode": "controlled_local"}, {"unsupported": ["filesystem_read"]}):
            with self.assertRaises(ContractError):
                validate_module_response("execution.capabilities", {**response, **changes}, request=request)

    def test_event_append_is_bound_to_one_run_version_and_order(self):
        event = {"schema_version": 1, "type": "run.continued", "run_id": "run_demo", "seq": 2, "run_version": 3, "occurred_at": "2026-12-05T00:00:00Z", "payload": {"pause_generation": 2, "pause_status": "active"}}
        request = {"run_id": "run_demo", "expected_run_version": 2, "transaction_id": "transaction_demo", "events": [event]}
        validate_module_request("storage.append_events", request)
        for changes in ({"run_id": "other_run"}, {"run_version": 5}):
            with self.assertRaises(ContractError):
                validate_module_request("storage.append_events", {**request, "events": [{**event, **changes}]})
        with self.assertRaises(ContractError):
            validate_module_request("storage.append_events", {**request, "events": [event, {**event, "seq": 4}]})

    def test_model_input_requires_complete_tool_groups_and_explicit_not_executed(self):
        assistant = message("assistant", tool_calls=[{"provider_call_id": "provider_call", "invocation": invocation()}])
        tool = message("tool", tool_call_id="provider_call", tool_outcome="not_executed", content="Superseded by guidance")
        validate_model_input({"schema_version": 1, "messages": [assistant, tool, message()]})
        for messages in ([assistant], [tool], [assistant, message(), tool], [assistant, tool, tool], [assistant, {**tool, "content": ""}]):
            with self.assertRaises(ContractError):
                validate_model_input({"schema_version": 1, "messages": messages})

    def test_complete_model_output_validates_each_tool_and_finish_reason(self):
        output = {"schema_version": 1, "finish_reason": "tool_calls", "message": message("assistant", tool_calls=[{"provider_call_id": "provider_call", "invocation": invocation()}])}
        validate_model_output(output)
        for changes in ({"finish_reason": "length"}, {"finish_reason": "stop"}):
            with self.assertRaises(ContractError):
                validate_model_output({**output, **changes})
        changed = deepcopy(output)
        changed["message"]["tool_calls"][0]["invocation"]["arguments"]["approved"] = True
        with self.assertRaises(ContractError):
            validate_model_output(changed)


if __name__ == "__main__":
    unittest.main()
