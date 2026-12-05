from copy import deepcopy
import json
import unittest

from contracts import modules as v1
from contracts.modules_v2 import (
    SCHEMA, validate_continuation_ref, validate_model_input, validate_model_output,
    validate_module_request, validate_module_response,
)
from contracts.tests.test_modules import artifact, context, invocation, message, position
from contracts.validation import ContractError, ROOT, read_json, registry, validate


def profile(provider="openai"):
    return {
        "provider_id": provider, "model_id": "configured-model", "config_version": 1,
        "adapter_version": "adapter_v1", "capability_version": "capabilities_v1",
        "api_profile": "openai.responses.v1" if provider == "openai" else "deepseek.chat-completions.v1",
    }


def provenance(*, model=False, **fields):
    return {
        "source_model_step_id": "step_demo" if model else None,
        "source_attempt_id": "attempt_demo" if model else None, "source_input_entry_id": None,
        "based_input_seq": 0 if model else None, "context_revision": 0 if model else None,
        "usage_class": "process", "superseded_reason": None, **fields,
    }


def continuation(provider="openai"):
    return {
        "schema_version": 1, "model_profile": profile(provider), "source_run_id": "run_demo",
        "source_model_step_id": "step_demo", "source_attempt_id": "attempt_demo", "artifact": artifact(),
    }


def wrapper(role="user", *, provider="openai", replay=False, **fields):
    return {
        "message": message(role, **fields), "provenance": provenance(model=role == "assistant"),
        "continuation_ref": continuation(provider) if replay else None,
    }


def bundle(provider="openai", messages=None):
    return {
        "schema_version": 2, "context": context(), "model_profile": profile(provider),
        "messages": messages if messages is not None else [wrapper(), wrapper("assistant", provider=provider, replay=True)],
    }


def step(provider="openai"):
    return {
        "context": context(), "model_step_id": "step_demo", "expected_step_version": 1,
        "input_ref": artifact(), "input_hash": "a" * 64, "model_profile": profile(provider),
        "max_output_tokens": 4096, "timeout_seconds": 60, "tools": [{"name": "list_files", "version": 1}],
    }


def attempt(provider="openai"):
    return {
        "step": step(provider), "attempt_id": "attempt_demo", "attempt_no": 1, "execution_epoch": 2,
        "request_id": "request_demo", "budget_reservation_id": "budget_demo", "credential_ref": "credential-opaque",
    }


def output(provider="openai"):
    return {
        "schema_version": 2, "context": context(), "model_profile": profile(provider),
        "model_step_id": "step_demo", "attempt_id": "attempt_demo", "finish_reason": "stop",
        "message": wrapper("assistant", provider=provider, replay=True),
    }


def result(provider="openai"):
    return {
        "status": "completed", "context": context(), "model_profile": profile(provider),
        "model_step_id": "step_demo", "attempt_id": "attempt_demo", "attempt_no": 1, "execution_epoch": 2,
        "response_complete": True, "local_finished_at": "2026-12-05T00:00:00Z", "finish_reason": "stop",
        "response_ref": artifact(), "continuation_ref": continuation(provider), "error_code": None,
        "usage": {"input_tokens": None, "output_tokens": None, "cached_input_tokens": None, "measurement_quality": "unknown"},
    }


def input_batch():
    return {
        "context": context(), "position": position(), "batch_id": "batch_demo", "from_seq": 1, "to_seq": 2,
        "previous_context_revision": 0, "context_revision": 1, "input_ids_hash": "a" * 64,
        "inputs_ref": artifact(), "execution_epoch": 2, "expected_applied_input_seq": 0,
    }


def batch_response():
    return {
        "status": "checkpoint_saved", "context": {**context(), "based_input_seq": 2, "context_revision": 1},
        "batch_id": "batch_demo", "from_seq": 1, "to_seq": 2, "input_ids_hash": "a" * 64,
        "checkpoint_ref": "new-checkpoint", "execution_epoch": 2, "expected_applied_input_seq": 0,
        "previous_context_revision": 0,
    }


