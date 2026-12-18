"""State12 counts only its verified original fallback input, without sending it."""

import asyncio
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.logical_model import preparation
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_fallback import CompactionFallbackService
from devflow.runtime.compaction_fallback_records import load_original_fallback
from devflow.runtime.compaction_fallback_steps import ActiveFallbackPreparation
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_fallback import CompactionFallback
from devflow.application.runs.control import PauseCommand
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.application.common.errors import StorageError
from tests.runtime.test_compaction_continuation import _Fixture as ContinuationFixture


class _Fixture(ContinuationFixture):
    async def prepare_fallback_step(self, identity, fallback):
        if not hasattr(self, "fallback_steps"):
            self.fallback_steps = ActiveFallbackPreparation(self.coordinator, self.runtime)
        return await self.fallback_steps.prepare_fallback_step(identity, fallback)

    async def at_preparation(self, *, final_step=False, rejected=False):
        if final_step:
            await self.prepare_ready(final_step=True)
            await self.replacement.evaluate(self.position)
            self.decision = await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        else:
            await self.decide(rejected=rejected)
        await self.at_child("prepare_fallback_step")
        self.fallback_steps = ActiveFallbackPreparation(self.coordinator, self.runtime)
        return CompactionFallback(self.decision.result, self.decision.original_input_ref, self.decision.decision_ref)

    def receipt(self):
        request = self.decision.result.request.original_request
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("logical_step:" + self.identity.run_id, request.request_id)).fetchone()
        return None if row is None else preparation(loads(row[0])["preparation"])

    def assert_no_ordinary_step(self):
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_steps WHERE run_id=? AND request_id=?",
                (self.identity.run_id, self.decision.result.request.original_request.request_id)).fetchone()[0], 0)
        self.assertIsNone(self.receipt())
        self.assert_original_send()


