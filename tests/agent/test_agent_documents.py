from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from contracts.validation import ContractError, SCHEMA_ROOT, read_json, validate
from devflow.agent import decisions
from devflow.agent import agent_documents
from devflow.agent.agent_documents import (
    AGENT_DOCUMENT_SCHEMA, AGENT_SCHEMA_URI, MAX_DOCUMENT_BYTES,
    AgentDocumentError, decode_agent_document, encode_agent_document,
    verify_loop_update,
)
from devflow.runtime.ports import agent as ports


FIXTURES = Path(__file__).with_name("fixtures") / "agent-v1"


def content(document):
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


class AgentDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = read_json(FIXTURES / "documents.json")
        cls.documents = {document["type"]: document for document in cls.fixtures}

    def value(self, name):
        return decode_agent_document(content(self.documents[name]))

    def test_single_authoritative_schema_and_every_typed_fixture_round_trip(self):
        schema = read_json(SCHEMA_ROOT / "agent-v1" / "agent.schema.json")
        self.assertEqual(AGENT_DOCUMENT_SCHEMA, schema)
        self.assertEqual(schema["$id"], AGENT_SCHEMA_URI)
        self.assertEqual(
            {branch["properties"]["type"]["const"] for branch in schema["oneOf"]},
            set(self.documents),
        )
        for document in self.fixtures:
            with self.subTest(kind=document["type"]):
                validate(AGENT_SCHEMA_URI, document)
                value = decode_agent_document(content(document))
                self.assertEqual(type(value).__name__, document["type"])
                encoded = encode_agent_document(value, role=document.get("role"))
                validate(AGENT_SCHEMA_URI, json.loads(encoded))
                self.assertEqual(decode_agent_document(encoded, expected_type=type(value)), value)
                self.assertEqual(encode_agent_document(decode_agent_document(encoded), role=document.get("role")), encoded)

    def test_schema_and_semantic_rejection_fixtures(self):
        for case in read_json(FIXTURES / "rejections.json"):
            with self.subTest(case=case["name"]):
                if case["schema_accepts"]:
                    validate(AGENT_SCHEMA_URI, case["document"])
                else:
                    with self.assertRaises(ContractError):
                        validate(AGENT_SCHEMA_URI, case["document"])
                with self.assertRaises(AgentDocumentError):
                    decode_agent_document(content(case["document"]))

    def test_exact_integer_checks_include_envelope_and_external_domain(self):
        cases = []
        for name, path in (
            ("PlanPointer", ("value", "version")),
            ("WaitRequest", ("value", "based_input_seq")),
            ("WaitEntry", ("value", "binding", "revision")),
            ("PlanSnapshot", ("value", "plan", "steps", 0, "ordinal")),
            ("DecisionBasis", ("value", "execution_epoch")),
            ("DecisionBasis", ("schema_version",)),
        ):
            document = deepcopy(self.documents[name])
            parent = document
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = float(parent[path[-1]])
            cases.append(document)
        for document in cases:
            with self.subTest(document=document["type"]):
                validate(AGENT_SCHEMA_URI, document)
                with self.assertRaises(AgentDocumentError):
                    decode_agent_document(content(document))

    def test_decision_roles_are_explicit_and_cannot_be_rebound(self):
        source = self.value("DecisionSource")
        variants = {
            "planner": decisions.PlanProposal(source, "proposal"),
            "actor": decisions.ToolDecision(source, "group"),
            "evaluator": decisions.AcceptStep(source, "acceptance"),
            "reporter": decisions.FinalReport(source, "report"),
            "compactor": decisions.SummaryCandidate(source, "compaction", "summary", "coverage"),
        }
        for role, value in variants.items():
            with self.subTest(role=role):
                encoded = encode_agent_document(value, role=role)
                self.assertEqual(decode_agent_document(encoded, expected_role=role), value)
                with self.assertRaises(AgentDocumentError):
                    encode_agent_document(value)
                for wrong_role in set(variants) - {role}:
                    if wrong_role == "planner" and isinstance(value, (decisions.ToolDecision, decisions.FinalReport)):
                        # Entry planner may route a tool request or direct answer.
                        continue
                    with self.assertRaises(AgentDocumentError):
                        decode_agent_document(encoded, expected_role=wrong_role)
                    with self.assertRaises(AgentDocumentError):
                        encode_agent_document(value, role=wrong_role)
        question = decisions.QuestionProposal(source, "question", "proposal")
        for role in ("planner", "actor", "evaluator"):
            self.assertEqual(decode_agent_document(encode_agent_document(question, role=role)), question)
        with self.assertRaises(AgentDocumentError):
            encode_agent_document(self.value("ToolGroup"), role="actor")
        with self.assertRaises(AgentDocumentError):
            decode_agent_document(content(self.documents["ToolGroup"]), expected_role="actor")

    def test_current_basis_includes_source_validity_without_revision_change(self):
        basis = self.value("DecisionBasis")
        encoded = content(self.documents["ToolDecision"])
        self.assertEqual(decode_agent_document(encoded, expected_basis=basis), self.value("ToolDecision"))
        for current in (
            replace(basis, execution_epoch=2),
            replace(basis, applied_input_seq=1),
            replace(basis, sources=replace(basis.sources, manifest_sha256="b" * 64)),
            replace(basis, evidence_digest="b" * 64),
        ):
            self.assertEqual(current.context_revision, basis.context_revision)
            with self.assertRaises(AgentDocumentError):
                decode_agent_document(encoded, expected_basis=current)
        with self.assertRaises(AgentDocumentError):
            decode_agent_document(content(self.documents["ToolGroup"]), expected_basis=basis)

    def test_repeated_bytes_reuse_structure_but_keep_expectations_and_copies_independent(self):
        agent_documents._decoded_structure.cache_clear()
        raw = content(self.documents["ToolDecision"])
        with patch.object(agent_documents, "validate", wraps=agent_documents.validate) as validation:
            first = decode_agent_document(raw)
            second = decode_agent_document(raw, expected_basis=first.source.basis, expected_role="actor")
            self.assertEqual(validation.call_count, 1)
            self.assertEqual(first, second)
            self.assertIsNot(first, second)
            self.assertIsNot(first.source.basis, second.source.basis)
            with self.assertRaises(AgentDocumentError):
                decode_agent_document(raw, expected_role="reporter")
            with self.assertRaises(AgentDocumentError):
                decode_agent_document(raw, expected_basis=replace(first.source.basis, context_revision=99))
            object.__setattr__(first.source.basis, "context_revision", 99)
            self.assertEqual(decode_agent_document(raw), second)

    def test_large_and_invalid_documents_are_not_retained(self):
        agent_documents._decoded_structure.cache_clear()
        raw = content(self.documents["PlanPointer"])
        large = b" " * 65_536 + raw
        self.assertEqual(decode_agent_document(large), decode_agent_document(raw))
        self.assertEqual(agent_documents._decoded_structure.cache_info().currsize, 1)
        for _ in range(2):
            with self.assertRaises(AgentDocumentError):
                decode_agent_document(b'{"type":"PlanPointer"}')
        self.assertEqual(agent_documents._decoded_structure.cache_info().currsize, 1)

    def test_structural_cache_evicts_old_documents_at_its_bound(self):
        agent_documents._decoded_structure.cache_clear()
        for number in range(129):
            document = deepcopy(self.documents["PlanPointer"])
            document["value"]["plan_id"] = f"plan-{number}"
            decode_agent_document(content(document))
        self.assertEqual(agent_documents._decoded_structure.cache_info().currsize, 128)

    def test_plan_requirements_are_checked_against_original_requirements(self):
        requirements = self.value("PlanRequirements")
        plan = self.value("PlanDocument")
        encoded = encode_agent_document(plan)
        self.assertEqual(decode_agent_document(encoded, expected_basis=plan.basis, plan_requirements=requirements), plan)
        for original in (
            replace(requirements, goal_ids=frozenset({"other-goal"})),
            replace(requirements, available_capabilities=frozenset({"read"})),
            replace(requirements, constraints=frozenset({"keep-original-api"})),
            replace(requirements, acceptance=(replace(requirements.acceptance[0], requirement_ref="original"),)),
        ):
            with self.assertRaises(AgentDocumentError):
                decode_agent_document(encoded, plan_requirements=original)

    def test_plan_snapshot_rejects_accepted_dependency_gaps_and_stale_basis(self):
        snapshot = self.value("PlanSnapshot")
        first = replace(snapshot.plan.steps[0], step_id="inspect", ordinal=0)
        final = replace(snapshot.plan.steps[0], depends_on=("inspect",))
        invalid = replace(snapshot, plan=replace(snapshot.plan, steps=(first, final)))
        with self.assertRaises(AgentDocumentError):
            encode_agent_document(invalid)
        valid = replace(invalid, accepted_step_ids=frozenset({"inspect", "fix"}))
        self.assertEqual(decode_agent_document(encode_agent_document(valid)), valid)
        with self.assertRaises(AgentDocumentError):
            encode_agent_document(replace(snapshot, current_basis=replace(snapshot.current_basis, applied_input_seq=1)))
        with self.assertRaises(AgentDocumentError):
            encode_agent_document(replace(snapshot, plan=None))

    def test_loop_transition_replay_preserves_counts_and_detects_conflicts(self):
        policy = self.value("LoopPolicy")
        event = self.value("LoopEvent")
        previous = replace(self.value("LoopState"), events=())
        update = decisions.record_loop_event(previous, event, policy)
        verify_loop_update(update, previous=previous, event=event, policy=policy)
        replay = decisions.record_loop_event(update.state, event, policy)
        self.assertEqual(replay.state, update.state)
        verify_loop_update(replay, previous=update.state, event=event, policy=policy)
        for invalid in (replace(update, replayed=True), replace(update, limits_reached=frozenset({"events"}))):
            with self.assertRaises(AgentDocumentError):
                verify_loop_update(invalid, previous=previous, event=event, policy=policy)
        with self.assertRaises(AgentDocumentError):
            verify_loop_update(replay, previous=update.state, event=replace(event, evidence_digest="b" * 64), policy=policy)

    def test_known_and_unknown_outcomes_remain_distinct(self):
        for kind in ("known", "stale", "unknown"):
            observation = ports.ToolObservation("call", kind, "evidence")
            self.assertEqual(decode_agent_document(encode_agent_document(observation)), observation)
        outcome = ports.ModelOutcome("model-step", "retry_wait", "attempt", retry_ref="retry", error_code="RATE_LIMITED")
        self.assertEqual(decode_agent_document(encode_agent_document(outcome)), outcome)
        for kind in ("stale", "unavailable", "fault"):
            failed = ports.ModelOutcome("model-step", kind, error_code="UNAVAILABLE")
            self.assertEqual(decode_agent_document(encode_agent_document(failed)), failed)

    def test_strict_json_limits_and_error_redaction(self):
        rejected = (
            b'{"schema_version":1,"schema_version":1}',
            b'{"schema_version":NaN}', b'{"schema_version":Infinity}',
            b'"\\ud800"', b'\xff', b'[]', b'',
            b'[' * 70 + b'0' + b']' * 70,
            b' ' * (MAX_DOCUMENT_BYTES + 1),
        )
        for raw in rejected:
            with self.subTest(size=len(raw)):
                with self.assertRaises(AgentDocumentError) as raised:
                    decode_agent_document(raw)
                self.assertEqual(str(raised.exception), "Agent document rejected")
        invalid = deepcopy(self.documents["WaitRequest"])
        invalid["value"]["credential"] = "secret-value-must-not-appear"
        with self.assertRaises(AgentDocumentError) as raised:
            decode_agent_document(content(invalid))
        self.assertNotIn("secret-value", str(raised.exception))
        with self.assertRaises(AgentDocumentError):
            decode_agent_document(content(self.documents["WaitRequest"]), expected_type=ports.ToolGroup)


if __name__ == "__main__":
    unittest.main()
