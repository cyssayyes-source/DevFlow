from dataclasses import replace
from datetime import datetime, timezone
import gc
import unittest
import weakref

from devflow.runtime.health import HealthGate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.admission import (
    AdmissionGate, AdmissionRequest, RunAdmission,
    WorkspaceClaim, check_admission,
)


NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.run = RunAdmission(
            "run_1", "ws_1", "running", "active", 1, 0, 0, 0, None,
            "thread_1", "graph_1", 1, None, None, None, None,
        )
        self.claim = WorkspaceClaim("ws_1", "run_1", 1, "worker_1")
        self.gate = AdmissionGate("healthy", frozenset())
        self.request = AdmissionRequest("run_1", 1, "worker_1", "tool_start", 0, 0)

    def check(self, **changes):
        check_admission(
            changes.get("run", self.run), changes.get("claim", self.claim),
            changes.get("gate", self.gate), changes.get("request", self.request), now=NOW,
        )

    def test_control_can_remove_input_and_wait_barriers_but_cannot_execute_tools(self):
        run = replace(self.run, received_input_seq=1, blocking_approval_id="approval_1")
        self.check(run=run, request=replace(self.request, operation="graph_control"))
        for operation in ("tool_start", "model_request"):
            with self.assertRaisesRegex(AdmissionDenied, "INPUTS_PENDING"):
                self.check(run=run, request=replace(self.request, operation=operation))

    def test_fail_closed_guards(self):
        cases = [
            ({"claim": None}, "WORKSPACE_CLAIM_CONFLICT"),
            ({"claim": replace(self.claim, worker_id="old_worker")}, "WORKSPACE_CLAIM_CONFLICT"),
            ({"request": replace(self.request, execution_epoch=2)}, "EXECUTION_EPOCH_CONFLICT"),
            ({"request": replace(self.request, execution_epoch=True)}, "EXECUTION_EPOCH_CONFLICT"),
            ({"run": replace(self.run, pause_status="requested")}, "RUN_PAUSED"),
            ({"run": replace(self.run, status="recovering")}, "RUN_NOT_READY"),
            ({"run": replace(self.run, stop_reason="BUDGET_EXHAUSTED")}, "RUN_STOPPING"),
            ({"run": replace(self.run, deadline_at=NOW)}, "RUN_DEADLINE_EXCEEDED"),
            ({"run": replace(self.run, blocking_question_id="q1")}, "RUN_WAIT_NOT_CONSUMED"),
            ({"request": replace(self.request, context_revision=1)}, "CONTEXT_SUPERSEDED"),
            ({"gate": AdmissionGate("storage_fault", frozenset())}, "BACKEND_NOT_READY"),
            ({"gate": AdmissionGate("healthy", frozenset({"backup_1"}))}, "ADMISSION_CLOSED"),
        ]
        for changes, code in cases:
            with self.subTest(code=code, changes=changes):
                with self.assertRaisesRegex(AdmissionDenied, code):
                    self.check(**changes)

    def test_valid_current_facts(self):
        self.check()

    def test_control_does_not_bypass_pause(self):
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            self.check(run=replace(self.run, pause_status="paused"),
                       request=replace(self.request, operation="graph_control"))


class HealthTests(unittest.TestCase):
    def test_fault_broadcast_precedes_return_and_does_not_retain_owners(self):
        gate = HealthGate()
        calls = []

        class Owner:
            def stop(self):
                self.assert_faulted = gate.snapshot().status
                calls.append(self.assert_faulted)

        first, released = Owner(), Owner()
        gate.register_fault_handler(first.stop)
        gate.register_fault_handler(released.stop)
        reference = weakref.ref(released)
        del released
        gc.collect()
        self.assertIsNone(reference())
        gate.storage_fault("WRITE_FAILED")
        self.assertEqual(calls, ["storage_fault"])
        late = Owner()
        gate.register_fault_handler(late.stop)
        self.assertEqual(calls, ["storage_fault", "storage_fault"])

    def test_one_fault_handler_failure_does_not_skip_other_owners(self):
        gate = HealthGate()
        calls = []

        class Owner:
            def fail(self):
                raise RuntimeError("stop failed")

            def stop(self):
                calls.append("stopped")

        owner = Owner()
        gate.register_fault_handler(owner.fail)
        gate.register_fault_handler(owner.stop)
        with self.assertRaises(ExceptionGroup) as failure:
            gate.storage_fault("WRITE_FAILED")
        self.assertEqual(str(failure.exception.exceptions[0]), "stop failed")
        self.assertEqual(calls, ["stopped"])
        self.assertEqual(gate.snapshot().status, "storage_fault")

    def test_late_reconcile_cannot_clear_new_fault(self):
        gate = HealthGate()
        revision = gate.begin_reconcile()
        gate.storage_fault("ARTIFACT_WRITE_FAILED")
        self.assertFalse(gate.finish_reconcile(revision))
        self.assertEqual("storage_fault", gate.snapshot().status)
        self.assertFalse(gate.snapshot().durable)

    def test_backup_cleanup_only_removes_its_own_reason(self):
        gate = HealthGate()
        gate.hold("backup_1")
        gate.hold("shutdown_1")
        self.assertTrue(gate.finish_reconcile(gate.begin_reconcile()))
        gate.storage_fault("SQLITE_COMMIT_FAILED")
        gate.release("backup_1")
        self.assertEqual(frozenset({"shutdown_1"}), gate.snapshot().maintenance_reasons)
        self.assertEqual("storage_fault", gate.snapshot().status)
