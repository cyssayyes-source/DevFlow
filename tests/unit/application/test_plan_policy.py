import json
import unittest
from dataclasses import replace

from devflow.agent.decisions import AcceptanceCriterion, PlanPointer, PlanStep
from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.plans import require_next_plan, semantic_evidence


class PlanPolicyTests(unittest.TestCase):
    step = PlanStep(
        "inspect",
        1,
        "Inspect",
        ("goal",),
        ("read",),
        True,
        (AcceptanceCriterion("correct", "semantic", "goal"),),
        frozenset(),
        frozenset(),
    )

    def test_only_contiguous_versions_of_same_plan_are_accepted(self):
        first = PlanPointer("plan", 1)
        require_next_plan(first, None)
        require_next_plan(PlanPointer("plan", 2), first)
        for pointer, previous in (
            (PlanPointer("plan", 2), None),
            (first, first),
            (PlanPointer("plan", 3), first),
            (PlanPointer("foreign", 2), first),
        ):
            with self.subTest(pointer=pointer), self.assertRaisesRegex(AdmissionDenied, "AGENT_PLAN_VERSION_CONFLICT"):
                require_next_plan(pointer, previous)

    def test_dependencies_and_exact_criteria_are_required(self):
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_DEPENDENCY_NOT_ACCEPTED"):
            semantic_evidence(self.step, frozenset(), '{"criterion_ids":["correct"]}', "proof")
        for ids in ([], ["correct", "extra"]):
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_ACCEPTANCE_CRITERIA_MISMATCH"):
                semantic_evidence(self.step, frozenset({"read"}), json.dumps({"criterion_ids": ids}), "proof")
        (proof,) = semantic_evidence(self.step, frozenset({"read"}), '{"criterion_ids":["correct"]}', "proof")
        self.assertEqual((proof.criterion_id, proof.evidence_ref, proof.current), ("correct", "proof", True))

    def test_semantic_proof_cannot_replace_machine_or_human_evidence(self):
        for kind in ("machine", "human"):
            step = replace(self.step, acceptance=(AcceptanceCriterion("correct", kind, "goal"),))
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_AUTHORITATIVE_EVIDENCE_UNAVAILABLE"):
                semantic_evidence(step, frozenset({"read"}), '{"criterion_ids":["correct"]}', "proof")
