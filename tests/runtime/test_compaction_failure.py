"""Actual stopped summary failure facts, without fallback or ordinary sends."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
from threading import Event
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.runtime.compaction_failure import StoppedCompactionFailure
from devflow.runtime.models import ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.agent.state.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_compaction_execution as execution
from tests.runtime import test_stopped_compaction as source


_TABLES = ("runs", "workspace_claims", "model_steps", "model_attempts", "model_retirements",
    "model_usage_evidence", "budget_accounts", "command_receipts", "artifacts", "run_events",
    "graph_segments", "compaction_ready", "compaction_fallbacks", "compaction_candidate_fallbacks")


class CompactionFailureTests(source._StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    graph_version = COMPACTION_GRAPH_VERSION
    state_schema_version = COMPACTION_STATE_VERSION
    gateway_protocol = ModelProtocol.ATTEMPT_V1
    adapter_version = "langchain_attempt_v1"
    driver_factory = execution.CompactionExecutionTests.driver_factory
    asyncSetUp = execution.CompactionExecutionTests.asyncSetUp
    register_request = execution.CompactionExecutionTests.register_request
    at_child = execution.CompactionExecutionTests.at_child
    logical_receipt = execution.CompactionExecutionTests.logical_receipt
    accounting = execution.CompactionExecutionTests.accounting
    drain_gateway = execution.CompactionExecutionTests.drain_gateway
    rebuild_runtime = execution.CompactionExecutionTests.rebuild_runtime
    compaction_checkpoint = execution.CompactionExecutionTests.compaction_checkpoint
    retry_checkpoint = execution.CompactionExecutionTests.retry_checkpoint
    resolve_model_retry = execution.CompactionExecutionTests.resolve_model_retry
    prepare_summary = execution.CompactionExecutionTests.prepare_summary
    http_transport = execution.CompactionExecutionTests.http_transport
    to_summary_result = execution.CompactionExecutionTests.to_summary_result
    attempt = execution.CompactionExecutionTests.attempt

    def response(self, spec, request):
        self.assertEqual(spec.document()["role"], "compactor")
        self.requests.append(("compactor", request))
        if getattr(self, "retry_first", False) and len(self.requests) == 1:
            return httpx.Response(429, headers={"retry-after": "1"}, json={"error": {"message": "offline"}})
        if getattr(self, "malformed_body", False):
            return httpx.Response(200, content=b'{"status":"completed","status":"completed","output":[]}',
                                  headers={"content-type": "application/json"})
        return httpx.Response(200, json={"status": "completed", "output": [],
            "model": self.profile["model_id"], "usage": {"input_tokens": 13, "output_tokens": 7}})

    async def failed_summary(self):
        request = await self.prepare_summary()
        await self.to_summary_result()
        self.assertEqual(self.position.next_nodes, ("compaction_result",))
        attempt = self.attempt()
        self.assertEqual((attempt["status"], attempt["error_code"]), ("failed", "MODEL_RESPONSE_INVALID"))
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertIsNone(attempt["retry_ref"])
        return request, attempt

    async def test_original_failure_repeated_inspection_and_late_usage_do_not_change_evidence(self):
        request, attempt = await self.failed_summary()
        inspector = StoppedCompactionFailure(self.coordinator, self.runtime)
        before = self.rows(*_TABLES)
        inspected = await inspector.inspect(self.position)
        self.assertEqual(inspected, await StoppedCompactionFailure(self.coordinator, self.runtime).inspect(self.position))
        self.assertEqual(self.rows(*_TABLES), before)
        self.assertEqual(inspected.proof.request, request)
        self.assertEqual(inspected.error_code, "MODEL_RESPONSE_INVALID")
        self.assertEqual(inspected.retirement_ref, attempt["local_retirement_ref"])
        self.assertEqual(loads(inspected.result_bytes), loads(attempt["result"]))
        self.assertEqual(loads(inspected.request_bytes), loads(attempt["request"]))
        self.assertEqual(sha256(inspected.evidence).hexdigest(), inspected.sha256)
        self.assertEqual(loads(inspected.evidence)["facts"]["initial_usage"]["charged_tokens"], 20)
        self.assertIsNotNone(inspected.response_ref)
        self.assertEqual((len(self.requests), len(self.credential_reads), [x.closes for x in self.transports]), (1, 1, [1]))
        usage = {"input_tokens": 17, "output_tokens": 8, "cached_input_tokens": 0, "measurement_quality": "measured"}
        self.gateway.record_usage(attempt["id"], "late_actual_usage", revision=2, usage=usage)
        revised = self.rows(*_TABLES)
        self.assertEqual(await inspector.inspect(self.position), inspected)
        self.assertEqual(self.rows(*_TABLES), revised)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_invalid_body_has_no_fabricated_response_and_cannot_promote_other_outcomes(self):
        self.malformed_body = True
        _, attempt = await self.failed_summary()
        inspector = StoppedCompactionFailure(self.coordinator, self.runtime)
        inspected = await inspector.inspect(self.position)
        self.assertIsNone(inspected.response_ref)
        self.assertEqual(loads(inspected.result_bytes)["usage"]["measurement_quality"], "unknown")
        self.assertEqual(loads(inspected.evidence)["facts"]["initial_usage"]["charged_tokens"], attempt["reserved_tokens"])
        proof = inspected.proof
        before = self.rows(*_TABLES)
        for outcome in (replace(proof.outcome, kind="unavailable", error_code="MODEL_RETIREMENT_UNVERIFIED"),
                        replace(proof.outcome, kind="stale", error_code="MODEL_CONTEXT_SUPERSEDED"),
                        replace(proof.outcome, attempt_id=None, error_code="MODEL_STEP_FAILED"),
                        replace(proof.outcome, error_code="MODEL_REQUEST_FAILED")):
            with self.subTest(outcome=outcome):
                with self.assertRaises(AdmissionDenied):
                    inspector.require_failure_evidence(None, replace(proof, outcome=outcome))
        self.assertEqual(self.rows(*_TABLES), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_original_ready_retry_is_retained_and_unsettled_retry_is_not_final(self):
        self.retry_first = True
        self.retry_now = self.now
        self.gateway.clock = lambda: self.retry_now
        await self.prepare_summary()
        await self.at_child("retry_gate")
        original = self.attempt()
        self.assertEqual(original["error_code"], "MODEL_RATE_LIMITED")
        inspector = StoppedCompactionFailure(self.coordinator, self.runtime)
        with self.assertRaises((AdmissionDenied, ValueError)):
            await inspector.inspect(self.position)
        self.retry_now = datetime.fromisoformat(original["retry_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
        await self.at_child("request_once")
        await self.to_summary_result()
        before = self.rows(*_TABLES)
        inspected = await inspector.inspect(self.position)
        self.assertEqual(inspected.proof.retry_resolution.disposition, "ready")
        self.assertEqual(inspected.proof.retry_resolution.original_outcome.attempt_id, original["id"])
        self.assertEqual(loads(inspected.request_bytes)["attempt_no"], 2)
        self.assertEqual(self.rows(*_TABLES), before)
        self.assertEqual((len(self.requests), self.accounting()["consumed"]["logical_steps"]), (2, 1))

    async def test_pause_and_changed_original_source_remain_business_refusals(self):
        await self.failed_summary()
        inspector = StoppedCompactionFailure(self.coordinator, self.runtime)
        self.scheduler.set_pause(PauseCommand("loop", 0, "failure_pause", "pause"))
        with self.assertRaises(AdmissionDenied):
            await inspector.inspect(self.position)
        self.scheduler.set_pause(PauseCommand("loop", 1, "failure_continue", "continue"))
        self.runtime.inputs.guidance("loop", {"kind": "guidance", "text": "Changed original source"},
                                     idempotency_key="failure_new_input")
        before = self.rows(*_TABLES)
        with self.assertRaises(AdmissionDenied):
            await inspector.inspect(self.position)
        self.assertEqual(self.rows(*_TABLES), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_uncertain_attempt_or_missing_retirement_never_becomes_final_failure(self):
        _, attempt = await self.failed_summary()
        inspector = StoppedCompactionFailure(self.coordinator, self.runtime)
        inspected = await inspector.inspect(self.position)
        proof = inspected.proof
        before = self.rows(*_TABLES)
        changes = (
            ("DROP TRIGGER final_model_attempt", "UPDATE model_attempts SET status='unknown' WHERE id=?", (attempt["id"],)),
            (None, "UPDATE model_attempts SET local_retirement_ref=NULL WHERE id=?", (attempt["id"],)),
            (None, "UPDATE model_attempts SET retry_ref='unresolved_retry' WHERE id=?", (attempt["id"],)),
            (None, "UPDATE model_steps SET current_attempt_id=? WHERE id=?", (attempt["id"], attempt["model_step_id"])),
            (None, "UPDATE model_steps SET accepted_attempt_id=?, response_ref=? WHERE id=?",
             (attempt["id"], attempt["response_ref"], attempt["model_step_id"])),
        )
        for trigger, sql, parameters in changes:
            with self.subTest(sql=sql), self.db.transaction() as tx:
                if trigger is not None:
                    tx.execute(trigger)
                tx.execute(sql, parameters)
                with self.assertRaises(AdmissionDenied):
                    inspector.require_failure_evidence(tx, proof)
                # No commit: restore the original fixture before the next case.
        self.assertEqual(self.rows(*_TABLES), before)
        restored = inspector.require_failure_evidence(None, proof)
        self.assertEqual(canonical_bytes(restored), canonical_bytes(loads(inspected.evidence)["facts"]))
        self.assertEqual((await inspector.inspect(self.position)).proof, proof)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_damaged_original_result_faults_shared_health_without_fallback(self):
        _, attempt = await self.failed_summary()
        with self.db.transaction() as tx:
            trigger = tx.execute("SELECT sql FROM sqlite_master WHERE name='immutable_model_attempt_result'").fetchone()[0]
            tx.execute("DROP TRIGGER immutable_model_attempt_result")
            tx.execute("UPDATE model_attempts SET result='[]' WHERE id=?", (attempt["id"],))
            tx.commit()
        try:
            with self.assertRaisesRegex(StorageError, "COMPACTION_FAILURE_EVIDENCE_CORRUPT"):
                await StoppedCompactionFailure(self.coordinator, self.runtime).inspect(self.position)
            self.assertEqual(self.health.snapshot().status, "storage_fault")
            self.assertTrue(self.coordinator._closed)
            self.assertTrue(self.gateway._closed)
            self.assertEqual(len(self.requests), 1)
        finally:
            with self.db.transaction() as tx:
                tx.execute("UPDATE model_attempts SET result=? WHERE id=?", (attempt["result"], attempt["id"]))
                tx.execute(trigger)
                tx.commit()

    async def test_missing_failure_artifact_is_source_fault_not_model_failure(self):
        await self.failed_summary()
        inspector = StoppedCompactionFailure(self.coordinator, self.runtime)
        read = self.store.read_internal
        response_id = self.attempt()["response_ref"]

        def missing(reference, *, run_id):
            if reference.artifact_id == response_id:
                raise ArtifactIntegrityError("Original failed response missing")
            return read(reference, run_id=run_id)

        with patch.object(self.store, "read_internal", side_effect=missing):
            with self.assertRaises(ArtifactIntegrityError):
                await inspector.inspect(self.position)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertEqual(len(self.requests), 1)

    async def test_cancelled_reader_retains_original_worker_until_artifact_inspection_finishes(self):
        await self.failed_summary()
        inspector = StoppedCompactionFailure(self.coordinator, self.runtime)
        entered, release = Event(), Event()
        inspect = inspector._inspect
        before = self.rows(*_TABLES)

        def blocked(proof):
            entered.set()
            if not release.wait(30):
                raise AssertionError("Original failed-summary worker release missing")
            return inspect(proof)

        with patch.object(inspector, "_inspect", side_effect=blocked):
            caller = asyncio.create_task(inspector.inspect(self.position))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                for _ in range(2):
                    owner.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
            finally:
                release.set()
                await asyncio.gather(owner, caller, return_exceptions=True)
        self.assertTrue(owner.cancelled())
        self.assertEqual(self.rows(*_TABLES), before)
        self.assertEqual((await inspector.inspect(self.position)).proof.position, self.position)


if __name__ == "__main__":
    unittest.main()