class ModuleV2Tests(unittest.TestCase):
    def test_catalog_preserves_all_twenty_methods_and_explicit_v1_references(self):
        catalog = read_json(ROOT / "modules.v2.json")
        validate(SCHEMA, catalog)
        original = {item["id"]: item for item in read_json(ROOT / "modules.json")["contracts"]}
        self.assertEqual(len(catalog["contracts"]), 20)
        self.assertEqual({item["id"] for item in catalog["contracts"]}, set(original))
        changed = {"graph.apply_inputs", "model.generate", "model.request", "storage.append_events"}
        for item in catalog["contracts"]:
            self.assertEqual(item["method"], original[item["id"]]["method"])
            for key in ("request_schema", "response_schema"):
                registry().resolver().lookup(item[key])
                expected_version = 2 if item["id"] in changed else 1
                self.assertIn(f"/v{expected_version}/", item[key])
            validate(item["response_schema"], {"status": "error", "error_code": "BOUNDARY_REJECTED", "summary": "Rejected", "retryable": False, "evidence_ref": None})

    def test_profiles_and_continuation_metadata_survive_json_roundtrip(self):
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                value = bundle(provider)
                replayed = json.loads(json.dumps(value))
                self.assertEqual(replayed, value)
                validate_model_input(replayed, request=step(provider))
                validate_model_output(json.loads(json.dumps(output(provider))), request=attempt(provider))
                validate_module_response("model.request", result(provider), request=attempt(provider))
                validate_module_response("model.generate", result(provider), request=step(provider))

    def test_provider_profile_pairs_and_full_profile_versions_are_bound(self):
        changed = bundle()
        changed["model_profile"]["api_profile"] = "deepseek.chat-completions.v1"
        with self.assertRaises(ContractError):
            validate_model_input(changed)
        for field, value in (("model_id", "different-model"), ("config_version", 2), ("adapter_version", "adapter_v2"), ("capability_version", "capabilities_v2")):
            changed = bundle()
            changed["messages"][1]["continuation_ref"]["model_profile"][field] = value
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_model_input(changed)

    def test_continuation_is_restricted_raw_and_bound_to_exact_source(self):
        valid = continuation()
        validate_continuation_ref(valid, model_profile=profile(), run_id="run_demo", model_step_id="step_demo", attempt_id="attempt_demo")
        for field, value in (("source_run_id", "other_run"), ("source_model_step_id", "other_step"), ("source_attempt_id", "other_attempt"), ("schema_version", 2)):
            changed = bundle()
            changed["messages"][1]["continuation_ref"][field] = value
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_model_input(changed)
        changed = bundle()
        changed["messages"][1]["continuation_ref"]["artifact"]["classification"] = "redacted_projection"
        with self.assertRaises(ContractError):
            validate_model_input(changed)

    def test_continuation_cannot_be_attached_to_user_or_unsourced_message(self):
        for role in ("user", "system"):
            with self.subTest(role=role), self.assertRaises(ContractError):
                validate_model_input(bundle(messages=[wrapper(role, replay=True)]))
        changed = bundle()
        changed["messages"][1]["provenance"] = provenance()
        with self.assertRaises(ContractError):
            validate_model_input(changed)

    def test_replay_preserves_complete_tool_groups_and_explicit_not_executed(self):
        assistant = wrapper("assistant", replay=True, tool_calls=[{"provider_call_id": "provider_call", "invocation": invocation()}])
        tool = wrapper("tool", tool_call_id="provider_call", tool_outcome="not_executed", content="Superseded by guidance")
        validate_model_input(bundle(messages=[assistant, tool, wrapper()]))
        invalid = ([assistant], [tool], [assistant, wrapper(), tool], [assistant, tool, tool], [assistant, tool, assistant, tool])
        for messages in invalid:
            with self.subTest(messages=messages), self.assertRaises(ContractError):
                validate_model_input(bundle(messages=messages))
        changed = deepcopy(tool)
        changed["message"]["content"] = " "
        with self.assertRaises(ContractError):
            validate_model_input(bundle(messages=[assistant, changed]))

    def test_output_has_exact_provenance_and_cannot_publish_run_result(self):
        for field, value in (("source_model_step_id", "other_step"), ("source_attempt_id", "other_attempt"), ("based_input_seq", 1), ("context_revision", 1), ("usage_class", "run_result")):
            changed = output()
            changed["message"]["provenance"][field] = value
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_model_output(changed)
        changed = output()
        changed["message"]["message"]["tool_calls"] = [{"provider_call_id": "provider_call", "invocation": invocation()}]
        with self.assertRaises(ContractError):
            validate_model_output(changed)
        changed["finish_reason"] = "tool_calls"
        validate_model_output(changed)
        validate_model_output(changed, request=attempt())
        no_tools = attempt()
        no_tools["step"]["tools"] = []
        with self.assertRaises(ContractError):
            validate_model_output(changed, request=no_tools)

    def test_provenance_for_history_is_not_rewritten_to_current_context(self):
        value = bundle()
        value["context"] = {**context(), "context_revision": 3, "based_input_seq": 5}
        value["messages"][1]["provenance"].update(usage_class="superseded", superseded_reason="New guidance")
        validate_model_input(value)
        self.assertEqual(value["messages"][1]["provenance"]["context_revision"], 0)
        for field, changed_value in (("superseded_reason", None), ("source_attempt_id", None), ("source_input_entry_id", "input_other")):
            changed = deepcopy(value)
            changed["messages"][1]["provenance"][field] = changed_value
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_model_input(changed)

    def test_attempt_input_hash_epoch_and_result_identity_cannot_drift(self):
        for field, value in (("input_hash", "b" * 64), ("expected_step_version", 0)):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_module_request("model.generate", {**step(), field: value})
        with self.assertRaises(ContractError):
            validate_module_request("model.request", {**attempt(), "execution_epoch": 1})
        for field, value in (("attempt_id", "attempt_other"), ("attempt_no", 2), ("execution_epoch", 1), ("model_step_id", "step_other"), ("model_profile", profile("deepseek")), ("context", {**context(), "context_revision": 1})):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_module_response("model.request", {**result(), field: value}, request=attempt())

    def test_complete_response_without_usage_is_valid_but_partial_is_not_completed(self):
        validate_module_response("model.request", result(), request=attempt())
        partial = {**result(), "response_complete": False}
        with self.assertRaises(ContractError):
            validate_module_response("model.request", partial, request=attempt())
        partial.update(status="failed", error_code="STREAM_INTERRUPTED", finish_reason="error", continuation_ref=None)
        validate_module_response("model.request", partial, request=attempt())
        partial["continuation_ref"] = continuation()
        with self.assertRaises(ContractError):
            validate_module_response("model.request", partial, request=attempt())
        changed = result()
        changed["usage"] = {"input_tokens": 2, "output_tokens": 1, "cached_input_tokens": 3, "measurement_quality": "measured"}
        with self.assertRaises(ContractError):
            validate_module_response("model.request", changed, request=attempt())

    def test_resolved_model_artifacts_are_bound_to_request_context_and_profile(self):
        for key, value in (("model_profile", profile("deepseek")), ("context", {**context(), "context_revision": 1})):
            changed_request = {**step(), key: value}
            with self.subTest(key=key), self.assertRaises(ContractError):
                validate_model_input(bundle(), request=changed_request)
        with self.assertRaises(ContractError):
            validate_model_output(output(), request={**attempt(), "attempt_id": "attempt_other"})

    def test_input_batch_epoch_watermark_and_revision_are_fixed(self):
        validate_module_response("graph.apply_inputs", batch_response(), request=input_batch())
        for field, value in (("execution_epoch", 1), ("expected_applied_input_seq", 1), ("from_seq", 2), ("to_seq", 0), ("context_revision", 2), ("previous_context_revision", 1)):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_module_request("graph.apply_inputs", {**input_batch(), field: value})
        for field, value in (("execution_epoch", 1), ("expected_applied_input_seq", 1), ("previous_context_revision", 1), ("batch_id", "other_batch"), ("input_ids_hash", "b" * 64), ("context", context())):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_module_response("graph.apply_inputs", {**batch_response(), field: value}, request=input_batch())

    def test_v1_v2_messages_are_explicitly_separated(self):
        old_input = {"schema_version": 1, "messages": [message()]}
        v1.validate_model_input(old_input)
        for check, value in ((v1.validate_model_input, bundle()), (validate_model_input, old_input), (v1.validate_model_output, output())):
            with self.assertRaises(ContractError):
                check(value)
        with self.assertRaises(ContractError):
            v1.validate_module_request("model.generate", step())
        with self.assertRaises(ContractError):
            v1.validate_module_request("graph.apply_inputs", input_batch())

    def test_unchanged_contracts_preserve_v1_binding_checks(self):
        request = {"context": context(), "position": position(), "continuation_id": "continuation_demo", "mode": "boundary", "pause_generation": 0}
        validate_module_request("graph.advance", request)
        with self.assertRaises(ContractError):
            validate_module_request("graph.advance", {**request, "position": {**position(), "graph_thread_id": "devflow:run:other"}})
        with self.assertRaises(ContractError) as caught:
            validate_module_request("not.registered", {})
        self.assertEqual(caught.exception.code, "UNKNOWN_MODULE_CONTRACT")

    def test_v2_event_append_accepts_usage_changes_and_binds_transaction_response(self):
        first = {"schema_version": 2, "type": "run.continued", "run_id": "run_demo", "seq": 2, "run_version": 3, "occurred_at": "2026-12-05T00:00:00Z", "payload": {"pause_generation": 2, "pause_status": "active"}}
        second = {**first, "type": "message.usage_changed", "seq": 3, "payload": {"message_id": "message_demo", "message_version": 2, "status": "final", **provenance(model=True), "usage_class": "superseded", "superseded_reason": "New guidance"}}
        request = {"run_id": "run_demo", "expected_run_version": 2, "transaction_id": "transaction_demo", "events": [first, second]}
        response = {"status": "staged", "transaction_id": "transaction_demo", "run_id": "run_demo", "first_seq": 2, "last_seq": 3, "run_version": 3}
        validate_module_response("storage.append_events", response, request=request)
        for field, value in (("transaction_id", "other_transaction"), ("run_id", "other_run"), ("first_seq", 1), ("last_seq", 4), ("run_version", 4)):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_module_response("storage.append_events", {**response, field: value}, request=request)
        for field, value in (("run_id", "other_run"), ("seq", 4), ("run_version", 2), ("run_version", 4)):
            with self.subTest(field=field, value=value), self.assertRaises(ContractError):
                validate_module_request("storage.append_events", {**request, "events": [first, {**second, field: value}]})

    def test_v2_event_append_rejects_legacy_and_mixed_batches_without_losing_semantic_checks(self):
        event = {"schema_version": 2, "type": "run.continued", "run_id": "run_demo", "seq": 2, "run_version": 3, "occurred_at": "2026-12-05T00:00:00Z", "payload": {"pause_generation": 2, "pause_status": "active"}}
        request = {"run_id": "run_demo", "expected_run_version": 2, "transaction_id": "transaction_demo", "events": [event]}
        legacy = {**event, "schema_version": 1}
        v1.validate_module_request("storage.append_events", {**request, "events": [legacy]})
        with self.assertRaises(ContractError):
            v1.validate_module_request("storage.append_events", request)
        for batch in ([legacy], [event, {**legacy, "seq": 3}], [legacy, {**event, "seq": 3}]):
            with self.subTest(batch=batch), self.assertRaises(ContractError):
                validate_module_request("storage.append_events", {**request, "events": batch})
        invalid_transition = {**event, "type": "run.status_changed", "payload": {"from": "succeeded", "to": "running"}}
        validate("https://schemas.devflow.invalid/v2/events.schema.json", invalid_transition)
        with self.assertRaises(ContractError):
            validate_module_request("storage.append_events", {**request, "events": [invalid_transition]})

    def test_result_timestamp_is_not_runtime_retirement_evidence(self):
        outcome = result()
        validate_module_response("model.request", outcome, request=attempt())
        record = {
            "id": outcome["attempt_id"], "run_id": outcome["context"]["run_id"],
            "model_step_id": outcome["model_step_id"], "attempt_no": outcome["attempt_no"],
            "execution_epoch": outcome["execution_epoch"], "status": outcome["status"],
            "local_finished_at": outcome["local_finished_at"], "local_retirement_ref": None,
            "response_complete": outcome["response_complete"], "response_ref": outcome["response_ref"]["artifact_id"],
        }
        with self.assertRaises(ContractError):
            validate("https://schemas.devflow.invalid/v2/runtime.schema.json", record, "ModelAttempt")


if __name__ == "__main__":
    unittest.main()
