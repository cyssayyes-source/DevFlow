"""Authorization must remain bound to the exact settled decision."""

from dataclasses import replace
from datetime import UTC, datetime
import unittest

from devflow.application.approvals.consume import ApprovalEvidence, require_consumed
from devflow.application.approvals.decide import ApprovalDecision
from devflow.application.approvals.stage import invalidation_reason, require_current_basis
from devflow.application.common.errors import AdmissionDenied


class ApprovalDecisionTests(unittest.TestCase):
    def setUp(self):
        self.request = dict(decision="approve", approval_revision=1, expected_approval_version=2, expected_run_version=3)
        self.state = dict(approval_id="a", blocking_id="a", run_status="waiting_approval", approval_status="pending",
                          parked=True, revision=1, approval_version=2, run_version=3)

    def test_decisions_preserve_outcome(self):
        for value, expected in (("approve", "approved"), ("deny", "denied")):
            command = ApprovalDecision.parse({**self.request, "decision": value})
            self.assertEqual(command.transition(**self.state), expected)

    def test_only_exact_integer_versions_are_valid(self):
        for key in ("approval_revision", "expected_approval_version", "expected_run_version"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                ApprovalDecision.parse({**self.request, key: 1.0})

    def test_stale_version_cannot_change_a_decision(self):
        command = ApprovalDecision.parse(self.request)
        for key in ("revision", "approval_version", "run_version"):
            with self.subTest(key=key), self.assertRaisesRegex(AdmissionDenied, "APPROVAL_VERSION_CONFLICT"):
                command.transition(**{**self.state, key: 4})

    def test_inactive_slot_takes_precedence_over_version_conflict(self):
        command = ApprovalDecision.parse(self.request)
        for key, value in dict(blocking_id="b", parked=False, run_status="running", approval_status="denied").items():
            with self.subTest(key=key), self.assertRaisesRegex(AdmissionDenied, "APPROVAL_NOT_PENDING"):
                command.transition(**{**self.state, key: value, "revision": 4})


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.request = {"identity": {"execution_epoch": 1}, "based_input_seq": 3, "context_revision": 2}
        self.evidence = ApprovalEvidence(
            approval_id="a", revision=2, execution_epoch=1, status="approved", decision="approve",
            settled=1, confirmed_segment_id="s", arguments_ref="args", arguments_artifact_id="args",
            review="{}", request='{"based_input_seq":3,"context_revision":2}', binding_hash="h",
            expires_at="2026-01-02T00:00:00Z", intent_id="i", intent_kind="decision",
            intent_status="settled", payload='{"binding_hash":"h","decision":"approve"}',
            dispatch_segment_id="s", segment_status="settled", segment_operation="resume",
        )

    def check(self, evidence):
        return require_consumed(evidence, self.request, clock=lambda: datetime(2026, 1, 1, tzinfo=UTC),
                                refusal="PATCH_APPROVAL_NOT_CONSUMED")

    def test_only_matching_resume_is_accepted(self):
        self.assertIs(self.check(self.evidence), self.evidence)
        for key, value in {
            "execution_epoch": 2, "status": "pending", "decision": "deny", "settled": 0,
            "confirmed_segment_id": "other", "arguments_ref": "other", "intent_id": None,
            "intent_kind": "timeout", "intent_status": "pending", "segment_operation": "advance",
            "payload": "{}", "segment_status": "running", "expires_at": "2026-01-01T00:00:00Z",
        }.items():
            with self.subTest(field=key), self.assertRaisesRegex(AdmissionDenied, "PATCH_APPROVAL_NOT_CONSUMED"):
                self.check(replace(self.evidence, **{key: value}))

    def test_missing_resume_cannot_prove_consumption(self):
        for missing in (None, ""):
            with self.subTest(value=missing), self.assertRaisesRegex(AdmissionDenied, "PATCH_APPROVAL_NOT_CONSUMED"):
                self.check(replace(self.evidence, confirmed_segment_id=missing, dispatch_segment_id=missing))

    def test_context_change_has_distinct_refusal(self):
        self.request["context_revision"] += 1
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SUPERSEDED"):
            self.check(self.evidence)


class ApprovalValidityTests(unittest.TestCase):
    def test_reasons_follow_lifecycle_order(self):
        run = dict(status="cancelling", cancel_requested_at=None, stop_reason=None, received_input_seq=2,
                   applied_input_seq=1, context_revision=1, execution_policy_digest="new")
        proposal = dict(request='{"based_input_seq":1,"context_revision":1}',
                        review='{"execution_policy_digest":"old"}', expires_at="2026-01-01T00:00:00Z")

        def clock():
            return datetime(2026, 1, 1, tzinfo=UTC)

        def reason(deadline=False):
            return invalidation_reason(run, proposal, deadline_exceeded=lambda: deadline, clock=clock)

        self.assertEqual(reason(True), "RUN_STOPPING")
        run["status"] = "waiting_approval"
        self.assertEqual(reason(True), "RUN_DEADLINE_EXCEEDED")
        self.assertEqual(reason(), "APPROVAL_EXPIRED")
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SUPERSEDED"):
            require_current_basis(run, based_input_seq=1, context_revision=1, reviewed_policy="old",
                                  expires_at=proposal["expires_at"], clock=clock)
        proposal["expires_at"] = None
        self.assertEqual(reason(), "CONTEXT_SUPERSEDED")
        run["received_input_seq"] = 1
        self.assertEqual(reason(), "POLICY_CHANGED")
        run["execution_policy_digest"] = "old"
        self.assertIsNone(reason())
