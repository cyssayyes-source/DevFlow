"""Pure original-envelope binding, not compactor dispatch or business adoption."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict, replace
from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from contracts.model_attempt_v1 import MAX_ATTEMPT_NUMBER, encode_attempt_document
from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_facts import parse_factual_compaction_summary
from devflow.context.compaction_response import CompactionResponseError, parse_compaction_response
from devflow.infrastructure.models.attempt_providers import (
    ADAPTER_VERSION, AttemptDeepSeekProvider, AttemptOpenAIProvider,
)
from devflow.infrastructure.models.documents import MAX_DOCUMENT_BYTES
from devflow.infrastructure.models.documents_v2 import encode_model_document
from tests.context import test_compaction_facts as facts_support
from tests.context.test_compaction_summary import rehash
from tests.models import generic_fixtures


def reference(content, identifier="summary_output"):
    return {"artifact_id": identifier, "sha256": sha256(content).hexdigest(),
            "size_bytes": len(content), "classification": "restricted_raw"}


def fixture(protocol="model-attempt.v1"):
    documents = loads((Path(__file__).parents[2] / "contracts/fixtures/model-v2/valid.json").read_bytes())
    request, result, output = [deepcopy(documents[kind]) for kind in (
        "ModelAttemptRequest", "ModelAttemptResult", "ModelOutput",
    )]
    factual = facts_support.fixture()
    for value in (request["step"], result, output):
        value.update(role="compactor", context=deepcopy(factual["context"]))
    for continuation in (result["continuation_ref"], output["message"]["continuation_ref"]):
        continuation.update(role="compactor", source_run_id=factual["context"]["run_id"])
    output["message"]["provenance"].update(
        based_input_seq=factual["context"]["based_input_seq"],
        context_revision=factual["context"]["context_revision"],
    )
    output["message"]["message"].update(content=factual["body"].decode(), tool_calls=[])
    output["finish_reason"] = result["finish_reason"] = "stop"
    request["contract_version"] = result["contract_version"] = protocol
    request["attempt_no"] = result["attempt_no"] = 101 if protocol == "model-attempt.v1" else 100
    content = json.dumps(output, ensure_ascii=False, indent=2).encode()
    result["response_ref"] = reference(content)
    return dict(protocol=protocol, request=request, result=result, response_bytes=content,
                material=factual["material"], facts=factual["facts"])


def replace_output(arguments, mutate):
    changed = deepcopy(arguments)
    output = loads(changed["response_bytes"])
    mutate(output)
    changed["response_bytes"] = canonical_bytes(output)
    changed["result"]["response_ref"] = reference(changed["response_bytes"])
    return changed


class CompactionResponseTests(unittest.TestCase):
    def reject(self, arguments):
        with self.assertRaises(CompactionResponseError) as caught:
            parse_compaction_response(**arguments)
        self.assertEqual(caught.exception.code, "COMPACTION_RESPONSE_INVALID")
        self.assertEqual(str(caught.exception), "Compaction model response rejected")

    def test_explicit_protocols_preserve_complete_original_bindings(self):
        for protocol in ("model.v2", "model-attempt.v1"):
            with self.subTest(protocol=protocol):
                arguments = fixture(protocol)
                before = deepcopy(arguments)
                parsed = parse_compaction_response(**arguments)
                encode = encode_attempt_document if protocol == "model-attempt.v1" else encode_model_document
                self.assertEqual(parsed.protocol, protocol)
                self.assertEqual(parsed.request_sha256, sha256(encode("ModelAttemptRequest", arguments["request"])).hexdigest())
                self.assertEqual(parsed.result_sha256, sha256(encode("ModelAttemptResult", arguments["result"],
                    request=arguments["request"])).hexdigest())
                self.assertEqual(asdict(parsed.response_ref), arguments["result"]["response_ref"])
                output = loads(arguments["response_bytes"])
                expected = parse_factual_compaction_summary(
                    body=output["message"]["message"]["content"].encode(), material=arguments["material"],
                    context=arguments["request"]["step"]["context"], facts=arguments["facts"],
                )
                self.assertEqual(parsed.summary, expected)
                binding = {"format": "devflow.compaction-response.candidate.v1", "protocol": protocol,
                    "request_sha256": parsed.request_sha256, "result_sha256": parsed.result_sha256,
                    "response_ref": asdict(parsed.response_ref), "summary_sha256": expected.sha256}
                self.assertEqual(parsed.sha256, sha256(canonical_bytes(binding)).hexdigest())
                self.assertEqual(arguments, before)
                self.assertEqual(parsed, parse_compaction_response(**deepcopy(arguments)))
                with self.assertRaises(FrozenInstanceError):
                    parsed.request_sha256 = "0" * 64
                for authority in ("accepted", "retired", "ready", "adopted", "permission"):
                    self.assertFalse(hasattr(parsed, authority))

    def test_protocol_never_infers_falls_back_or_renumbers(self):
        for protocol in ("model.v2", "model-attempt.v1"):
            other = "model.v2" if protocol == "model-attempt.v1" else "model-attempt.v1"
            original = fixture(protocol)
            for selected in (other, None, "v2", "", 2):
                self.reject({**original, "protocol": selected})
            for key in ("request", "result"):
                changed = deepcopy(original)
                changed[key]["contract_version"] = other
                self.reject(changed)
            self.reject(replace_output(original, lambda value: value.update(contract_version="model-attempt.v1")))
        old = fixture("model.v2")
        old["request"]["attempt_no"] = old["result"]["attempt_no"] = 101
        self.reject(old)
        original = fixture()
        for number in (1, 101, MAX_ATTEMPT_NUMBER):
            changed = deepcopy(original)
            changed["request"]["attempt_no"] = changed["result"]["attempt_no"] = number
            parsed = parse_compaction_response(**changed)
            self.assertEqual(changed["request"]["attempt_no"], number)
            self.assertEqual(parsed.request_sha256,
                             sha256(encode_attempt_document("ModelAttemptRequest", changed["request"])).hexdigest())
        for number in (0, True, 101.0, MAX_ATTEMPT_NUMBER + 1):
            changed = deepcopy(original)
            changed["request"]["attempt_no"] = changed["result"]["attempt_no"] = number
            self.reject(changed)

    def test_full_request_fields_absent_from_output_still_change_binding(self):
        original = fixture()
        parsed = parse_compaction_response(**original)
        for updates in ({"request_id": "another_request"}, {"credential_ref": "another_credential"},
                        {"budget_reservation_id": "another_reservation"}):
            changed = deepcopy(original)
            changed["request"].update(updates)
            other = parse_compaction_response(**changed)
            self.assertNotEqual(other.request_sha256, parsed.request_sha256)
            self.assertNotEqual(other.sha256, parsed.sha256)
            self.assertEqual((other.summary, other.response_ref, other.result_sha256),
                             (parsed.summary, parsed.response_ref, parsed.result_sha256))
        changed = deepcopy(original)
        changed["result"]["local_finished_at"] = "2026-12-08T10:00:00Z"
        other = parse_compaction_response(**changed)
        self.assertNotEqual(other.result_sha256, parsed.result_sha256)
        self.assertNotEqual(other.sha256, parsed.sha256)

    def test_only_compactor_role_is_accepted_even_when_all_documents_match(self):
        for role in ("planner", "actor", "evaluator", "reporter"):
            changed = fixture()
            changed["request"]["step"]["role"] = changed["result"]["role"] = role
            changed["result"]["continuation_ref"]["role"] = role

            def mutate(output):
                output["role"] = output["message"]["continuation_ref"]["role"] = role

            changed = replace_output(changed, mutate)
            encode_attempt_document("ModelAttemptResult", changed["result"], request=changed["request"])
            self.reject(changed)

    def test_unaccepted_or_partial_result_cannot_use_an_intact_stop_output(self):
        for status in ("failed", "unknown"):
            changed = fixture()
            changed["result"].update(status=status, error_code="FIXTURE_FAILURE")
            encode_attempt_document("ModelAttemptResult", changed["result"], request=changed["request"])
            self.reject(changed)
        for reason in ("length", "content_filter", "error", "cancelled", "unknown"):
            changed = fixture()
            changed["result"].update(status="cancelled" if reason == "cancelled" else "failed",
                response_complete=False, finish_reason=reason, continuation_ref=None, error_code="FIXTURE_FAILURE")
            encode_attempt_document("ModelAttemptResult", changed["result"], request=changed["request"])
            self.reject(changed)

    def test_result_attempt_and_scope_must_match_original_request(self):
        for field, value in (("attempt_id", "other"), ("attempt_no", 102), ("execution_epoch", 2),
                             ("model_step_id", "other"), ("role", "actor")):
            changed = fixture()
            changed["result"][field] = value
            self.reject(changed)
        for mutate in (
            lambda value: value["step"]["model_profile"].update(model_id="other_model"),
            lambda value: value["step"]["tool_catalog"].update(catalog_id="other_catalog"),
            lambda value: value["step"]["tool_exposure_ref"].update(artifact_id="other_exposure"),
            lambda value: value["step"]["context"].update(run_id="other_run"),
        ):
            changed = fixture()
            mutate(changed["request"])
            encode_attempt_document("ModelAttemptRequest", changed["request"])
            self.reject(changed)

    def test_output_provenance_and_scope_are_checked_after_valid_raw_hash(self):
        original = fixture()
        for mutate in (
            lambda value: value.update(attempt_id="other_attempt"),
            lambda value: value["context"].update(context_revision=3),
            lambda value: value["message"]["provenance"].update(source_model_step_id="other_step"),
            lambda value: value["message"]["provenance"].update(usage_class="run_result"),
            lambda value: value["message"]["message"].update(role="user"),
            lambda value: value.update(finish_reason="length"),
        ):
            self.reject(replace_output(original, mutate))
        tool_call = loads((Path(__file__).parents[2] / "contracts/fixtures/model-v2/valid.json").read_bytes())[
            "ModelOutput"]["message"]["message"]["tool_calls"]
        self.reject(replace_output(original, lambda value: value["message"]["message"].update(tool_calls=tool_call)))

    def test_original_continuation_metadata_is_compared_in_full(self):
        original = fixture()
        for field, value in (("artifact_id", "different_original"), ("sha256", "e" * 64),
                             ("size_bytes", 65), ("classification", "redacted_projection")):
            changed = deepcopy(original)
            changed["result"]["continuation_ref"]["artifact"][field] = value
            self.reject(changed)
        self.reject(replace_output(original,
            lambda value: value["message"]["continuation_ref"].update(source_run_id="foreign")))

    def test_only_original_response_bytes_with_exact_raw_ref_are_used(self):
        original = fixture()
        for field, value in (("sha256", "a" * 64), ("size_bytes", 0), ("size_bytes", True),
                             ("classification", "redacted_projection")):
            changed = deepcopy(original)
            changed["result"]["response_ref"][field] = value
            self.reject(changed)
        self.reject({**original, "response_bytes": original["response_bytes"] + b" "})
        changed = deepcopy(original)
        changed["response_bytes"] += b" "
        changed["result"]["response_ref"] = reference(changed["response_bytes"])
        other, parsed = parse_compaction_response(**changed), parse_compaction_response(**original)
        self.assertEqual(other.summary, parsed.summary)
        self.assertNotEqual(other.response_ref, parsed.response_ref)
        self.assertNotEqual(other.sha256, parsed.sha256)

    def test_strict_json_limits_and_fixed_errors_do_not_echo_payload(self):
        original = fixture()
        for content in (b"", b"null", b"[]", b"\xff", b"NaN", b"[" * 1000 + b"]" * 1000,
                        b'{"secret":"DO_NOT_ECHO","secret":"again"}',
                        bytearray(original["response_bytes"]), b"x" * (MAX_DOCUMENT_BYTES + 1)):
            changed = deepcopy(original)
            changed["response_bytes"] = content
            changed["result"]["response_ref"] = reference(content)
            self.reject(changed)
        for body in ('{"secret":"DO_NOT_ECHO"}', '{"goals":[],"goals":[]}', "x" * (64 * 1024 + 1)):
            self.reject(replace_output(original, lambda value: value["message"]["message"].update(content=body)))

    def test_factual_bytes_and_source_context_remain_required(self):
        original = fixture()
        self.reject({**original, "facts": original["facts"][:-1]})
        fact = original["facts"][0]
        self.reject({**original, "facts": (replace(fact, content=fact.content + b" "), *original["facts"][1:])})
        material = original["material"]
        changed = rehash(replace(material, source_guard=replace(material.source_guard, context_sha256="f" * 64)))
        self.reject({**original, "material": changed})

    def test_candidate_hash_binds_material_but_does_not_claim_input_selection(self):
        original = fixture()
        parsed = parse_compaction_response(**original)
        material = original["material"]
        changed = rehash(replace(material, source_guard=replace(material.source_guard, manifest_sha256="f" * 64)))
        other = parse_compaction_response(**{**original, "material": changed})
        self.assertEqual(other.request_sha256, parsed.request_sha256)
        self.assertNotEqual(other.summary.sha256, parsed.summary.sha256)
        self.assertNotEqual(other.sha256, parsed.sha256)
        # Runtime, not this parser, must establish which material was actually
        # selected for the request and whether that original response was adopted.
        self.assertFalse(hasattr(other, "selection_verified"))


class CompactionProviderOutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_provider_outputs_and_explicit_envelopes_without_parser_io(self):
        factual = facts_support.fixture()
        for provider in ("openai", "deepseek"):
            for protocol in ("model.v2", "model-attempt.v1"):
                with self.subTest(provider=provider, protocol=protocol):
                    profile = generic_fixtures.profile
                    with patch.object(generic_fixtures, "profile", lambda name: {
                        **profile(name), "adapter_version": ADAPTER_VERSION,
                    }):
                        original, request, artifacts, credentials, transport, material = (
                            await generic_fixtures.make_generic_provider(provider, role="compactor")
                        )
                    self.addAsyncCleanup(original.aclose)
                    bundle = loads(await artifacts.read(request["step"]["input_ref"]))
                    request["step"]["context"] = bundle["context"] = deepcopy(factual["context"])
                    input_ref = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
                    request["step"].update(input_ref=input_ref, input_hash=input_ref["sha256"])
                    adapter = original
                    if protocol == "model-attempt.v1":
                        await original.aclose()
                        request.update(contract_version=protocol, attempt_no=101)
                        implementation = AttemptOpenAIProvider if provider == "openai" else AttemptDeepSeekProvider
                        transport = generic_fixtures.FixtureTransport(provider)
                        adapter = implementation(original._binding, artifacts=artifacts, credentials=credentials,
                            transport=transport, tool_artifacts=material.artifacts.objects)
                        self.addAsyncCleanup(adapter.aclose)
                    text = factual["body"].decode()
                    transport.response = ({"status": "completed", "output": [{"type": "message", "role": "assistant",
                        "status": "completed", "content": [{"type": "output_text", "text": text}]}],
                        "usage": {"input_tokens": 13, "output_tokens": 7}} if provider == "openai" else
                        {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text,
                            "reasoning_content": "original private reasoning"}}],
                         "usage": {"prompt_tokens": 13, "completion_tokens": 7}})
                    result = await adapter.request(request)
                    await adapter.aclose()
                    self.assertEqual(result["status"], "completed", result)
                    content = await artifacts.read(result["response_ref"])
                    with patch.object(artifacts, "read", AsyncMock(side_effect=AssertionError("parser read"))), \
                            patch.object(artifacts, "write", AsyncMock(side_effect=AssertionError("parser write"))), \
                            patch.object(credentials, "resolve", AsyncMock(side_effect=AssertionError("parser secret"))), \
                            patch.object(transport, "send", AsyncMock(side_effect=AssertionError("parser send"))):
                        parsed = parse_compaction_response(protocol=protocol, request=request, result=result,
                            response_bytes=content, material=factual["material"], facts=factual["facts"])
                        for operation in (artifacts.read, artifacts.write, credentials.resolve, transport.send):
                            operation.assert_not_called()
                    self.assertEqual(parsed.summary.facts, factual["facts"])
                    self.assertEqual(parsed.response_ref.sha256, sha256(content).hexdigest())
                    self.assertEqual(len(transport.calls), 1)
                    self.assertTrue(transport.closed and transport.drained)


if __name__ == "__main__":
    unittest.main()
