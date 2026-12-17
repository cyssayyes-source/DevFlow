from dataclasses import replace
from unittest import TestCase

from devflow.agent.decisions import LoopEvent, LoopPolicy, LoopState, record_loop_event
from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.loop import pending_event, require_replay


class LoopPolicyTests(TestCase):
    def setUp(self) -> None:
        self.policy = LoopPolicy("fixed", 1, 20, 3, 3, 3, 3, 3, 3)
        self.start = LoopState("run", "fixed", 1)
        self.event = LoopEvent("one", "actor_round", "step", "a" * 64, "b" * 64, "c" * 64)
        self.first = record_loop_event(self.start, self.event, self.policy)
        self.replay = record_loop_event(self.first.state, self.event, self.policy)
        self.second = record_loop_event(self.first.state, replace(self.event, event_id="two"), self.policy)

    def test_append_requires_one_event(self) -> None:
        self.assertEqual(pending_event(self.start, self.first), self.event)
        for bad in (self.second, replace(self.replay, state=self.start)):
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_LOOP_EVENT_REQUIRED"):
                pending_event(self.start, bad)

    def test_original_replay_survives_newer_events(self) -> None:
        self.assertIsNone(pending_event(self.first.state, self.replay))
        require_replay(self.second.state, self.first.state, self.replay, self.policy)

    def test_changed_history_or_limits_reject_replay(self) -> None:
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_LOOP_VERSION_CONFLICT"):
            require_replay(self.start, self.first.state, self.replay, self.policy)
        altered = replace(self.replay, limits_reached=frozenset({"changed"}))
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_LOOP_EVENT_CONFLICT"):
            require_replay(self.second.state, self.first.state, altered, self.policy)
