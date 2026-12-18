"""Idempotent tool planning application rules."""

import unittest
from types import SimpleNamespace

from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.application.common.serialization import request_digest
from devflow.application.tool_execution.planning import persist_tool_plan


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

    def test_new_plan_validates_registers_and_emits_event(self):
        calls, events = [], []
        result = persist_tool_plan(
            object(), self.request, self.raw,
            existing=None, worker_id="worker", now="now",
            validate_basis=lambda: calls.append("basis"),
            register_arguments=lambda: calls.append("register"),
            plan=lambda transaction, **values: calls.append(("plan", values)),
            advance_version=lambda transaction, run_id: calls.append(("advance", run_id)),
            append_event=lambda run_id, payload, now: events.append((run_id, payload, now)),
        )
        self.assertEqual(result, "arguments")
        self.assertEqual(calls[0:2], ["basis", "register"])
        self.assertEqual(calls[2][0], "plan")
        self.assertEqual(calls[3], ("advance", "run"))
        self.assertEqual(events[0][0], "run")

    def test_existing_plan_replays_or_rejects_conflicts(self):
        existing = {"request_hash": "different", "status": "planned", "arguments_artifact_id": "old"}
        with self.assertRaises(IdempotencyConflict):
            persist_tool_plan(
                object(), self.request, self.raw, existing=existing, worker_id="worker", now="now",
                validate_basis=lambda: None, register_arguments=lambda: None,
                plan=lambda *args, **kwargs: None, advance_version=lambda *args: None,
                append_event=lambda *args: None,
            )

        existing["request_hash"] = request_digest(self.request)
        existing["status"] = "started"
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
            persist_tool_plan(
                object(), self.request, self.raw, existing=existing, worker_id="worker", now="now",
                validate_basis=lambda: None, register_arguments=lambda: None,
                plan=lambda *args, **kwargs: None, advance_version=lambda *args: None,
                append_event=lambda *args: None,
            )
