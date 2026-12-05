"""Question identity and repeated-content comparison have separate meanings."""

from copy import deepcopy
from dataclasses import replace
import unittest

from devflow.agent.decisions import LoopEvent, LoopPolicy, LoopState, record_loop_event
from devflow.agent.role_output import RoleOutputError, question_comparison_digest


class QuestionComparisonTests(unittest.TestCase):
    def proposal(self):
        return {"context": {"run_id": "run", "workspace_id": "workspace", "execution_epoch": 1,
            "based_input_seq": 0, "context_revision": 0}, "question_key": "original_key",
            "prompt": "Choose a target", "allow_skip": True, "response_schema": {
                "type": "object", "additionalProperties": False, "required": ["target"],
                "properties": {"target": {"type": "string", "title": "Target", "minLength": 1, "maxLength": 40}}}}

    def test_assigned_identity_and_context_do_not_reset_comparison(self):
        original = self.proposal()
        digest = question_comparison_digest(original)
        changed = deepcopy(original)
        changed["question_key"] = "second_key"
        changed["context"].update(run_id="other_run", based_input_seq=1, context_revision=2)
        self.assertEqual(question_comparison_digest(changed), digest)
        self.assertEqual(question_comparison_digest(dict(reversed(list(original.items())))), digest)
        self.assertEqual(len(digest), 64)
        self.assertEqual(original, self.proposal())

    def test_content_schema_or_skip_change_has_distinct_comparison(self):
        original = self.proposal()
        digest = question_comparison_digest(original)
        variants = []
        wording = deepcopy(original)
        wording["prompt"] = "Choose another target"
        variants.append(wording)
        schema = deepcopy(original)
        schema["response_schema"]["properties"]["target"]["maxLength"] = 41
        variants.append(schema)
        variants.append({**original, "allow_skip": False})
        for proposal in variants:
            with self.subTest(proposal=proposal):
                self.assertNotEqual(question_comparison_digest(proposal), digest)

    def test_invalid_proposals_cannot_produce_a_comparison(self):
        original = self.proposal()
        invalid = [None, {}, {**original, "extra": "authority"}, {**original, "allow_skip": 1},
                   {**original, "prompt": "x" * 70000}]
        external = deepcopy(original)
        external["response_schema"]["properties"]["target"] = {"$ref": "https://untrusted.invalid/schema"}
        invalid.append(external)
        for value in invalid:
            with self.subTest(value_type=type(value).__name__), self.assertRaises(RoleOutputError):
                question_comparison_digest(value)

    def test_independent_questions_reach_limit_and_exact_reentry_is_idempotent(self):
        policy = LoopPolicy("questions", 1, 20, 4, 2, 2, 2, 2, 2)
        state = LoopState("run", policy.policy_id, policy.version)
        events = []
        for number in range(2):
            proposal = {**self.proposal(), "question_key": "question_" + str(number)}
            event = LoopEvent("step_" + str(number) + ":question", "question", "plan_step",
                question_comparison_digest(proposal), "source_" + str(number), "evidence_" + str(number))
            update = record_loop_event(state, event, policy)
            state = update.state
            events.append(event)
        self.assertIn("repeated_questions", update.limits_reached)
        replayed = record_loop_event(state, events[-1], policy)
        self.assertTrue(replayed.replayed)
        self.assertEqual(replayed.state, state)
        changed = {**self.proposal(), "prompt": "Choose another target"}
        update = record_loop_event(state, replace(events[-1], event_id="step_2:question",
            action_digest=question_comparison_digest(changed)), policy)
        self.assertEqual(len(update.state.events), 3)


if __name__ == "__main__":
    unittest.main()