class FallbackPreparationTests(_Fixture, unittest.IsolatedAsyncioTestCase):
    async def test_original_input_count_receipt_replay_and_explicit_send_refusal(self):
        binding = await self.at_preparation()
        before = self.rows("artifacts", "generic_context_assemblies", "agent_role_requests", "model_attempts",
                           "compaction_fallbacks", "compaction_successors", "compaction_adoptions")
        observed = []
        prepare = self.fallback_steps.prepare_fallback_step

        async def replay(identity, fallback):
            result = await prepare(identity, fallback)
            snapshot = self.immutable_rows()
            again = await ActiveFallbackPreparation(self.coordinator, self.runtime).prepare_fallback_step(identity, fallback)
            self.assertEqual(again, result)
            self.assertEqual(self.immutable_rows(), snapshot)
            observed.append(result)
            return result

        with patch.object(self.fallback_steps, "prepare_fallback_step", side_effect=replay), patch.object(
                self.store, "publish_raw", side_effect=AssertionError("Fallback rebuilt original context")):
            await self.next_segment()
        self.assertEqual(self.position.tasks[-1].node, "request_once")
        result = self.receipt()
        self.assertIsInstance(result, PreparedLogicalModel)
        self.assertEqual(observed, [result])
        self.assertEqual((result.ordinal, result.max_loops), (2, 2))
        self.assertEqual(result.request, binding.result.request.original_request)
        self.assertEqual((result.step.input_ref, result.step.input_sha256),
                         (binding.original_input_ref.artifact_id, binding.original_input_ref.sha256))
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await prepare(self.identity, binding)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_FALLBACK_PREPARATION_REQUIRED"):
            await self.runtime.prepare_logical_model_step(self.identity, result.request)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_FALLBACK_DISPATCH_NOT_ENABLED"):
            await self.gateway.request_once(self.identity, result.step)
        self.assert_original_send()

    async def test_last_summary_loop_has_original_typed_limit_without_step_or_send(self):
        binding = await self.at_preparation(final_step=True)
        before = self.rows("model_steps", "model_attempts", "artifacts", "compaction_fallbacks")
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_FALLBACK_PREPARATION_REQUIRED"):
            await self.runtime.prepare_logical_model_step(self.identity, binding.result.request.original_request)
        self.assertIsNone(self.receipt())
        await self.next_segment()
        result = self.receipt()
        self.assertIsInstance(result, ModelLoopLimit)
        self.assertEqual((result.consumed_loops, result.max_loops), (2, 2))
        self.assertEqual(result.request, binding.result.request.original_request)
        for _ in range(3):
            if self.position.next_nodes == ("fallback_limit",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("fallback_limit",))
        proof = await StoppedModelLoopReader(self.driver).inspect_model_loop_limit(self.position)
        self.assertEqual(proof.limit, result)
        self.assertEqual(self.rows(*before), before)
        self.assert_original_send()

    async def test_candidate_rejection_prepares_same_original_input(self):
        binding = await self.at_preparation(rejected=True)
        await self.next_segment()
        result = self.receipt()
        self.assertIsInstance(result, PreparedLogicalModel)
        self.assertEqual(result.step.input_ref, binding.original_input_ref.artifact_id)
        self.assertEqual(self.decision.disposition, "candidate_invalid")
        self.assertEqual(self.position.tasks[-1].node, "request_once")
        self.assert_original_send()

    async def test_original_step_and_logical_receipt_roll_back_together(self):
        await self.at_preparation()
        before = self.rows("model_steps", "model_attempts", "budget_accounts", "artifacts", "command_receipts")
        store = SqliteUnitOfWork.store_receipt
        reached = []

        def fail(tx, scope, key, *args, **kwargs):
            result = store(tx, scope, key, *args, **kwargs)
            if scope == "logical_step:loop" and key == self.decision.result.request.original_request.request_id:
                reached.append(True)
                tx.execute("SELECT * FROM missing_fallback_step_commit_table")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=fail, autospec=True):
            with self.assertRaises(sqlite3.OperationalError):
                await self.next_segment()
        self.assertEqual(reached, [True])
        self.assertEqual(self.rows(*before), before)
        self.assert_no_ordinary_step()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)

    async def test_pause_after_evidence_read_is_checked_inside_commit(self):
        await self.at_preparation()
        verify = self.fallback_steps.verifier.verify_registered

        def pause(*args, **kwargs):
            verify(*args, **kwargs)
            self.scheduler.set_pause(PauseCommand("loop", 0, "fallback_pause", "pause"))

        with patch.object(self.fallback_steps.verifier, "verify_registered", side_effect=pause):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await self.next_segment()
        self.assert_no_ordinary_step()
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_corrupt_original_receipt_faults_before_fallback_preparation(self):
        await self.at_preparation()
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_fallback:loop'")
            tx.commit()
        with self.assertRaises(StorageError):
            await self.next_segment()
        self.assert_no_ordinary_step()
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    async def test_original_lookup_rejects_hidden_projection_and_orphan_receipt(self):
        binding = await self.at_preparation(final_step=True)
        for mutation in ("projection", "orphan_receipt", "summary_id"):
            with self.subTest(mutation=mutation), self.db.transaction() as tx:
                prior = tx.execute("SELECT id FROM agent_role_requests WHERE id<>? LIMIT 1",
                    (binding.result.request.original_request.request_id,)).fetchone()
                self.assertIsNotNone(prior)
                tx.execute("DROP TRIGGER immutable_compaction_fallback")
                tx.execute("DROP TRIGGER retained_compaction_fallback")
                if mutation == "projection":
                    tx.execute("UPDATE compaction_fallbacks SET original_request_id=?", (prior[0],))
                elif mutation == "orphan_receipt":
                    tx.execute("DELETE FROM compaction_fallbacks")
                else:
                    tx.execute("DROP TRIGGER immutable_compaction_model_request")
                    row = tx.execute("SELECT request FROM compaction_model_requests WHERE id=?",
                        (binding.result.request.summary_request.request_id,)).fetchone()
                    request = loads(row[0])
                    request["value"]["request_id"] = "other_summary"
                    tx.execute("UPDATE compaction_model_requests SET request=? WHERE id=?",
                        (canonical_bytes(request).decode(), binding.result.request.summary_request.request_id))
                with self.assertRaisesRegex(StorageError, "COMPACTION_FALLBACK_CORRUPT"):
                    load_original_fallback(tx, self.identity, binding.result.request.original_request)
        self.assert_no_ordinary_step()

    async def test_source_invalidated_after_read_cannot_commit_preparation(self):
        await self.at_preparation()
        verify = self.fallback_steps.verifier.verify_registered

        def invalidate(*args, **kwargs):
            verify(*args, **kwargs)
            with self.db.transaction() as tx:
                self.sources.invalidate(tx, run_id="loop", source_id="loop_trigger", expected_validity_version=1,
                    status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
                tx.commit()

        with patch.object(self.fallback_steps.verifier, "verify_registered", side_effect=invalidate):
            with self.assertRaises(AdmissionDenied):
                await self.next_segment()
        self.assert_no_ordinary_step()
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_cancelled_waiter_retains_preparation_until_worker_cleanup(self):
        await self.at_preparation()
        entered, release = Event(), Event()
        verify = self.fallback_steps.verifier.verify_registered

        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(30):
                raise AssertionError("Preparation worker was not released")
            return verify(*args, **kwargs)

        with patch.object(self.fallback_steps.verifier, "verify_registered", side_effect=blocked):
            caller = asyncio.create_task(self.next_segment())
            owner = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 20))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                self.assertFalse(owner.done())
                self.coordinator.stop_all()
                self.assertFalse(await self.coordinator.drain_for_termination(self.identity, timeout=0.01))
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
                self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=20))
        self.assert_no_ordinary_step()


if __name__ == "__main__":
    unittest.main()
