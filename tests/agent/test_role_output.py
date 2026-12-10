from __future__ import annotations

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
import hashlib
import json
from pathlib import Path
import unittest

from contracts.modules import validate_module_request
from contracts.validation import read_json, validate
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import (
    AcceptanceCriterion, DecisionBasis, DecisionSource, PlanDocument,
    PlanPointer, PlanRequirements,
)
from devflow.agent.role_output import (
    MAX_TEXT_BYTES, ROLE_OUTPUT_SCHEMA_URI, RoleOutputError,
    bind_role_output, prepare_role_output, role_output_schema,
)
from devflow.runtime.ports.agent import ToolGroup
from devflow.runtime.ports.context import SourceGuard
from tests.models.provider_fixtures import PROVIDERS, make_provider


FIXTURES = Path(__file__).with_name("fixtures") / "role-output-v1"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def reference(content, identifier):
    return {"artifact_id": identifier, "sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content), "classification": "restricted_raw"}


class RoleOutputTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = read_json(FIXTURES / "outputs.json")
        self.context = {"run_id": "run-1", "workspace_id": "workspace-1", "execution_epoch": 1, "based_input_seq": 0, "context_revision": 0}
        self.profile = {"provider_id": "deepseek", "model_id": "configured-model", "api_profile": "deepseek.chat-completions.v1", "config_version": 1, "adapter_version": "adapter-1", "capability_version": "capability-1"}
        self.basis = DecisionBasis("run-1", 1, 0, 0, SourceGuard("assembly-1", hashlib.sha256(canonical(self.context)).hexdigest(), hashlib.sha256(b"[]").hexdigest(), "a" * 64, ()), "b" * 64)
        self.source = DecisionSource(self.basis, "step-1", "attempt-1", "response-1")
        input_ref = reference(b"original-model-input", "input-1")
        self.request = {
            "step": {"context": self.context, "model_step_id": "step-1", "expected_step_version": 1,
                     "input_ref": input_ref, "input_hash": input_ref["sha256"], "model_profile": self.profile,
                     "max_output_tokens": 4096, "timeout_seconds": 60, "tools": [{"name": "read_file", "version": 1}]},
            "attempt_id": "attempt-1", "attempt_no": 1, "execution_epoch": 1, "request_id": "request-1",
            "budget_reservation_id": "budget-1", "credential_ref": "credential-1",
        }
        self.criterion = AcceptanceCriterion("regression", "machine", "requirement-regression")
        self.requirements = PlanRequirements(frozenset({"goal-fix"}), (self.criterion,), frozenset({"preserve-user-files"}), frozenset({"read", "test"}), 8)
        self.pointer = PlanPointer("plan-1", 1)

    def output(self, payload=None, *, text=None, calls=None):
        message = {
            "message": {"role": "assistant", "content": text if text is not None else canonical(payload).decode(),
                        "tool_calls": calls or [], "tool_call_id": None, "tool_outcome": None},
            "provenance": {"source_model_step_id": "step-1", "source_attempt_id": "attempt-1", "source_input_entry_id": None,
                           "based_input_seq": 0, "context_revision": 0, "usage_class": "process", "superseded_reason": None},
            "continuation_ref": None,
        }
        return {"schema_version": 2, "context": self.context, "model_profile": self.profile,
                "model_step_id": "step-1", "attempt_id": "attempt-1", "message": message,
                "finish_reason": "tool_calls" if calls else "stop"}

    def arguments(self, role, output):
        content = canonical(output)
        request = deepcopy(self.request)
        if role != "actor":
            request["step"]["tools"] = []
        return dict(role=role, expected_schema=role_output_schema(role), source=self.source, current_basis=self.basis,
                    request=request, response_ref=reference(content, "response-1"), response_bytes=content,
                    known_evidence_ids=frozenset({"observation-1"}), current_criteria=(self.criterion,),
                    plan_pointer=self.pointer, plan_requirements=self.requirements, question_key="question-runtime-1")

    def prepare(self, role, payload):
        return prepare_role_output(**self.arguments(role, self.output(payload)))

    def bind(self, prepared, **options):
        return bind_role_output(prepared, registered_ref=reference(prepared.content, "candidate-1"), source=self.source, **options)

    def test_all_role_branches_prepare_and_bind_deterministically(self):
        for case in self.fixtures:
            with self.subTest(role=case["role"], kind=case["payload"]["kind"]):
                validate(role_output_schema(case["role"]), case["payload"])
                prepared = self.prepare(case["role"], case["payload"])
                self.assertEqual(prepared, self.prepare(case["role"], deepcopy(case["payload"])))
                self.assertEqual(prepared.sha256, hashlib.sha256(prepared.content).hexdigest())
                decision = self.bind(prepared)
                self.assertEqual(decision.kind, case["payload"]["kind"])
                self.assertEqual(decision.source, self.source)
                if decision.kind == "plan_proposal":
                    plan = decode_agent_document(prepared.content, expected_type=PlanDocument, plan_requirements=self.requirements, expected_basis=self.basis)
                    self.assertEqual(plan.pointer, self.pointer)
                elif decision.kind == "ask_question":
                    proposal = json.loads(prepared.content)
                    validate_module_request("interaction.propose_question", proposal)
                    self.assertEqual(proposal["question_key"], "question-runtime-1")
                    self.assertEqual(proposal["context"], self.context)
                else:
                    self.assertEqual(json.loads(prepared.content), case["payload"])
                with self.assertRaises(FrozenInstanceError):
                    prepared.kind = "final_report"

    def test_each_role_rejects_other_role_and_model_owned_authority_fields(self):
        for case in self.fixtures:
            prepared = self.prepare(case["role"], case["payload"])
            for role in ("planner", "actor", "evaluator", "reporter"):
                if (role == case["role"] or
                        (case["payload"]["kind"] == "ask_question" and role != "reporter") or
                        (case["payload"]["kind"] == "final_report" and role == "planner")):
                    continue
                with self.subTest(role=role, kind=case["payload"]["kind"]), self.assertRaises(RoleOutputError):
                    self.prepare(role, case["payload"])
                with self.assertRaises(RoleOutputError):
                    self.bind(replace(prepared, role=role))
            for field in ("source", "basis", "budget", "permission", "proposal_ref", "group_ref", "role", "question_key"):
                payload = {**case["payload"], field: "model-controlled"}
                with self.subTest(field=field), self.assertRaises(RoleOutputError):
                    self.prepare(case["role"], payload)

    def test_original_attempt_artifact_profile_and_current_basis_are_required(self):
        case = self.fixtures[2]
        base = self.arguments(case["role"], self.output(case["payload"]))
        variants = []
        for key, value in (("artifact_id", "other-response"), ("sha256", "f" * 64), ("size_bytes", 1), ("classification", "redacted_projection")):
            arguments = deepcopy(base)
            arguments["response_ref"][key] = value
            variants.append(arguments)
        for source in (
            replace(self.source, attempt_id="other-attempt"), replace(self.source, model_step_id="other-step"),
            replace(self.source, response_ref="other-response"),
            replace(self.source, basis=replace(self.basis, execution_epoch=2)),
        ):
            variants.append({**base, "source": source})
        for current in (replace(self.basis, applied_input_seq=1), replace(self.basis, sources=replace(self.basis.sources, manifest_sha256="c" * 64))):
            variants.append({**base, "current_basis": current})
        for key, value in (("attempt_id", "other-attempt"), ("execution_epoch", 2), ("attempt_no", 1.0)):
            arguments = deepcopy(base)
            arguments["request"][key] = value
            variants.append(arguments)
        wrong_profile = deepcopy(base)
        wrong_profile["request"]["step"]["model_profile"]["model_id"] = "other-model"
        variants.append(wrong_profile)
        wrong_input = deepcopy(base)
        wrong_input["request"]["step"]["input_hash"] = "f" * 64
        variants.append(wrong_input)
        variants.append({**base, "expected_schema": role_output_schema("reporter")})
        wrong_guard = replace(self.basis, sources=replace(self.basis.sources, context_sha256="f" * 64))
        variants.append({**base, "source": replace(self.source, basis=wrong_guard), "current_basis": wrong_guard})
        for arguments in variants:
            with self.assertRaises(RoleOutputError):
                prepare_role_output(**arguments)

    def test_changed_output_is_rejected_even_when_new_artifact_hash_is_valid(self):
        payload = self.fixtures[2]["payload"]
        for field, value in (("attempt_id", "other"), ("model_step_id", "other"), ("schema_version", 2.0)):
            output = self.output(payload)
            output[field] = value
            with self.subTest(field=field), self.assertRaises(RoleOutputError):
                prepare_role_output(**self.arguments("actor", output))
        output = self.output(payload)
        output["context"] = {**self.context, "workspace_id": "other-workspace"}
        with self.assertRaises(RoleOutputError):
            prepare_role_output(**self.arguments("actor", output))

    def test_plans_preserve_trusted_identity_and_original_requirements(self):
        plan = self.fixtures[0]["payload"]
        variants = []
        for field, value in (("capabilities", ["shell"]), ("constraints", []), ("goal_ids", ["other-goal"]), ("depends_on", ["missing"]), ("ordinal", 0.0)):
            payload = deepcopy(plan)
            payload["steps"][0][field] = value
            variants.append(payload)
        for field, value in (("kind", "semantic"), ("requirement_ref", "weaker-reference"), ("criterion_id", "invented-criterion")):
            payload = deepcopy(plan)
            payload["steps"][0]["acceptance"][0][field] = value
            variants.append(payload)
        cycle = deepcopy(plan)
        second = deepcopy(cycle["steps"][0])
        second.update(step_id="other", ordinal=1, depends_on=["fix"])
        cycle["steps"][0]["depends_on"] = ["other"]
        cycle["steps"].append(second)
        variants.append(cycle)
        for payload in variants:
            with self.assertRaises(RoleOutputError):
                self.prepare("planner", payload)
        for key in ("plan_pointer", "plan_requirements"):
            arguments = self.arguments("planner", self.output(plan))
            arguments[key] = None
            with self.assertRaises(RoleOutputError):
                prepare_role_output(**arguments)

    def test_questions_reject_unknown_schema_dialect_and_unanswerable_bounds(self):
        question = self.fixtures[1]["payload"]
        schemas = (
            {"type": "object", "$ref": "https://attacker.invalid/schema"},
            {"type": "object", "properties": {"number": {"type": "integer", "title": "Value", "minimum": 0.2, "maximum": 0.8}}, "required": ["number"], "additionalProperties": False},
            {"type": "object", "properties": {"text": {"type": "string", "title": "Value", "minLength": 6, "maxLength": 5}}, "required": ["text"], "additionalProperties": False},
            {"type": "object", "properties": {"text": {"type": "string", "title": "Value", "maxLength": 5.0}}, "required": ["text"], "additionalProperties": False},
        )
        for schema in schemas:
            with self.assertRaises(RoleOutputError):
                self.prepare("planner", {**question, "response_schema": schema})
        oversized_answer = {"type": "object", "properties": {f"text{i}": {"type": "string", "title": "Value", "minLength": 8192, "maxLength": 8192} for i in range(9)}, "required": [f"text{i}" for i in range(9)], "additionalProperties": False}
        with self.assertRaises(RoleOutputError):
            self.prepare("actor", {**question, "response_schema": oversized_answer, "allow_skip": True})
        arguments = self.arguments("planner", self.output(question))
        arguments["question_key"] = None
        with self.assertRaises(RoleOutputError):
            prepare_role_output(**arguments)

    def test_evidence_and_acceptance_claims_must_use_current_caller_ids(self):
        for case in self.fixtures[2:]:
            payload = {**case["payload"], "evidence_ids": ["invented-evidence"]}
            with self.assertRaises(RoleOutputError):
                self.prepare(case["role"], payload)
        acceptance = deepcopy(self.fixtures[4]["payload"])
        acceptance["criterion_ids"] = ["invented-criterion"]
        with self.assertRaises(RoleOutputError):
            self.prepare("evaluator", acceptance)
        arguments = self.arguments("evaluator", self.output(self.fixtures[4]["payload"]))
        arguments["current_criteria"] = (self.criterion, AcceptanceCriterion("other", "human", "other-requirement"))
        with self.assertRaises(RoleOutputError):
            prepare_role_output(**arguments)
        arguments["current_criteria"] = ()
        with self.assertRaises(RoleOutputError):
            prepare_role_output(**arguments)

    def test_tool_calls_only_use_validated_provider_output_and_runtime_group(self):
        calls = [{"provider_call_id": "provider-call-1", "invocation": {"name": "read_file", "version": 1, "arguments": {"path": "README.md", "start_line": 1, "max_lines": 20}}}]
        arguments = self.arguments("actor", self.output(text="", calls=calls))
        prepared = prepare_role_output(**arguments)
        validate(ROLE_OUTPUT_SCHEMA_URI, json.loads(prepared.content), "ToolCallsCandidate")
        self.assertEqual(json.loads(prepared.content)["provider_calls"], calls)
        with self.assertRaises(RoleOutputError):
            self.bind(prepared)
        group = ToolGroup("runtime-group-1", ("runtime-call-1",))
        self.assertEqual(self.bind(prepared, tool_group=group).group_ref, group.group_ref)
        with self.assertRaises(RoleOutputError):
            self.bind(prepared, tool_group=ToolGroup("runtime-group-1", ("a", "b")))
        for role in ("planner", "evaluator", "reporter"):
            with self.assertRaises(RoleOutputError):
                prepare_role_output(**{**arguments, "role": role, "expected_schema": role_output_schema(role)})
        for text in ('{"kind":"step_candidate","rationale":"done","evidence_ids":[]}', "tool commentary"):
            with self.subTest(text=text):
                accompanied = prepare_role_output(**self.arguments("actor", self.output(text=text, calls=calls)))
                self.assertEqual(accompanied.kind, "tool_calls")
                self.assertEqual(accompanied.content, prepared.content)
                self.assertNotEqual(accompanied.response_sha256, prepared.response_sha256)
        for text in ('{"kind":"tool_calls","provider_calls":[]}', '{"kind":"tool_calls","group_ref":"invented"}'):
            with self.assertRaises(RoleOutputError):
                prepare_role_output(**self.arguments("actor", self.output(text=text)))
        invalid_calls = deepcopy(calls)
        invalid_calls[0]["invocation"]["name"] = "execute_process"
        with self.assertRaises(RoleOutputError):
            prepare_role_output(**self.arguments("actor", self.output(text="", calls=invalid_calls)))

    def test_non_actor_request_cannot_expose_execution_tools(self):
        for case in self.fixtures:
            if case["role"] == "actor":
                continue
            arguments = self.arguments(case["role"], self.output(case["payload"]))
            arguments["request"]["step"]["tools"] = deepcopy(self.request["step"]["tools"])
            with self.subTest(role=case["role"]), self.assertRaises(RoleOutputError):
                prepare_role_output(**arguments)

    def test_parser_rejects_fences_duplicate_fields_oversize_and_disabled_role(self):
        payload = canonical(self.fixtures[2]["payload"]).decode()
        for text in (f"```json\n{payload}\n```", '{"kind":"step_candidate","kind":"step_candidate","rationale":"done","evidence_ids":[]}', " " * (MAX_TEXT_BYTES + 1), '{"kind":"step_candidate","rationale":"x","evidence_ids":[],"budget":NaN}'):
            with self.assertRaises(RoleOutputError) as raised:
                prepare_role_output(**self.arguments("actor", self.output(text=text)))
            self.assertEqual(str(raised.exception), "Adopted role output rejected")
        with self.assertRaises(RoleOutputError):
            role_output_schema("compactor")
        arguments = self.arguments("actor", self.output(self.fixtures[2]["payload"]))
        arguments["role"] = "compactor"
        with self.assertRaises(RoleOutputError):
            prepare_role_output(**arguments)

    def test_binding_requires_same_source_and_registered_exact_bytes(self):
        prepared = self.prepare("actor", self.fixtures[2]["payload"])
        original = reference(prepared.content, "candidate-1")
        for field, value in (("sha256", "f" * 64), ("size_bytes", len(prepared.content) - 1), ("classification", "redacted_projection")):
            with self.assertRaises(RoleOutputError):
                bind_role_output(prepared, registered_ref={**original, field: value}, source=self.source)
        with self.assertRaises(RoleOutputError):
            bind_role_output(prepared, registered_ref=original, source=replace(self.source, response_ref="different-response"))
        with self.assertRaises(RoleOutputError):
            bind_role_output(replace(prepared, content=prepared.content + b" "), registered_ref=original, source=self.source)
        with self.assertRaises(RoleOutputError):
            self.bind(prepared, tool_group=ToolGroup("group", ("call",)))


class ProviderRoleOutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_adapters_feed_text_and_native_calls_into_role_preparation(self):
        for provider in PROVIDERS:
            for native_calls in (False, True):
                with self.subTest(provider=provider, native_calls=native_calls):
                    adapter, request, artifacts, _, transport = await make_provider(provider)
                    role = "actor" if native_calls else "reporter"
                    text = "Reading the requested file." if native_calls else json.dumps({
                        "kind": "final_report", "report": "The available verification evidence is recorded.",
                        "evidence_ids": [],
                    })
                    if not native_calls:
                        request["step"]["tools"] = []
                    if provider == "openai":
                        message = {"type": "message", "role": "assistant", "status": "completed",
                                   "content": [{"type": "output_text", "text": text}]}
                        output = transport.response["output"]
                        transport.response["output"] = ([output[0], message, output[1]] if native_calls
                                                        else [output[0], message])
                    else:
                        choice = transport.response["choices"][0]
                        choice["message"]["content"] = text
                        if not native_calls:
                            choice["finish_reason"] = "stop"
                            choice["message"]["tool_calls"] = []
                    result = await adapter.request(request)
                    self.assertEqual(result["status"], "completed")
                    context = request["step"]["context"]
                    basis = DecisionBasis(context["run_id"], context["execution_epoch"],
                        context["based_input_seq"], context["context_revision"],
                        SourceGuard("assembly", hashlib.sha256(canonical(context)).hexdigest(),
                                    hashlib.sha256(b"[]").hexdigest(), "a" * 64, ()), "b" * 64)
                    source = DecisionSource(basis, result["model_step_id"], result["attempt_id"],
                                            result["response_ref"]["artifact_id"])
                    prepared = prepare_role_output(
                        role=role, expected_schema=role_output_schema(role), source=source,
                        current_basis=basis, request=request, response_ref=result["response_ref"],
                        response_bytes=await artifacts.read(result["response_ref"]), known_evidence_ids=frozenset(),
                    )
                    published = await artifacts.write(prepared.content, classification="restricted_raw")
                    group = ToolGroup("registered-group", ("internal-call",)) if native_calls else None
                    decision = bind_role_output(prepared, registered_ref=published, source=source, tool_group=group)
                    self.assertEqual(decision.kind, "tool_calls" if native_calls else "final_report")
                    self.assertEqual(len(transport.calls), 1)
                    await adapter.aclose()


if __name__ == "__main__":
    unittest.main()
