"""Transactional and control regressions for the read-only Gateway."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import patch

from contracts.validation import ContractError, loads
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.hooks import ProjectionIntegrityHook
from devflow.tools.executor import ToolExecutor
from devflow.tools.readonly import ReadOnlyTools
from tests.integration.test_readonly_gateway import GatewayFixture, NOW


@unittest.skipUnless(os.name == "nt", "Windows native adapter required")
class ToolGatewayTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_gateway()

    async def test_proof_mutation_and_same_call_changed_arguments_are_rejected(self):
        prepared = self.prepare()
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_PREFLIGHT_REQUIRED"):
            await self.gateway.execute(replace(prepared, document=prepared.document.replace(b"hello.txt", b"other.txt")))
        await self.gateway.execute(prepared)
        with self.assertRaises(IdempotencyConflict):
            await self.gateway.execute(self.prepare(arguments={"path": "hello.txt", "start_line": 2, "max_lines": 20}))

    async def test_restart_reuses_result_without_native_reexecution(self):
        original = await self.gateway.execute(self.prepare())
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=self.bindings)
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must reuse")):
            recovered = await self.gateway.execute(self.prepare())
        self.assertEqual(recovered, original)
        with self.db.transaction() as tx:
            self.manager.metadata.set_availability(tx, self.tools["read_file"], expected_revision=2,
                                                   status="revoked", evidence_ref=self.evidence, occurred_at=NOW)
            tx.commit()
        self.assertEqual(self.gateway.result(self.identity, "read"), original)

    async def test_unknown_result_retains_slot_and_cannot_reexecute(self):
        with patch.object(ReadOnlyTools, "read_file", side_effect=RuntimeError("injected unknown")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "unknown")
        self.assertFalse(result.adopted)
        self.assertEqual(await self.gateway.execute(self.prepare()), result)
        blocked = await self.gateway.execute(self.prepare("second"))
        self.assertEqual((blocked.status, blocked.result["kind"], blocked.result["reason_code"]),
                         ("denied", "not_started", "TOOL_CALL_UNSETTLED"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE status='unknown'").fetchone()[0], 1)

    async def test_missing_file_records_verified_failure_and_releases_call_slot(self):
        prepared = self.prepare(arguments={"path": "missing.txt", "start_line": 1, "max_lines": 20})
        result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.result["kind"], result.result["error_code"]),
                         ("failed", "completed", "FILE_NOT_FOUND"))
        data = loads(self.store.read_internal(ArtifactRef(**result.result["data_ref"]), run_id=self.run["id"]))
        self.assertEqual(data, {"data": None, "error_code": "FILE_NOT_FOUND"})
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must reuse failure")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual((await self.gateway.execute(self.prepare("next"))).status, "succeeded")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE status IN ('started','unknown')").fetchone()[0], 0)

    async def test_file_hash_precondition_failure_uses_registered_error_envelope(self):
        prepared = self.prepare(arguments={"path": "hello.txt", "start_line": 1, "max_lines": 20,
                                           "expected_sha256": "a" * 64})
        result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.result["error_code"]), ("failed", "FILE_PRECONDITION_CHANGED"))
        data = loads(self.store.read_internal(ArtifactRef(**result.result["data_ref"]), run_id=self.run["id"]))
        self.assertEqual(data, {"data": None, "error_code": "FILE_PRECONDITION_CHANGED"})

    async def test_corrupt_success_cannot_exploit_nullable_data(self):
        original = ReadOnlyTools.read_file

        def corrupt(native, arguments):
            return replace(original(native, arguments), data=None)

        with patch.object(ReadOnlyTools, "read_file", corrupt):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.adopted), ("unknown", False))
        self.assertEqual(result.result["reason_code"], "TOOL_RESULT_UNVERIFIED")

    async def test_executor_rejects_corrupt_error_body_and_retains_unknown_slot(self):
        original = self.gateway._failure

        def corrupt(request, outcome, code, *, put):
            def write(content, kind):
                if kind == "tool_data":
                    content = b'{"error_code":"FILE_NOT_FOUND"}'
                return put(content, kind)
            return original(request, outcome, code, put=write)

        with patch.object(self.gateway, "_failure", corrupt):
            result = await self.gateway.execute(self.prepare(arguments={"path": "missing.txt", "start_line": 1, "max_lines": 20}))
        self.assertEqual((result.status, result.adopted), ("unknown", False))
        self.assertEqual(result.result["reason_code"], "TOOL_RESULT_UNVERIFIED")
        blocked = await self.gateway.execute(self.prepare("next"))
        self.assertEqual(blocked.result["reason_code"], "TOOL_CALL_UNSETTLED")

    async def test_before_hook_veto_is_audited_and_never_dispatches(self):
        outer = self

        class Veto:
            async def before_call(self, view):
                return {"kind": "veto", "reason_code": "POLICY_VETO", "evidence_ref": {
                    "artifact_id": outer.source.reference.artifact_id, "sha256": outer.source.reference.sha256,
                    "size_bytes": outer.source.reference.size_bytes, "classification": "restricted_raw"}}

            async def after_call(self, view, result_projection_ref):
                raise AssertionError("No after hook for denied work")

        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store,
                                           bindings=self.bindings, hooks=(("veto", Veto()),))
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must not dispatch")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "denied")
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT phase,outcome,reason_code FROM tool_hook_audit").fetchone()), ("before", "veto", "POLICY_VETO"))
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.started'").fetchone()[0], 0)

    async def test_after_hook_failure_does_not_rerun_completed_read(self):
        class Hook:
            async def before_call(self, view):
                return {"kind": "continue"}

            async def after_call(self, view, result_projection_ref):
                raise RuntimeError("after failed")

        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store,
                                           bindings=self.bindings, hooks=(("observer", Hook()),))
        result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(await self.gateway.execute(self.prepare()), result)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_hook_audit").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT outcome FROM tool_hook_audit WHERE phase='after'").fetchone()[0], "failed")

    async def test_actual_integrity_hook_reads_only_committed_projections(self):
        def read(ref, maximum):
            self.assertEqual(ref["classification"], "redacted_projection")
            return self.store.read_internal(ArtifactRef(**ref), run_id=self.run["id"])

        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store,
                                           bindings=self.bindings, hooks=(("integrity", ProjectionIntegrityHook(read)),))
        self.assertEqual((await self.gateway.execute(self.prepare())).status, "succeeded")

    async def test_revoke_during_observation_records_but_does_not_adopt(self):
        original = ReadOnlyTools.read_file

        def read(native, arguments):
            result = original(native, arguments)
            with self.db.transaction() as tx:
                self.manager.metadata.set_availability(tx, self.tools["read_file"], expected_revision=2,
                                                       status="revoked", evidence_ref=self.evidence, occurred_at=NOW)
                tx.commit()
            return result

        with patch.object(ReadOnlyTools, "read_file", read):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)

    async def test_result_event_failure_rolls_back_result_artifact_and_leaves_unsettled(self):
        original = self.gateway._register

        def fail_event(tx, records):
            original(tx, records)
            if any(kind == "tool_result_projection" for _, kind in records):
                raise RuntimeError("injected final transaction failure")

        with patch.object(self.gateway, "_register", fail_event):
            with self.assertRaisesRegex(RuntimeError, "injected final"):
                await self.gateway.execute(self.prepare())
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status,result FROM tool_calls").fetchone()
            self.assertEqual(tuple(row), ("started", None))
            self.assertEqual(connection.execute("SELECT count(*) FROM artifacts WHERE kind='tool_data'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.completed'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_observations").fetchone()[0], 0)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
            await self.gateway.execute(self.prepare())

    def test_fractional_native_counters_and_unsupported_tools_are_rejected(self):
        with self.assertRaises(ContractError):
            self.prepare(arguments={"path": "hello.txt", "start_line": 1.0, "max_lines": 20})
        no_bindings = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=())
        self.gateway = no_bindings
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            self.prepare()

    async def test_expired_epoch_does_not_dispatch(self):
        prepared = self.prepare()
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET execution_epoch=execution_epoch+1 WHERE id=?", (self.run["id"],))
            tx.commit()
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must not dispatch")):
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_EPOCH_CONFLICT"):
                await self.gateway.execute(prepared)

    async def test_recovered_planned_call_can_be_disposed_after_pause(self):
        prepared = self.prepare()
        self.gateway._plan(self.gateway._document(prepared))
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=self.bindings)
        result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.result["kind"], result.result["reason_code"]), ("denied", "not_started", "RUN_PAUSED"))

    async def test_maintenance_after_reservation_does_not_interrupt_current_operation(self):
        original = ToolExecutor.execute
        outer = self

        async def execute(executor, catalog, invocation):
            outer.health.hold("backup")
            return await original(executor, catalog, invocation)

        with patch.object(ToolExecutor, "execute", execute):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "succeeded")
        self.assertTrue(result.adopted)
        self.assertIn("backup", self.health.snapshot().maintenance_reasons)

    async def test_pause_before_reservation_settles_planned_call_without_execution(self):
        outer = self

        class Pause:
            async def before_call(self, view):
                outer.scheduler.set_pause(PauseCommand(outer.run["id"], 0, "pause", "pause"))
                return {"kind": "continue"}

            async def after_call(self, view, result_projection_ref):
                raise AssertionError("No adapter ran")

        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store,
                                           bindings=self.bindings, hooks=(("pause", Pause()),))
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must not execute")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.result["kind"], result.result["reason_code"]), ("denied", "not_started", "RUN_PAUSED"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE status IN ('planned','started','unknown')").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.started'").fetchone()[0], 0)

    async def test_input_after_planning_before_reservation_is_disposed(self):
        original = self.gateway._projection

        def project(source, value):
            result = original(source, value)
            if "arguments_sha256" in value:
                with self.db.transaction() as tx:
                    tx.execute("UPDATE runs SET received_input_seq=1,context_revision=1 WHERE id=?", (self.run["id"],))
                    tx.commit()
            return result

        with patch.object(self.gateway, "_projection", project), patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must not execute")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.result["kind"], result.result["reason_code"]), ("denied", "not_started", "CONTEXT_SUPERSEDED"))

    async def test_pause_after_reservation_before_handler_allows_current_operation(self):
        original = ToolExecutor.execute
        outer = self

        async def execute(executor, catalog, invocation):
            outer.scheduler.set_pause(PauseCommand(outer.run["id"], 0, "pause", "pause"))
            return await original(executor, catalog, invocation)

        with patch.object(ToolExecutor, "execute", execute):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "succeeded")
        self.assertTrue(result.adopted)
        self.assertEqual(self.runs.get(self.run["id"])["pause_status"], "requested")

    async def test_new_input_after_reservation_allows_operation_but_prevents_adoption(self):
        original = ToolExecutor.execute
        outer = self

        async def execute(executor, catalog, invocation):
            with outer.db.transaction() as tx:
                tx.execute("UPDATE runs SET received_input_seq=1,context_revision=1 WHERE id=?", (outer.run["id"],))
                tx.commit()
            return await original(executor, catalog, invocation)

        with patch.object(ToolExecutor, "execute", execute):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)

    async def test_cancel_after_reservation_before_handler_records_proven_not_started(self):
        original = ToolExecutor.execute
        outer = self

        async def execute(executor, catalog, invocation):
            with outer.db.transaction() as tx:
                tx.execute("UPDATE runs SET cancel_requested_at=? WHERE id=?", (NOW, outer.run["id"]))
                tx.commit()
            return await original(executor, catalog, invocation)

        with patch.object(ToolExecutor, "execute", execute), patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must not execute")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.result["kind"]), ("cancelled", "not_started"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE status IN ('planned','started','unknown')").fetchone()[0], 0)

    async def test_late_health_fault_retains_success_without_adoption(self):
        original = self.gateway._projection

        def project(source, value):
            result = original(source, value)
            if value.get("kind") == "completed":
                self.health.storage_fault("INJECTED_FAULT")
            return result

        with patch.object(self.gateway, "_projection", project):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)

    async def test_late_deadline_retains_success_without_adoption(self):
        original = self.gateway._projection

        def project(source, value):
            result = original(source, value)
            if value.get("kind") == "completed":
                self.scheduler.clock = lambda: datetime.now(timezone.utc) + timedelta(days=1)
            return result

        with patch.object(self.gateway, "_projection", project):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)

    async def test_late_wait_slot_retains_success_without_adoption(self):
        original = self.gateway._projection

        def project(source, value):
            result = original(source, value)
            if value.get("kind") == "completed":
                with self.db.transaction() as tx:
                    tx.execute("UPDATE runs SET blocking_approval_id='wait' WHERE id=?", (self.run["id"],))
                    tx.commit()
            return result

        with patch.object(self.gateway, "_projection", project):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)


if __name__ == "__main__":
    unittest.main()
