from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

from contracts.validation import loads, read_json
from devflow.agent.decisions import DecisionBasis, DecisionSource
from devflow.agent.role_output import RoleOutputError, bind_role_output, prepare_role_output, role_output_schema
from devflow.agent.role_output_v2 import (
    bind_generic_role_output, decode_tool_candidate, encode_tool_candidate, prepare_generic_role_output,
)
from devflow.runtime.ports.agent import ToolGroup
from devflow.runtime.ports.context import SourceGuard
from tests.agent import test_role_output as frozen
from tests.agent.test_role_output import canonical, reference
from tests.models.generic_fixtures import make_generic_provider
from tests.models.provider_fixtures import PROVIDERS


class GenericRoleOutputTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.text_fixture = frozen.RoleOutputTests()
        self.text_fixture.setUp()

    async def arguments(self, provider, role="actor", payload=None):
        adapter, request, artifacts, credentials, transport, _ = await make_generic_provider(
            provider, role=role, expose_tools=role in {"planner", "actor"})
        if payload is not None:
            text = canonical(payload).decode("utf-8")
            if provider == "openai":
                transport.response = {"status": "completed", "output": [{"type": "message", "role": "assistant",
                    "status": "completed", "content": [{"type": "output_text", "text": text}]}]}
            else:
                transport.response = {"choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": text, "reasoning_content": "opaque fixture reasoning"}}]}
        result = await adapter.request(request)
        self.assertEqual(result["status"], "completed", result["error_code"])
        response_bytes = await artifacts.read(result["response_ref"])
        context = request["step"]["context"]
        guard = SourceGuard("assembly", sha256(canonical(context)).hexdigest(), sha256(b"[]").hexdigest(), "a" * 64, ())
        basis = DecisionBasis(context["run_id"], context["execution_epoch"], context["based_input_seq"],
                              context["context_revision"], guard, "b" * 64)
        source = DecisionSource(basis, request["step"]["model_step_id"], request["attempt_id"],
                                result["response_ref"]["artifact_id"])
        args = dict(role=role, expected_schema=role_output_schema(role), source=source, current_basis=basis,
                    request=request, response_ref=result["response_ref"], response_bytes=response_bytes,
                    known_evidence_ids=frozenset({"observation-1"}), current_criteria=(self.text_fixture.criterion,),
                    plan_pointer=self.text_fixture.pointer, plan_requirements=self.text_fixture.requirements,
                    question_key="runtime-question")
        await adapter.aclose()
        return args, artifacts, credentials

    def bind(self, prepared, args, **options):
        return bind_generic_role_output(prepared, registered_ref=reference(prepared.content, "registered_candidate"),
                                        source=args["source"], **options)

    async def test_native_calls_retain_original_model_boundary_and_assign_no_internal_ids(self):
        for provider in PROVIDERS:
            args, artifacts, credentials = await self.arguments(provider)
            with patch.object(artifacts, "read", AsyncMock(side_effect=AssertionError("artifact read"))), \
                    patch.object(artifacts, "write", AsyncMock(side_effect=AssertionError("publication"))), \
                    patch.object(credentials, "resolve", AsyncMock(side_effect=AssertionError("credential read"))):
                prepared = prepare_generic_role_output(**args)
                artifacts.read.assert_not_called()
                artifacts.write.assert_not_called()
                credentials.resolve.assert_not_called()
            self.assertEqual(prepared.kind, "tool_calls")
            candidate = decode_tool_candidate(prepared.content)
            self.assertEqual(candidate["model_output"], loads(args["response_bytes"]))
            self.assertEqual(encode_tool_candidate(candidate), prepared.content)
            output = candidate["model_output"]
            self.assertEqual(output["tool_catalog"], args["request"]["step"]["tool_catalog"])
            self.assertEqual(output["tool_exposure_ref"], args["request"]["step"]["tool_exposure_ref"])
            call = output["message"]["message"]["tool_calls"][0]
            self.assertEqual(call["provider_name"], "echo_fixed")
            self.assertNotIn("call_id", call)
            group = ToolGroup("group-runtime", ("call-runtime",))
            self.assertEqual(self.bind(prepared, args, tool_group=group).group_ref, group.group_ref)
            for wrong in (None, ToolGroup("group-runtime", ("call-one", "call-two"))):
                with self.assertRaises(RoleOutputError):
                    self.bind(prepared, args, tool_group=wrong)

    async def test_all_role_text_branches_share_existing_trusted_requirement_rules(self):
        for provider in PROVIDERS:
            for case in self.text_fixture.fixtures:
                with self.subTest(provider=provider, kind=case["payload"]["kind"]):
                    args, _, _ = await self.arguments(provider, case["role"], case["payload"])
                    prepared = prepare_generic_role_output(**args)
                    self.assertEqual(prepared.kind, case["payload"]["kind"])
                    self.assertEqual(self.bind(prepared, args).kind, prepared.kind)
                    self.assertEqual(prepared.response_sha256, sha256(args["response_bytes"]).hexdigest())

    async def test_planner_can_answer_or_request_native_tools_without_a_plan(self):
        for provider in PROVIDERS:
            args, _, _ = await self.arguments(provider, "planner", {
                "kind": "final_report", "report": "Direct answer", "evidence_ids": []})
            prepared = prepare_generic_role_output(**args)
            self.assertEqual(self.bind(prepared, args).kind, "final_report")
            args, _, _ = await self.arguments(provider, "planner")
            prepared = prepare_generic_role_output(**args)
            self.assertEqual(loads(prepared.content)["contract_version"], "agent.v3")
            decision = self.bind(prepared, args, tool_group=ToolGroup("entry_group", ("entry_call",)))
            self.assertEqual(decision.kind, "tool_calls")

    async def test_fixed_role_source_schema_and_adopted_response_are_required(self):
        args, _, _ = await self.arguments("deepseek")
        mutations = (
            {"role": "reporter", "expected_schema": role_output_schema("reporter")},
            {"expected_schema": role_output_schema("planner")},
            {"source": replace(args["source"], attempt_id="other")},
            {"current_basis": replace(args["current_basis"], evidence_digest="c" * 64)},
            {"response_bytes": args["response_bytes"] + b" "},
            {"response_ref": {**args["response_ref"], "artifact_id": "other"}},
        )
        for change in mutations:
            with self.subTest(change=tuple(change)), self.assertRaises(RoleOutputError):
                prepare_generic_role_output(**{**args, **change})
        for field, value in (("tool_exposure_digest", "0" * 64), ("tool_catalog", {"version": 2}),
                             ("role", "reporter")):
            output = loads(args["response_bytes"])
            output[field] = value
            content = canonical(output)
            with self.subTest(field=field), self.assertRaises(RoleOutputError):
                prepare_generic_role_output(**{**args, "response_bytes": content,
                    "response_ref": reference(content, args["source"].response_ref)})

    async def test_both_prepare_and_bind_boundaries_reject_legacy_protocol(self):
        args, _, _ = await self.arguments("openai")
        prepared = prepare_generic_role_output(**args)
        with self.assertRaises(RoleOutputError):
            prepare_role_output(**args)
        with self.assertRaises(RoleOutputError):
            bind_role_output(prepared, registered_ref=reference(prepared.content, "candidate"), source=args["source"])
        old_case = self.text_fixture.fixtures[0]
        old_args = self.text_fixture.arguments(old_case["role"], self.text_fixture.output(old_case["payload"]))
        legacy = prepare_role_output(**old_args)
        with self.assertRaises(RoleOutputError):
            prepare_generic_role_output(**old_args)
        with self.assertRaises(RoleOutputError):
            self.bind(legacy, old_args)
        with self.assertRaises(RoleOutputError):
            decode_tool_candidate(canonical({"schema_version": 1, "kind": "tool_calls", "provider_calls": []}))

    async def test_native_calls_do_not_parse_accompanying_text_as_second_action(self):
        args, _, _ = await self.arguments("openai")
        output = loads(args["response_bytes"])
        output["message"]["message"]["content"] = '{"kind":"final_report","permissions":"all"}'
        content = canonical(output)
        args.update(response_bytes=content, response_ref=reference(content, args["source"].response_ref))
        prepared = prepare_generic_role_output(**args)
        self.assertEqual(prepared.kind, "tool_calls")
        self.assertEqual(decode_tool_candidate(prepared.content)["model_output"], output)

    async def test_text_cannot_introduce_authority_or_unknown_acceptance_evidence(self):
        case = next(case for case in self.text_fixture.fixtures if case["payload"]["kind"] == "accept_step")
        for field, value in (("evidence_ids", ["invented"]), ("criterion_ids", ["invented"]),
                             ("source", {"run_id": "model-owned"}), ("budget", 999)):
            payload = {**case["payload"], field: value}
            args, _, _ = await self.arguments("deepseek", case["role"], payload)
            with self.subTest(field=field), self.assertRaises(RoleOutputError):
                prepare_generic_role_output(**args)

    async def test_candidate_integer_scope_uniqueness_and_byte_bounds(self):
        args, _, _ = await self.arguments("openai")
        original = decode_tool_candidate(prepare_generic_role_output(**args).content)
        for version in (True, 2.0):
            with self.assertRaises(RoleOutputError):
                encode_tool_candidate({**original, "schema_version": version})
        duplicate = deepcopy(original)
        calls = duplicate["model_output"]["message"]["message"]["tool_calls"]
        calls.append(deepcopy(calls[0]))
        with self.assertRaises(RoleOutputError):
            encode_tool_candidate(duplicate)
        for content in (b"", b" " * 1_048_577, b'{"kind":"x","kind":"x"}', b'{"x":NaN}', b"null"):
            with self.assertRaises(RoleOutputError):
                decode_tool_candidate(content)

    def test_published_model_fixture_round_trips_as_complete_tool_candidate(self):
        fixtures = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"
        fixture = read_json(fixtures / "model-v2" / "valid.json")
        document = {"contract_version": "agent.v2", "schema_version": 2, "kind": "tool_calls",
                    "model_output": fixture["ModelOutput"]}
        self.assertEqual(read_json(fixtures / "agent-v2" / "valid.json"), document)
        self.assertEqual(decode_tool_candidate(encode_tool_candidate(document)), document)
        for case in read_json(fixtures / "agent-v2" / "invalid.json"):
            changed = deepcopy(document)
            target = changed
            for field in case["path"][:-1]:
                target = target[field]
            target[case["path"][-1]] = case["value"]
            with self.subTest(case=case["name"]), self.assertRaises(RoleOutputError):
                decode_tool_candidate(canonical(changed))


if __name__ == "__main__":
    unittest.main()
