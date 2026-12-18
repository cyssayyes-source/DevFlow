from dataclasses import asdict
from unittest import TestCase

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.failure import ACTIVE_TIME, DEADLINE, active_origin, deadline_origin, require_time_failure
from devflow.application.runs.ports import GraphIdentity

NOW = "2026-01-01T00:00:00.000000Z"


class TimeFailureTests(TestCase):
    def test_cancel_and_other_stop_reason_take_precedence(self):
        run = {"status": "waiting_input", "cancel_requested_at": None, "stop_reason": DEADLINE}
        require_time_failure(run, DEADLINE)
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_CONFLICT"):
            require_time_failure(run, ACTIVE_TIME)
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_CONFLICT"):
            require_time_failure({**run, "cancel_requested_at": NOW}, DEADLINE)

    def test_deadline_requires_original_canonical_observation(self):
        run = {"deadline_at": NOW}
        origin = {"error_code": DEADLINE, "deadline_at": NOW, "observed_at": NOW}
        self.assertEqual(deadline_origin(run, origin), origin)
        for stamp in ("2025-12-31T23:59:59.999999Z", "2026-01-01T00:00:00Z"):
            with self.assertRaisesRegex(AdmissionDenied, "FAILURE_CAUSE_UNVERIFIED"):
                deadline_origin(run, {**origin, "observed_at": stamp})

    def test_active_time_replay_reconstructs_original_total_for_same_worker(self):
        identity = GraphIdentity("run", "thread", 1, "v1", 1)
        state = {"mode": "monotonic.v1", "version": 4, "total_ns": 13, "limit_ns": 10}
        interval = dict(
            asdict(identity), worker_id="worker", id="i", owner_token="token", origin_ns=4, high_water_ns=15
        )
        origin = dict(
            error_code=ACTIVE_TIME,
            mode="monotonic.v1",
            ledger_version=3,
            interval_id="i",
            owner_token="token",
            high_water_ns=12,
            total_ns=10,
            limit_ns=10,
            observed_at=NOW,
        )

        def facts():
            return state, interval

        self.assertEqual(active_origin(identity, "worker", origin, facts=facts), origin)
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_CAUSE_UNVERIFIED"):
            active_origin(identity, "other", origin, facts=facts)
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_CAUSE_UNVERIFIED"):
            active_origin(identity, "worker", {**origin, "total_ns": 11}, facts=facts)
