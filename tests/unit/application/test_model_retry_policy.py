"""Fast model retry policy checks without a graph or database."""

from datetime import UTC, datetime, timedelta
import unittest
from unittest.mock import Mock

from devflow.application.common.errors import AdmissionDenied
from devflow.application.models.retry import RetryAfter
from devflow.application.models.retry_policy import require_retry_reason, resolve_retry, schedule_retry


class ModelRetryPolicyTests(unittest.TestCase):
    now = datetime(2026, 1, 1, tzinfo=UTC)

    def setUp(self):
        self.source = Mock()
        self.invalidated = Mock(return_value=False)
        self.verify_agent = Mock()

    def decide(self, *, received=2, delay=0):
        return resolve_retry(
            received_input_seq=received, applied_input_seq=2, context_revision=7,
            expected_input_seq=2, expected_revision=7, check_source=self.source,
            invalidation_proven=self.invalidated, require_agent_change=self.verify_agent,
            clock=lambda: self.now, retry_at=(self.now + timedelta(seconds=delay)).isoformat(),
        )

    def test_backoff_and_provider_minimum_charge_the_same_deadline(self):
        advice = RetryAfter(429, self.now - timedelta(seconds=1), 9)
        for number, jitter, expected in ((1, 0, 8), (5, 1, 16), (100, 1, 60)):
            deadline, charge = schedule_retry(
                settled_at=self.now, attempt_no=number, jitter=jitter, retry_after=advice,
            )
            self.assertEqual((deadline, charge), (self.now + timedelta(seconds=expected), expected))
        with self.assertRaises(ValueError):
            schedule_retry(settled_at=self.now, attempt_no=1, jitter=float("nan"), retry_after=None)

    def test_gate_and_input_precedence(self):
        self.assertEqual(self.decide(received=3), ("superseded", "MODEL_CONTEXT_SUPERSEDED"))
        self.source.assert_not_called()
        self.assertEqual(self.decide(delay=1), ("wait", None))
        self.assertEqual(self.decide(), ("ready", None))

    def test_invalidation_and_agent_changes_need_positive_evidence(self):
        self.source.side_effect = AdmissionDenied("CONTEXT_SOURCE_INVALIDATED")
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            self.decide()
        self.invalidated.return_value = True
        self.assertEqual(self.decide(), ("superseded", "CONTEXT_SOURCE_INVALIDATED"))
        self.source.side_effect = AdmissionDenied("AGENT_PLAN_SUPERSEDED")
        self.verify_agent.side_effect = AdmissionDenied("AGENT_PLAN_UNAVAILABLE")
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_PLAN_UNAVAILABLE"):
            self.decide()

    def test_refusal_cannot_be_replayed_as_supersession(self):
        self.source.side_effect = AdmissionDenied("CONTEXT_REGISTRATION_CORRUPT")
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REGISTRATION_CORRUPT"):
            self.decide()
        with self.assertRaises(ValueError):
            require_retry_reason("superseded", "CONTEXT_REGISTRATION_CORRUPT")
        with self.assertRaises(ValueError):
            require_retry_reason("ready", "CONTEXT_SOURCE_EXPIRED")
