"""Idempotent tool planning application rules."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.application.common.serialization import request_digest
from devflow.application.tool_execution.planning import PlanningLedger, persist_tool_plan


class ToolPlanningTests(unittest.TestCase):
    def setUp(self):
        self.request = {
            "call_id": "call",
            "identity": {"run_id": "run", "execution_epoch": 2},
            "tool": {"tool_id": "read_file", "version": 1},
            "operation": "observe",
            "based_input_seq": 3,
            "context_revision": 4,
            "source_ref": {"artifact_id": "source"},
        }
        self.raw = SimpleNamespace(reference=SimpleNamespace(
            artifact_id="arguments", sha256="a" * 64,
        ))

        self.ledger = Mock(spec=PlanningLedger)

    def persist(self):
        return persist_tool_plan(
            self.ledger, self.request, self.raw, worker_id="worker", now="now",
            validate_basis=self.validate, register_arguments=self.register,
        )

    def test_new_plan_validates_registers_and_emits_event(self):
        calls = []
        self.ledger.existing.return_value = None
        self.validate = lambda: calls.append("basis")
        self.register = lambda: calls.append("register")
        self.ledger.plan.side_effect = lambda call, payload: calls.append("plan")
        self.assertEqual(self.persist(), "arguments")
        self.assertEqual(calls, ["basis", "register", "plan"])
        call, payload = self.ledger.plan.call_args.args
        self.assertEqual((call.run_id, call.now, call.request_hash), ("run", "now", request_digest(self.request)))
        self.assertEqual(payload["call_id"], call.call_id)
        self.assertEqual(payload["arguments_hash"], self.raw.reference.sha256)

    def test_existing_plan_replays_or_rejects_conflicts(self):
        self.validate, self.register = Mock(), Mock()
        existing = {"request_hash": "different", "status": "planned", "arguments_artifact_id": "old"}
        self.ledger.existing.return_value = existing
        with self.assertRaises(IdempotencyConflict):
            self.persist()
        existing["request_hash"] = request_digest(self.request)
        self.assertEqual(self.persist(), "old")
        existing["status"] = "started"
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
            self.persist()
        self.validate.assert_not_called()
        self.register.assert_not_called()
        self.ledger.plan.assert_not_called()
