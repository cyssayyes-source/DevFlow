"""Pure role consumption of original large-attempt Provider artifacts.

Provider transport is an offline fixture; runtime adoption is a caller boundary.
These tests do not claim new-mode Gateway settlement or role registration.
"""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import unittest
from unittest.mock import AsyncMock, patch

from contracts import model_attempt_v1 as attempts
from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis, DecisionSource
from devflow.agent.role_output import RoleOutputError, bind_role_output, prepare_role_output, role_output_schema
from devflow.agent.role_output_attempt import (
    PreparedAttemptRoleOutput, bind_attempt_role_output, prepare_attempt_role_output,
)
from devflow.agent.role_output_v2 import (
    bind_generic_role_output, decode_tool_candidate, prepare_generic_role_output,
)
from devflow.infrastructure.models.attempt_providers import (
    ADAPTER_VERSION, AttemptDeepSeekProvider, AttemptOpenAIProvider,
)
from devflow.infrastructure.models import documents_v2
from devflow.runtime.ports.agent import ToolGroup
from devflow.runtime.ports.context import SourceGuard
from tests.agent import test_role_output as frozen
from tests.agent import test_role_output_v2 as generic_roles
from tests.models import generic_fixtures
from tests.models.provider_fixtures import PROVIDERS, FixtureTransport


class AttemptRoleOutputTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.text_fixture = frozen.RoleOutputTests()
        self.text_fixture.setUp()

    async def arguments(self, provider="openai", *, role="actor", payload=None, number=101):
        original_profile = generic_fixtures.profile
        with patch.object(generic_fixtures, "profile", lambda name: {
            **original_profile(name), "adapter_version": ADAPTER_VERSION,
        }):
            original, request, artifacts, credentials, _, material = (
                await generic_fixtures.make_generic_provider(provider, role=role)
            )
        await original.aclose()
        request.update(contract_version=attempts.CONTRACT_VERSION, attempt_no=number)
        transport = FixtureTransport(provider)
        transport.response = generic_fixtures.tool_response(provider)
        implementation = AttemptOpenAIProvider if provider == "openai" else AttemptDeepSeekProvider
        adapter = implementation(original._binding, artifacts=artifacts, credentials=credentials,
                                 transport=transport, tool_artifacts=material.artifacts.objects)
        self.addAsyncCleanup(adapter.aclose)
        if payload is not None:
            text = frozen.canonical(payload).decode("utf-8")
            transport.response = ({"status": "completed", "output": [{"type": "message", "role": "assistant",
                "status": "completed", "content": [{"type": "output_text", "text": text}]}]}
                if provider == "openai" else {"choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": text, "reasoning_content": "opaque fixture reasoning"}}]})
        result = await adapter.request(request)
        await adapter.aclose()
        attempts.validate_attempt_result(result, request=request)
        self.assertEqual(result["status"], "completed", result)
        context = request["step"]["context"]
        guard = SourceGuard("assembly", sha256(frozen.canonical(context)).hexdigest(),
                            sha256(b"[]").hexdigest(), "a" * 64, ())
        basis = DecisionBasis(context["run_id"], context["execution_epoch"], context["based_input_seq"],
                              context["context_revision"], guard, "b" * 64)
        source = DecisionSource(basis, request["step"]["model_step_id"], request["attempt_id"],
                                result["response_ref"]["artifact_id"])
        return dict(role=role, expected_schema=role_output_schema(role), source=source, current_basis=basis,
                    request=request, response_ref=result["response_ref"],
                    response_bytes=await artifacts.read(result["response_ref"]),
                    known_evidence_ids=frozenset({"observation-1"}), current_criteria=(self.text_fixture.criterion,),
                    plan_pointer=self.text_fixture.pointer, plan_requirements=self.text_fixture.requirements,
                    question_key="runtime-question"), artifacts, credentials

    def bind(self, prepared, args, **options):
        return bind_attempt_role_output(prepared, source=args["source"],
            registered_ref=frozen.reference(prepared.content, "registered_candidate"), **options)

    async def test_output_structure_is_checked_once_during_preparation(self):
        args, _, _ = await self.arguments(payload={"kind": "step_candidate", "rationale": "Answer checked",
                                                  "evidence_ids": []})
        with patch.object(documents_v2, "validate", wraps=documents_v2.validate) as validate:
            prepare_attempt_role_output(**args)
        outputs = [call for call in validate.call_args_list if "ModelOutput" in call.args]
        self.assertEqual(len(outputs), 1)

    async def test_native_candidates_preserve_complete_originals_without_io(self):
        for provider in PROVIDERS:
            args, artifacts, credentials = await self.arguments(provider)
            original = deepcopy(args)
            with patch.object(artifacts, "read", AsyncMock(side_effect=AssertionError("read"))), \
                    patch.object(artifacts, "write", AsyncMock(side_effect=AssertionError("write"))), \
                    patch.object(credentials, "resolve", AsyncMock(side_effect=AssertionError("secret"))):
                prepared = prepare_attempt_role_output(**args)
                artifacts.read.assert_not_called()
                artifacts.write.assert_not_called()
                credentials.resolve.assert_not_called()
            self.assertIs(type(prepared), PreparedAttemptRoleOutput)
            self.assertEqual(args, original)
            output = loads(args["response_bytes"])
            self.assertEqual(decode_tool_candidate(prepared.content)["model_output"], output)
            self.assertEqual(output["contract_version"], "model.v2")
            group = ToolGroup("original_group", ("internal_call",))
            decision = self.bind(prepared, args, tool_group=group)
            self.assertEqual((decision.source, decision.group_ref), (args["source"], group.group_ref))

    async def test_text_roles_keep_existing_requirements_and_original_candidate_bytes(self):
        for index, case in enumerate(self.text_fixture.fixtures):
            with self.subTest(role=case["role"], kind=case["payload"]["kind"]):
                args, _, _ = await self.arguments(PROVIDERS[index % len(PROVIDERS)],
                    role=case["role"], payload=case["payload"])
                prepared = prepare_attempt_role_output(**args)
                self.assertEqual(prepared.kind, case["payload"]["kind"])
                self.assertEqual(self.bind(prepared, args).kind, prepared.kind)
                self.assertEqual(prepared.response_sha256, sha256(args["response_bytes"]).hexdigest())
                self.assertEqual(prepared, prepare_attempt_role_output(**deepcopy(args)))

    async def test_full_request_digest_preserves_large_sequence_and_request_only_fields(self):
        args, _, _ = await self.arguments()
        baseline = prepare_attempt_role_output(**args)
        for updates in ({"attempt_no": attempts.MAX_ATTEMPT_NUMBER}, {"request_id": "other_request"},
                        {"budget_reservation_id": "other_reservation"}, {"credential_ref": "other_credential"}):
            request = {**deepcopy(args["request"]), **updates}
            with self.subTest(updates=updates):
                prepared = prepare_attempt_role_output(**{**args, "request": request})
                encoded = attempts.encode_attempt_document("ModelAttemptRequest", request)
                self.assertEqual(prepared.request_sha256, sha256(encoded).hexdigest())
                self.assertNotEqual(prepared.request_sha256, baseline.request_sha256)
                # These fields are absent from the output; A binds the original result/request.
                self.assertEqual(prepared.content, baseline.content)
        for number in (0, True, 101.0, attempts.MAX_ATTEMPT_NUMBER + 1):
            with self.subTest(number=number), self.assertRaises(RoleOutputError):
                prepare_attempt_role_output(**{**args, "request": {**args["request"], "attempt_no": number}})

    async def test_both_entrypoints_and_binders_reject_automatic_protocol_switching(self):
        args, _, _ = await self.arguments(number=1)
        prepared = prepare_attempt_role_output(**args)
        for prepare in (prepare_role_output, prepare_generic_role_output):
            with self.assertRaises(RoleOutputError):
                prepare(**args)
        for bind in (bind_role_output, bind_generic_role_output):
            with self.assertRaises(RoleOutputError):
                bind(prepared, registered_ref=frozen.reference(prepared.content, "candidate"), source=args["source"])
        fixture = generic_roles.GenericRoleOutputTests()
        fixture.setUp()
        old_args, _, _ = await fixture.arguments("deepseek")
        with self.assertRaises(RoleOutputError):
            prepare_attempt_role_output(**old_args)
        with self.assertRaises(RoleOutputError):
            self.bind(prepare_generic_role_output(**old_args), old_args)
        old_case = self.text_fixture.fixtures[0]
        frozen_args = self.text_fixture.arguments(old_case["role"], self.text_fixture.output(old_case["payload"]))
        with self.assertRaises(RoleOutputError):
            prepare_attempt_role_output(**frozen_args)
        with self.assertRaises(RoleOutputError):
            self.bind(prepare_role_output(**frozen_args), frozen_args)

    async def test_original_request_source_and_response_bindings_are_required(self):
        args, _, _ = await self.arguments()
        for mutate in (
            lambda r: r.update(attempt_id="other_attempt"),
            lambda r: r["step"].update(model_step_id="other_step"),
            lambda r: r["step"]["context"].update(run_id="other_run"),
            lambda r: r["step"]["model_profile"].update(model_id="other_model"),
            lambda r: r["step"]["tool_catalog"].update(catalog_id="other_catalog"),
            lambda r: r["step"]["tool_exposure_ref"].update(artifact_id="other_exposure"),
        ):
            request = deepcopy(args["request"])
            mutate(request)
            attempts.validate_attempt_request(request)
            with self.assertRaises(RoleOutputError):
                prepare_attempt_role_output(**{**args, "request": request})
        for changes in (
            {"role": "reporter", "expected_schema": role_output_schema("reporter")},
            {"expected_schema": role_output_schema("planner")},
            {"source": replace(args["source"], attempt_id="foreign_attempt")},
            {"current_basis": replace(args["current_basis"], evidence_digest="c" * 64)},
            {"response_bytes": args["response_bytes"] + b" "},
            {"response_ref": {**args["response_ref"], "artifact_id": "other_response"}},
        ):
            with self.subTest(changes=tuple(changes)), self.assertRaises(RoleOutputError):
                prepare_attempt_role_output(**{**args, **changes})

    async def test_continuation_and_provenance_tampering_cannot_hide_behind_valid_artifact_hash(self):
        args, _, _ = await self.arguments("deepseek")
        for mutate in (
            lambda o: o["message"]["continuation_ref"].update(source_attempt_id="other_attempt"),
            lambda o: o["message"]["provenance"].update(source_model_step_id="other_step"),
            lambda o: o["message"]["continuation_ref"]["tool_catalog"].update(catalog_id="other_catalog"),
            lambda o: o.update(finish_reason="length"),
        ):
            output = loads(args["response_bytes"])
            mutate(output)
            content = frozen.canonical(output)
            with self.assertRaises(RoleOutputError):
                prepare_attempt_role_output(**{**args, "response_bytes": content,
                    "response_ref": frozen.reference(content, args["source"].response_ref)})

    async def test_text_cannot_grant_authority_or_invent_evidence(self):
        case = next(c for c in self.text_fixture.fixtures if c["payload"]["kind"] == "accept_step")
        for field, value in (("evidence_ids", ["invented"]), ("criterion_ids", ["invented"]),
                             ("source", {"run_id": "model-owned"}), ("budget", 999)):
            args, _, _ = await self.arguments("deepseek", role=case["role"], payload={**case["payload"], field: value})
            with self.subTest(field=field), self.assertRaises(RoleOutputError):
                prepare_attempt_role_output(**args)

    async def test_binding_requires_original_registered_bytes_source_and_group(self):
        args, _, _ = await self.arguments()
        prepared = prepare_attempt_role_output(**args)
        for group in (None, ToolGroup("group", ("one", "two"))):
            with self.assertRaises(RoleOutputError):
                self.bind(prepared, args, tool_group=group)
        for changed in (replace(prepared, sha256="0" * 64), replace(prepared, source_sha256="0" * 64),
                        replace(prepared, content=prepared.content + b" ")):
            with self.assertRaises(RoleOutputError):
                self.bind(changed, args, tool_group=ToolGroup("group", ("one",)))
        with self.assertRaises(RoleOutputError):
            bind_attempt_role_output(prepared, source=args["source"], tool_group=ToolGroup("group", ("one",)),
                registered_ref=frozen.reference(b"foreign bytes", "candidate"))


if __name__ == "__main__":
    unittest.main()
