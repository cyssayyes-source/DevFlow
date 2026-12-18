"""Recheck failed-summary source bytes without preparing or sending a fallback."""

import asyncio
from dataclasses import replace
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.runtime import compaction_failure_context as failure_context
from devflow.runtime.compaction_failure_context import FailureFallbackContextVerifier
from devflow.runtime.compaction_failure_fallback import FailedCompactionFallbackService
from devflow.runtime.compaction_fallback_context import FallbackContextVerifier
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.runtime.test_compaction_failure_fallback import _FailureFixture


class FailureFallbackContextTests(_FailureFixture, unittest.IsolatedAsyncioTestCase):
    async def registered_context(self):
        request, attempt = await self.failed_summary()
        decision = await FailedCompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        return request, attempt, decision, FailureFallbackContextVerifier(self.coordinator, self.runtime)

    async def test_repeated_current_inspection_preserves_original_context_and_retirement(self):
        request, attempt, decision, verifier = await self.registered_context()
        selection = self.material.original
        before, checkpoints = self.decision_rows(), await self.checkpoint_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Inspection published an artifact")):
            inspected = verifier.inspect(self.identity, request.original_request)
            self.assertEqual(verifier.inspect(self.identity, request.original_request), inspected)
            with self.db.transaction() as tx:
                verifier.check_current(tx, inspected)
        self.assertEqual(inspected.decision, decision)
        self.assertEqual(inspected.compaction.selection, selection)
        self.assertEqual(inspected.context.input_bytes, self.store.read_internal(selection.input_ref, run_id="loop"))
        self.assertEqual(inspected.context.manifest_bytes, self.store.read_internal(selection.manifest_ref, run_id="loop"))
        self.assertEqual(inspected.context.assembly_bytes, self.store.read_internal(selection.assembly_ref, run_id="loop"))
        self.assertEqual(inspected.context.exposure.document_bytes,
                         self.store.read_internal(selection.exposure_ref, run_id="loop"))
        self.assertEqual(inspected.evidence_bytes, self.store.read_internal(decision.evidence_ref, run_id="loop"))
        self.assertEqual(loads(inspected.evidence_bytes)["facts"]["retirement"]["id"], attempt["local_retirement_ref"])
        self.assertEqual(inspected.dispatch.document()["role"], request.original_request.role)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(len(before["model_retirements"]), 1)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_ACCEPTED_RESULT_REQUIRED"):
            FallbackContextVerifier(self.coordinator, self.runtime).verify_registered(decision)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_null_response_uses_original_failure_evidence_without_remote_bytes(self):
        self.malformed_body = True
        request, attempt, decision, verifier = await self.registered_context()
        before, checkpoints = self.decision_rows(), await self.checkpoint_rows()
        references = []
        read = self.store.read_internal

        def tracked(reference, *, run_id):
            references.append(reference)
            return read(reference, run_id=run_id)

        with patch.object(self.store, "read_internal", side_effect=tracked), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("Null response was fabricated")):
            inspected = verifier.inspect(self.identity, request.original_request)
            with self.db.transaction() as tx:
                verifier.check_current(tx, inspected)
        evidence = loads(inspected.evidence_bytes)
        self.assertEqual(inspected.decision, decision)
        self.assertIsNone(evidence["response_ref"])
        self.assertIsNone(evidence["facts"]["result"]["response_ref"])
        self.assertEqual(evidence["facts"]["initial_usage"]["charged_tokens"], attempt["reserved_tokens"])
        self.assertTrue(references)
        self.assertNotIn(None, references)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_pause_and_source_change_after_measurement_refuse_current_context(self):
        request, _, _, verifier = await self.registered_context()
        before = self.rows("model_steps", "model_attempts", "model_retirements", "artifacts",
                           "compaction_failure_fallbacks", "compaction_ready", "compaction_successors")
        checkpoints, reached = await self.checkpoint_rows(), []
        measure = failure_context.measure_dispatch

        def paused(*args, **kwargs):
            result = measure(*args, **kwargs)
            self.scheduler.set_pause(PauseCommand("loop", 0, "context_pause", "pause"))
            reached.append("paused")
            return result

        with patch.object(failure_context, "measure_dispatch", side_effect=paused):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                verifier.inspect(self.identity, request.original_request)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.scheduler.set_pause(PauseCommand("loop", 1, "context_continue", "continue"))

        def changed(*args, **kwargs):
            result = measure(*args, **kwargs)
            self.runtime.inputs.guidance("loop", {"kind": "guidance", "text": "Original source changed during measurement"},
                                         idempotency_key="context_new_input")
            reached.append("changed")
            return result

        with patch.object(failure_context, "measure_dispatch", side_effect=changed):
            with self.assertRaises(AdmissionDenied):
                verifier.inspect(self.identity, request.original_request)
        self.assertEqual(reached, ["paused", "changed"])
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_missing_registered_evidence_preserves_original_error_and_seals_owners(self):
        request, _, decision, verifier = await self.registered_context()
        before, checkpoints = self.decision_rows(), await self.checkpoint_rows()
        read = self.store.read_internal
        fault = ArtifactIntegrityError("Original failure evidence is unavailable")

        def missing(reference, *, run_id):
            if reference == decision.evidence_ref:
                raise fault
            return read(reference, run_id=run_id)

        with patch.object(self.store, "read_internal", side_effect=missing), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("Missing evidence republished")):
            with self.assertRaises(ArtifactIntegrityError) as caught:
                verifier.inspect(self.identity, request.original_request)
        self.assertIs(caught.exception, fault)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertTrue(self.gateway._closed)
        self.assert_original_send()

    async def test_changed_original_formal_source_bytes_fault_without_reconstruction(self):
        request, _, _, verifier = await self.registered_context()
        source = next(unit for unit in self.material.original.units if unit.original_ref is not None)
        before, checkpoints = self.decision_rows(), await self.checkpoint_rows()
        read = self.store.read_internal

        def changed(reference, *, run_id):
            content = read(reference, run_id=run_id)
            return content + b"changed" if reference == source.original_ref else content

        with patch.object(self.store, "read_internal", side_effect=changed), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("Changed source republished")):
            with self.assertRaises(ArtifactIntegrityError):
                verifier.inspect(self.identity, request.original_request)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertTrue(self.gateway._closed)
        self.assert_original_send()

    async def test_changed_same_provider_measurement_is_source_fault_without_authority(self):
        request, _, _, verifier = await self.registered_context()
        before, checkpoints = self.decision_rows(), await self.checkpoint_rows()
        measure = failure_context.measure_dispatch

        def different(*args, **kwargs):
            result = measure(*args, **kwargs)
            return replace(result, input_tokens=result.input_tokens + 1)

        with patch.object(failure_context, "measure_dispatch", side_effect=different):
            with self.assertRaisesRegex(StorageError, "COMPACTION_MEASUREMENT_CHANGED"):
                verifier.inspect(self.identity, request.original_request)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertTrue(self.gateway._closed)
        self.assert_original_send()

    async def test_cancelled_reader_retains_original_worker_until_source_reads_finish(self):
        request, _, decision, verifier = await self.registered_context()
        before, checkpoints = self.decision_rows(), await self.checkpoint_rows()
        entered, release, completed = Event(), Event(), []
        read = self.store.read_internal

        def blocked(reference, *, run_id):
            result = read(reference, run_id=run_id)
            if reference == decision.evidence_ref:
                entered.set()
                if not release.wait(30):
                    raise AssertionError("Failure context reader release missing")
            return result

        def inspect(proof):
            self.assertEqual(proof, decision.result)
            result = verifier.inspect(self.identity, request.original_request)
            completed.append(result)
            return result

        with patch.object(self.store, "read_internal", side_effect=blocked), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("Reader published after cancellation")):
            caller = asyncio.create_task(self.coordinator.at_compaction_result(self.position, inspect))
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
                self.assertFalse(completed)
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "failure_context_busy")
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
        self.assertTrue(owner.cancelled())
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0].decision, decision)
        self.assertEqual(self.decision_rows(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_transaction_recheck_rejects_changed_retained_bytes_and_late_source(self):
        request, _, _, verifier = await self.registered_context()
        inspected = verifier.inspect(self.identity, request.original_request)
        before = self.decision_rows()
        changed = (
            replace(inspected, evidence_bytes=inspected.evidence_bytes + b" "),
            replace(inspected, context=replace(inspected.context, input_bytes=inspected.context.input_bytes + b" ")),
        )
        for candidate in changed:
            with self.subTest(candidate=candidate is changed[0]), self.db.transaction() as tx:
                with self.assertRaisesRegex(StorageError, "COMPACTION_FAILURE_CONTEXT_CORRUPT"):
                    verifier.check_current(tx, candidate)
        self.assertEqual(self.decision_rows(), before)
        self.runtime.inputs.guidance("loop", {"kind": "guidance", "text": "Source changed after inspection"},
                                     idempotency_key="context_late_input")
        current = self.decision_rows()
        with self.db.transaction() as tx:
            with self.assertRaises(AdmissionDenied):
                verifier.check_current(tx, inspected)
        self.assertEqual(self.decision_rows(), current)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()


if __name__ == "__main__":
    unittest.main()
