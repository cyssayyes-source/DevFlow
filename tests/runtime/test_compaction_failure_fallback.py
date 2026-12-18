"""Real retired summary failures create decisions, never ordinary model sends."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime import compaction_failure_fallback as failure_fallback
from devflow.runtime.compaction_failure_fallback import FailedCompactionFallbackService
from devflow.runtime.compaction_fallback_context import FallbackContextVerifier
from devflow.runtime.compaction_fallback_records import (
    load_fallback_record, load_original_fallback, require_summary_not_suppressed, suppression_binding,
)
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.runtime import test_compaction_failure as failure_support
from tests.runtime import test_compaction_ready as ready_support
from tests.runtime import test_stopped_compaction as source_support


_TABLES = (*failure_support._TABLES, "compaction_failure_fallbacks", "compaction_successors",
    "compaction_adoptions", "agent_role_requests", "generic_context_assemblies", "agent_loop_events",
    "role_candidates", "agent_decisions")


class _FailureFixture(source_support._StoppedCompactionFixture):
    graph_version = failure_support.CompactionFailureTests.graph_version
    state_schema_version = failure_support.CompactionFailureTests.state_schema_version
    gateway_protocol = failure_support.CompactionFailureTests.gateway_protocol
    adapter_version = failure_support.CompactionFailureTests.adapter_version
    driver_factory = failure_support.CompactionFailureTests.driver_factory
    asyncSetUp = failure_support.CompactionFailureTests.asyncSetUp
    register_request = failure_support.CompactionFailureTests.register_request
    at_child = failure_support.CompactionFailureTests.at_child
    logical_receipt = failure_support.CompactionFailureTests.logical_receipt
    accounting = failure_support.CompactionFailureTests.accounting
    drain_gateway = failure_support.CompactionFailureTests.drain_gateway
    rebuild_runtime = failure_support.CompactionFailureTests.rebuild_runtime
    compaction_checkpoint = failure_support.CompactionFailureTests.compaction_checkpoint
    retry_checkpoint = failure_support.CompactionFailureTests.retry_checkpoint
    resolve_model_retry = failure_support.CompactionFailureTests.resolve_model_retry
    prepare_summary = failure_support.CompactionFailureTests.prepare_summary
    http_transport = failure_support.CompactionFailureTests.http_transport
    to_summary_result = failure_support.CompactionFailureTests.to_summary_result
    attempt = failure_support.CompactionFailureTests.attempt
    response = failure_support.CompactionFailureTests.response
    failed_summary = failure_support.CompactionFailureTests.failed_summary
    checkpoint_rows = ready_support.CompactionReadyTests.checkpoint_rows
    assert_original_send = ready_support.CompactionReadyTests.assert_original_send

    def decision_rows(self):
        return self.rows(*_TABLES)

    def assert_no_decision(self):
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_failure_fallbacks").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts "
                "WHERE scope='compaction_fallback:loop'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM artifacts "
                "WHERE kind='compaction_failure_evidence'").fetchone()[0], 0)


class FailedCompactionFallbackTests(_FailureFixture, unittest.IsolatedAsyncioTestCase):
    async def test_original_retry_history_is_required_but_historical_read_does_not_grant_current_authority(self):
        self.retry_first = True
        self.retry_now = self.now
        self.gateway.clock = lambda: self.retry_now
        await self.prepare_summary()
        await self.at_child("retry_gate")
        first = self.attempt()
        self.retry_now = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
        await self.at_child("request_once")
        await self.to_summary_result()
        service = FailedCompactionFallbackService(self.coordinator, self.runtime)
        decision = await service.register(self.position)
        proof = decision.result
        self.assertEqual(proof.retry_resolution.original_outcome.attempt_id, first["id"])
        self.assertEqual(proof.retry_resolution.disposition, "ready")
        evidence = loads(self.store.read_internal(decision.evidence_ref, run_id="loop"))
        self.assertEqual(evidence["facts"]["request"]["attempt_no"], 2)
        self.assertEqual((len(self.requests), self.accounting()["consumed"]["logical_steps"]), (2, 1))
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=?",
                       ("model_retry:" + first["id"],))
            with self.assertRaises(StorageError):
                load_fallback_record(tx, self.identity, proof.request.summary_request)
        self.scheduler.set_pause(PauseCommand("loop", 0, "failure_history_pause", "pause"))
        before = self.decision_rows()
        with self.db.transaction() as tx:
            self.assertEqual(load_fallback_record(tx, self.identity, proof.request.summary_request), decision)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await service.register(self.position)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_original_failure_atomic_decision_replay_and_cross_role_suppression(self):
        request, attempt = await self.failed_summary()
        service = FailedCompactionFallbackService(self.coordinator, self.runtime)
        before, checkpoints = self.decision_rows(), await self.checkpoint_rows()
        decision = await service.register(self.position)
        self.assertEqual(decision.disposition, "summary_failed")
        self.assertEqual(decision.evidence_code, "MODEL_RESPONSE_INVALID")
        self.assertEqual(decision.result.request, request)
        self.assertEqual(decision.result.position, self.position)
        self.assertEqual(decision.original_input_ref, self.material.original.input_ref)
        self.assertNotEqual(decision.original_input_ref, request.context_ref)
        self.assertIsNone(decision.evaluation_ref)
        self.assertIsNotNone(decision.evidence_ref)
        self.assertEqual(decision.decision_ref, "compaction_fallback_" + sha256(decision.binding).hexdigest())
        after = self.decision_rows()
        for table, rows in before.items():
            if table not in {"command_receipts", "artifacts", "compaction_failure_fallbacks"}:
                self.assertEqual(after[table], rows, table)
        self.assertEqual(len(after["command_receipts"]), len(before["command_receipts"]) + 1)
        self.assertEqual(len(after["artifacts"]), len(before["artifacts"]) + 1)
        self.assertEqual(len(after["compaction_failure_fallbacks"]), 1)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        evidence_bytes = self.store.read_internal(decision.evidence_ref, run_id="loop")
        evidence = loads(evidence_bytes)
        self.assertEqual(evidence["format"], "devflow.compaction-failure-evidence.v1")
        self.assertEqual(evidence["facts"]["request"], loads(attempt["request"]))
        self.assertEqual(evidence["facts"]["result"], loads(attempt["result"]))
        self.assertEqual(evidence["facts"]["retirement"]["id"], attempt["local_retirement_ref"])
        self.assertEqual(evidence["facts"]["initial_usage"]["charged_tokens"], 20)
        self.assertEqual(decision.evidence_ref.sha256, sha256(evidence_bytes).hexdigest())
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("replay republished failure")):
            replay = await FailedCompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(replay, decision)
        self.assertEqual(self.decision_rows(), after)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        selection = self.material.original
        other = replace(selection, selection_id="other_failure_selection",
            requested_role=replace(selection.requested_role, request_id="other_failure_role", role="evaluator"),
            units=tuple(replace(unit, unit_id="other_" + str(index), ordinal=index + 8)
                        for index, unit in enumerate(selection.units)))
        self.assertEqual(suppression_binding(other), suppression_binding(selection))
        with self.db.transaction() as tx:
            self.assertEqual(load_fallback_record(tx, self.identity, request.summary_request), decision)
            self.assertEqual(load_original_fallback(tx, self.identity, request.original_request), decision)
            require_summary_not_suppressed(tx, selection)
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_SAME_SOURCES_SUPPRESSED"):
                require_summary_not_suppressed(tx, other)
            require_summary_not_suppressed(tx, replace(other, config_hash="a" * 64))
            changed = replace(other.units[0], source=replace(other.units[0].source,
                validity_version=other.units[0].source.validity_version + 1))
            require_summary_not_suppressed(tx, replace(other, units=(changed, *other.units[1:])))
        usage = {"input_tokens": 17, "output_tokens": 8, "cached_input_tokens": 0, "measurement_quality": "measured"}
        self.gateway.record_usage(attempt["id"], "late_actual_usage", revision=2, usage=usage)
        revised = self.decision_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("late usage republished evidence")):
            self.assertEqual(await service.register(self.position), decision)
        self.assertEqual(self.decision_rows(), revised)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_invalid_json_body_registers_without_fabricating_remote_response(self):
        self.malformed_body = True
        request, attempt = await self.failed_summary()
        decision = await FailedCompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        evidence = loads(self.store.read_internal(decision.evidence_ref, run_id="loop"))
        self.assertIsNone(evidence["response_ref"])
        self.assertIsNone(evidence["facts"]["result"]["response_ref"])
        self.assertEqual(evidence["facts"]["initial_usage"]["charged_tokens"], attempt["reserved_tokens"])
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM compaction_failure_fallbacks WHERE id=?",
                                     (request.summary_request.request_id,)).fetchone()
            self.assertIsNone(row["response_ref"])
            self.assertEqual(row["retirement_ref"], attempt["local_retirement_ref"])
        self.assert_original_send()

    async def test_sql_failure_after_receipt_rolls_back_decision_evidence_and_suppression(self):
        await self.failed_summary()
        before = self.decision_rows()
        original, reached = SqliteUnitOfWork.store_receipt, []

        def broken(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            if args[0] == "compaction_fallback:loop":
                reached.append((tx.execute("SELECT count(*) FROM compaction_failure_fallbacks").fetchone()[0],
                    tx.execute("SELECT count(*) FROM artifacts WHERE kind='compaction_failure_evidence'").fetchone()[0]))
                tx.execute("SELECT * FROM missing_failed_summary_receipt_commit")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=broken, autospec=True):
            with self.assertRaises(sqlite3.OperationalError):
                await FailedCompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(reached, [(1, 1)])
        self.assertEqual(self.decision_rows(), before)
        self.assert_no_decision()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertTrue(self.gateway._closed)
        self.assertTrue(before["workspace_claims"])
        self.assert_original_send()

    async def test_pause_and_changed_source_after_measurement_refuse_without_decision(self):
        await self.failed_summary()
        service = FailedCompactionFallbackService(self.coordinator, self.runtime)
        original, reached = failure_fallback.measure_dispatch, []
        before = self.rows("model_steps", "model_attempts", "model_retirements", "artifacts", "compaction_ready")

        def paused(*args, **kwargs):
            result = original(*args, **kwargs)
            self.scheduler.set_pause(PauseCommand("loop", 0, "failure_decision_pause", "pause"))
            reached.append("paused")
            return result

        with patch.object(failure_fallback, "measure_dispatch", side_effect=paused):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await service.register(self.position)
        self.assert_no_decision()
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.scheduler.set_pause(PauseCommand("loop", 1, "failure_decision_continue", "continue"))

        def changed(*args, **kwargs):
            result = original(*args, **kwargs)
            self.runtime.inputs.guidance("loop", {"kind": "guidance", "text": "Changed source after capacity check"},
                                         idempotency_key="failure_decision_new_input")
            reached.append("changed")
            return result

        with patch.object(failure_fallback, "measure_dispatch", side_effect=changed):
            with self.assertRaises(AdmissionDenied):
                await service.register(self.position)
        self.assertEqual(reached, ["paused", "changed"])
        self.assert_no_decision()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_original_capacity_and_changed_measurement_cannot_create_decision(self):
        await self.failed_summary()
        service = FailedCompactionFallbackService(self.coordinator, self.runtime)
        inspected = await service.inspector.inspect(self.position)
        with self.db.transaction() as tx:
            record, spec, _ = service._current(tx, inspected)
        original = service.replacement._original_selection(record.selection)
        # Capacity policy validation is pure; the real stored context remains intact.
        document = spec.document()
        document["capacity"]["input_limit_tokens"] = original.measurement.input_tokens - 1
        narrowed = FrozenModelDispatchSpec(canonical_bytes(document))
        manifest = loads(original.manifest_bytes)
        manifest["capacity"] = document["capacity"]
        manifest_bytes = canonical_bytes(manifest)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_ORIGINAL_CAPACITY_EXCEEDED"):
            FallbackContextVerifier._capacity(narrowed,
                replace(original, manifest_bytes=manifest_bytes, manifest_sha256=sha256(manifest_bytes).hexdigest()),
                original.measurement)
        before = self.decision_rows()
        measure = failure_fallback.measure_dispatch

        def different(*args, **kwargs):
            result = measure(*args, **kwargs)
            return replace(result, input_tokens=result.input_tokens + 1)

        with patch.object(failure_fallback, "measure_dispatch", side_effect=different):
            with self.assertRaisesRegex(StorageError, "COMPACTION_MEASUREMENT_CHANGED"):
                await service.register(self.position)
        self.assertEqual(self.decision_rows(), before)
        self.assert_no_decision()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_corrupt_original_decision_receipt_seals_health_without_republication(self):
        await self.failed_summary()
        service = FailedCompactionFallbackService(self.coordinator, self.runtime)
        await service.register(self.position)
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_fallback:loop'")
            tx.commit()
        before = self.decision_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("corrupt receipt republished")):
            with self.assertRaises(StorageError):
                await service.register(self.position)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_damaged_registered_evidence_keeps_original_artifact_error(self):
        await self.failed_summary()
        service = FailedCompactionFallbackService(self.coordinator, self.runtime)
        decision = await service.register(self.position)
        original = self.store.read_internal
        fault = ArtifactIntegrityError("Original failure evidence bytes are missing")

        def missing(reference, *, run_id):
            if reference == decision.evidence_ref:
                raise fault
            return original(reference, run_id=run_id)

        before = self.decision_rows()
        with patch.object(self.store, "read_internal", side_effect=missing), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("missing evidence republished")):
            with self.assertRaises(ArtifactIntegrityError) as caught:
                await service.register(self.position)
        self.assertIs(caught.exception, fault)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_cancelled_caller_and_owner_retain_worker_until_atomic_commit_then_replay(self):
        await self.failed_summary()
        service = FailedCompactionFallbackService(self.coordinator, self.runtime)
        entered, release = Event(), Event()
        original = service._read_originals
        checkpoints = await self.checkpoint_rows()

        def blocked(*args):
            original(*args)
            entered.set()
            if not release.wait(30):
                raise AssertionError("Failed-summary decision worker release missing")

        with patch.object(service, "_read_originals", side_effect=blocked):
            caller = asyncio.create_task(service.register(self.position))
            owner = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 15))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                for _ in range(2):
                    owner.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(owner.done())
                self.assert_no_decision()
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "failure_decision_busy")
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
        self.assertTrue(owner.cancelled())
        committed = self.decision_rows()
        self.assertEqual(len(committed["compaction_failure_fallbacks"]), 1)
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("committed decision republished")):
            decision = await FailedCompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(decision.disposition, "summary_failed")
        self.assertEqual(self.decision_rows(), committed)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()


if __name__ == "__main__":
    unittest.main()
