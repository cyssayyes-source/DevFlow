from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError, replace

from devflow.agent.decisions import (
    AcceptanceCriterion, AcceptStep, ContinueStep, DecisionBasis,
    DecisionError, DecisionSource, FinalReport, LoopEvent, LoopPolicy, LoopState,
    PlanDocument, PlanPointer, PlanProposal, PlanRequirements, PlanStep,
    QuestionProposal, ReplanDecision, ReplanRequest, StepCandidate,
    SummaryCandidate, ToolDecision, loop_limits_reached, record_loop_event, require_current_basis,
    validate_plan, validate_role_decision,
)
from devflow.runtime.ports.context import SourceGuard, SourceVersion


def basis() -> DecisionBasis:
    source = SourceVersion("source-1", "workspace-1", 1, 1, "a" * 64)
    guard = SourceGuard("assembly-1", "b" * 64, "c" * 64, "d" * 64, (source,))
    return DecisionBasis("run-1", 1, 0, 0, guard, "e" * 64)


class RoleDecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.current = basis()
        self.source = DecisionSource(self.current, "step-1", "attempt-1", "response-1")

    def test_every_role_has_its_own_mutually_exclusive_union(self) -> None:
        values = {
            "planner": (PlanProposal(self.source, "proposal-1"), QuestionProposal(self.source, "q1", "proposal-1"),
                        ToolDecision(self.source, "group-1"), FinalReport(self.source, "report-1")),
            "actor": (ToolDecision(self.source, "group-1"), StepCandidate(self.source, "candidate-1"), ReplanRequest(self.source, "reason-1")),
            "evaluator": (AcceptStep(self.source, "acceptance-1"), ContinueStep(self.source, "gaps-1"), ReplanDecision(self.source, "reason-1")),
            "reporter": (FinalReport(self.source, "report-1"),),
            "compactor": (SummaryCandidate(self.source, "compaction-1", "summary-1", "coverage-1"),),
        }
        for role, decisions in values.items():
            for decision in decisions:
                with self.subTest(role=role, kind=decision.kind):
                    validate_role_decision(role, decision, self.current)
        for role in ("evaluator", "reporter", "compactor"):
            with self.subTest(role=role), self.assertRaisesRegex(DecisionError, "INVALID_ROLE_DECISION"):
                validate_role_decision(role, ToolDecision(self.source, "group-1"), self.current)

    def test_payloads_are_immutable_and_cannot_change_branch(self) -> None:
        candidate = StepCandidate(self.source, "candidate-1")
        with self.assertRaises(FrozenInstanceError):
            candidate.kind = "tool_calls"
        with self.assertRaises(TypeError):
            StepCandidate(self.source, "candidate-1", group_ref="group-1")
        with self.assertRaisesRegex(DecisionError, "INVALID_DECISION_PAYLOAD"):
            validate_role_decision("actor", StepCandidate(self.source, ""), self.current)

    def test_basis_rejects_old_epoch_input_plan_step_and_evidence(self) -> None:
        variants = (
            replace(self.current, run_id="run-2"),
            replace(self.current, execution_epoch=2),
            replace(self.current, applied_input_seq=1),
            replace(self.current, context_revision=1),
            replace(self.current, evidence_digest="f" * 64),
            replace(self.current, plan=PlanPointer("plan-1", 1), step_id="step-1"),
        )
        for current in variants:
            with self.subTest(current=current), self.assertRaisesRegex(DecisionError, "STALE_DECISION_BASIS"):
                require_current_basis(self.current, current)

    def test_source_change_blocks_when_context_revision_is_unchanged(self) -> None:
        current = replace(self.current, sources=replace(self.current.sources, source_validity_digest="f" * 64))
        self.assertEqual(current.context_revision, self.current.context_revision)
        with self.assertRaisesRegex(DecisionError, "STALE_DECISION_BASIS"):
            validate_role_decision("reporter", FinalReport(self.source, "report-1"), current)

    def test_boolean_is_not_a_numeric_epoch(self) -> None:
        with self.assertRaisesRegex(DecisionError, "INVALID_DECISION_BASIS"):
            replace(self.current, execution_epoch=True)


class PlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.basis = basis()
        self.criterion = AcceptanceCriterion("regression", "machine", "requirement-regression-1")
        self.requirements = PlanRequirements(
            frozenset({"goal-fix"}), (self.criterion,), frozenset({"preserve-user-files"}),
            frozenset({"read", "write", "test"}), 8,
        )
        self.investigate = PlanStep(
            "investigate", 10, "Locate the failure", ("goal-fix",), (), True,
            (AcceptanceCriterion("investigation", "semantic", "requirement-investigation-1"),),
            self.requirements.constraints, frozenset({"read"}),
        )
        self.fix = PlanStep(
            "fix", 20, "Fix and verify", ("goal-fix",), ("investigate",), True,
            (self.criterion,), self.requirements.constraints, frozenset({"write", "test"}),
        )
        self.plan = PlanDocument(PlanPointer("plan-1", 1), self.basis, (self.fix, self.investigate))

    def test_stable_topology_obeys_dependencies_then_ordinals(self) -> None:
        self.assertEqual(validate_plan(self.plan, self.requirements, self.basis), ("investigate", "fix"))
        independent = replace(self.fix, depends_on=(), ordinal=1)
        self.assertEqual(validate_plan(replace(self.plan, steps=(self.investigate, independent)), self.requirements, self.basis), ("fix", "investigate"))

    def test_missing_dependency_self_dependency_and_cycle_are_rejected(self) -> None:
        for dependencies in (("missing",), ("fix",), ("investigate", "investigate")):
            with self.subTest(dependencies=dependencies), self.assertRaises(DecisionError):
                validate_plan(replace(self.plan, steps=(self.investigate, replace(self.fix, depends_on=dependencies))), self.requirements, self.basis)
        cyclic = replace(self.investigate, depends_on=("fix",))
        with self.assertRaisesRegex(DecisionError, "CYCLIC_PLAN"):
            validate_plan(replace(self.plan, steps=(cyclic, self.fix)), self.requirements, self.basis)

    def test_empty_duplicate_and_excessive_steps_are_rejected(self) -> None:
        for steps in ((), (self.fix, self.fix), (self.fix,) * 9):
            with self.subTest(count=len(steps)), self.assertRaises(DecisionError):
                validate_plan(replace(self.plan, steps=steps), self.requirements, self.basis)

    def test_optional_goals_and_optional_acceptance_do_not_cover_requirements(self) -> None:
        requirements = replace(self.requirements, goal_ids=frozenset({"goal-new"}))
        optional = replace(self.fix, required=False, goal_ids=("goal-new",))
        with self.assertRaisesRegex(DecisionError, "MISSING_REQUIRED_GOALS"):
            validate_plan(replace(self.plan, steps=(self.investigate, optional)), requirements, self.basis)
        with self.assertRaisesRegex(DecisionError, "MISSING_REQUIRED_ACCEPTANCE"):
            validate_plan(replace(self.plan, steps=(self.investigate, replace(self.fix, required=False))), self.requirements, self.basis)

    def test_required_criterion_cannot_be_weakened_or_replaced(self) -> None:
        for criterion in (
            replace(self.criterion, kind="semantic"),
            replace(self.criterion, requirement_ref="weaker-requirement"),
        ):
            with self.subTest(criterion=criterion), self.assertRaisesRegex(DecisionError, "WEAKENED_ACCEPTANCE_CRITERION"):
                validate_plan(replace(self.plan, steps=(self.investigate, replace(self.fix, acceptance=(criterion,)))), self.requirements, self.basis)

    def test_missing_acceptance_constraint_and_capability_are_rejected(self) -> None:
        for step, code in (
            (replace(self.fix, acceptance=()), "MISSING_STEP_ACCEPTANCE"),
            (replace(self.fix, constraints=frozenset()), "MISSING_REQUIRED_CONSTRAINT"),
            (replace(self.fix, capabilities=frozenset({"undeclared"})), "PLAN_CAPABILITY_UNAVAILABLE"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(DecisionError, code):
                validate_plan(replace(self.plan, steps=(self.investigate, step)), self.requirements, self.basis)

    def test_stale_plan_cannot_be_sorted_for_execution(self) -> None:
        with self.assertRaisesRegex(DecisionError, "STALE_DECISION_BASIS"):
            validate_plan(self.plan, self.requirements, replace(self.basis, context_revision=1))


class LoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = LoopPolicy("policy-1", 1, 50, 3, 2, 2, 2, 2, 2)
        self.state = LoopState("run-1", "policy-1", 1)

    def event(self, number: int, kind="actor_round", **changes) -> LoopEvent:
        return replace(LoopEvent(f"event-{number}", kind, "step-1", "action-1", "files-1", "evidence-1"), **changes)

    def record(self, event: LoopEvent):
        result = record_loop_event(self.state, event, self.policy)
        self.state = result.state
        return result

    def test_stable_action_replay_after_reconstruction_counts_once(self) -> None:
        first = self.record(self.event(1))
        restored = LoopState(first.state.run_id, first.state.policy_id, first.state.policy_version, tuple(first.state.events))
        replay = record_loop_event(restored, self.event(1), self.policy)
        self.assertTrue(replay.replayed)
        self.assertEqual(len(replay.state.events), 1)
        self.assertFalse(replay.limits_reached)

    def test_same_id_with_different_content_is_a_conflict(self) -> None:
        self.record(self.event(1))
        with self.assertRaisesRegex(DecisionError, "COUNTER_EVENT_CONFLICT"):
            self.record(self.event(1, action_digest="changed"))
        self.assertEqual(len(self.state.events), 1)

    def test_at_limit_reports_stop_and_next_action_is_rejected(self) -> None:
        self.record(self.event(1))
        self.record(self.event(2))
        result = self.record(self.event(3))
        self.assertIn("step_rounds", result.limits_reached)
        self.assertTrue(self.record(self.event(3)).replayed)
        with self.assertRaisesRegex(DecisionError, "LOOP_LIMIT_EXCEEDED"):
            self.record(self.event(4))

    def test_no_progress_ignores_renamed_actions_and_plan_revisions(self) -> None:
        self.record(self.event(1, "observation"))
        self.record(self.event(2, "replan"))
        self.record(self.event(3, "observation", action_digest="renamed-action"))
        result = self.record(self.event(4, "observation"))
        self.assertIn("no_progress", result.limits_reached)

    def test_changed_files_or_evidence_reset_only_the_local_streak(self) -> None:
        self.record(self.event(1, "observation"))
        self.record(self.event(2, "observation"))
        result = self.record(self.event(3, "observation", preconditions_digest="files-2"))
        self.assertNotIn("no_progress", result.limits_reached)
        result = self.record(self.event(4, "observation", preconditions_digest="files-2", evidence_digest="evidence-2"))
        self.assertNotIn("no_progress", result.limits_reached)

    def test_replanning_does_not_reset_question_or_round_counts(self) -> None:
        self.record(self.event(1, "question"))
        self.record(self.event(2, "replan"))
        result = self.record(self.event(3, "question", step_id="new-step"))
        self.assertIn("repeated_questions", result.limits_reached)

    def test_policy_change_and_corrupted_replay_history_are_rejected(self) -> None:
        with self.assertRaisesRegex(DecisionError, "LOOP_POLICY_MISMATCH"):
            record_loop_event(self.state, self.event(1), replace(self.policy, version=2))
        corrupted = replace(self.state, events=(self.event(1), self.event(1)))
        with self.assertRaisesRegex(DecisionError, "DUPLICATE_COUNTER_EVENT"):
            record_loop_event(corrupted, self.event(2), self.policy)

    def test_refresh_report_replan_and_total_event_limits_are_bounded(self) -> None:
        for kind, reached in (("replan", "replans"), ("approval_refresh", "approval_refreshes"), ("report_revision", "report_revisions")):
            with self.subTest(kind=kind):
                state = LoopState("run-1", "policy-1", 1)
                state = record_loop_event(state, self.event(1, kind), self.policy).state
                result = record_loop_event(state, self.event(2, kind), self.policy)
                self.assertIn(reached, result.limits_reached)
                with self.assertRaisesRegex(DecisionError, "LOOP_LIMIT_EXCEEDED"):
                    record_loop_event(result.state, self.event(3, kind), self.policy)
        policy = replace(self.policy, max_events=1)
        result = record_loop_event(self.state, self.event(1), policy)
        self.assertIn("events", result.limits_reached)
        with self.assertRaisesRegex(DecisionError, "LOOP_LIMIT_EXCEEDED"):
            record_loop_event(result.state, self.event(2), policy)

    def test_local_limits_do_not_poison_another_step(self) -> None:
        for number in range(3):
            self.record(self.event(number, "observation"))
        self.assertIn("no_progress", loop_limits_reached(self.state, self.policy, step_id="step-1"))
        self.assertFalse(loop_limits_reached(self.state, self.policy, step_id="step-2"))
        self.assertFalse(loop_limits_reached(self.state, self.policy, step_id=None))
        update = self.record(self.event(4, step_id="step-2"))
        self.assertNotIn("no_progress", update.limits_reached)
        self.assertIn("no_progress", self.record(self.event(2, "observation")).limits_reached)

    def test_rounds_remain_per_step_and_global_limits_survive_step_changes(self) -> None:
        for number in range(3):
            self.record(self.event(number))
        self.assertIn("step_rounds", loop_limits_reached(self.state, self.policy, step_id="step-1"))
        self.assertNotIn("step_rounds", self.record(self.event(4, step_id="step-2")).limits_reached)
        self.record(self.event(5, "replan"))
        self.record(self.event(6, "replan"))
        self.assertIn("replans", loop_limits_reached(self.state, self.policy, step_id="step-2"))
        self.assertIn("replans", loop_limits_reached(self.state, self.policy, step_id=None))
        with self.assertRaisesRegex(DecisionError, "LOOP_LIMIT_EXCEEDED"):
            self.record(self.event(7, step_id="step-1"))


if __name__ == "__main__":
    unittest.main()
