"""Original pending representation, before any successor graph authority exists."""

import asyncio
from dataclasses import replace
import unittest
from unittest.mock import patch

from devflow.runtime.compaction_successor_context import SuccessorContextVerifier
from devflow.runtime.compaction_successor_records import require_successor_record
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.runtime import test_compaction_replacement as support
from tests.runtime import test_compaction_successor as successor_support


class SuccessorContextTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    history_padding = successor_support.CompactionSuccessorTests.history_padding
    prepare_useful = successor_support.CompactionSuccessorTests.prepare_useful
    source_rows = successor_support.CompactionSuccessorTests.source_rows

    async def pending(self, *, final_step=False):
        await self.prepare_useful(final_step=final_step)
        self.pending_successor = await self.successors.register(self.position)
        self.verifier = SuccessorContextVerifier(self.coordinator, self.runtime)
        return self.pending_successor

    async def inspect_pending(self):
        return await asyncio.to_thread(self.verifier.inspect, self.identity, self.pending_successor.request)

    async def test_final_slot_reconstruction_is_read_only_and_remains_unsendable(self):
        successor = await self.pending(final_step=True)
        before = self.rows(*self.source_rows(), "artifacts", "command_receipts", "compaction_successors")
        checkpoints = await self.checkpoint_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("inspection published bytes")):
            inspected = await self.inspect_pending()
            self.verifier = SuccessorContextVerifier(self.coordinator, self.runtime)
            self.assertEqual(await self.inspect_pending(), inspected)
        self.assertEqual(inspected.record.successor, successor)
        self.assertEqual(inspected.proof.position, self.position)
        self.assertEqual(inspected.input_bytes, self.store.read_internal(successor.input_ref, run_id="loop"))
        self.assertEqual(inspected.record.basis.sources, successor.source_guard)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        with self.db.transaction() as tx:
            self.verifier.check_current(tx, inspected)
            self.assertEqual(require_successor_record(tx, self.identity, successor.request), inspected.record)
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_REQUIRED"):
                self.sources.basis_for(tx, successor.request.request_id, self.identity)
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_ROLE_REQUEST_MISMATCH"):
            await self.runtime.prepare_logical_model_step(self.identity, successor.request)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_current_transaction_rejects_original_receipt_and_result_corruption(self):
        successor = await self.pending()
        inspected = await self.inspect_pending()
        before = self.rows(*self.source_rows(), "artifacts", "command_receipts", "compaction_successors")
        mutations = (
            (None, "UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_successor:loop'", ()),
            (None, "UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_replacement:loop'", ()),
            (None, "UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_ready:loop'", ()),
            (None, "UPDATE command_receipts SET response_body='[]' WHERE scope='logical_step:loop' AND idempotency_key=?",
             (successor.compaction.summary_request.request_id,)),
            ("immutable_model_attempt_result", "UPDATE model_attempts SET result='[]' WHERE id=?", (self.attempt()["id"],)),
            ("immutable_compaction_successor", "UPDATE compaction_successors SET binding_hash=?", ("0" * 64,)),
        )
        for trigger, sql, parameters in mutations:
            with self.subTest(sql=sql), self.db.transaction() as tx:
                if trigger is not None:
                    tx.execute('DROP TRIGGER "' + trigger + '"')
                tx.execute(sql, parameters)
                with self.assertRaises(StorageError):
                    self.verifier.check_current(tx, inspected)
                # Leaving without commit restores both original data and triggers.
            with self.db.transaction() as tx:
                self.verifier.check_current(tx, inspected)
        for changed in (replace(inspected, input_bytes=b"substituted"),
                        replace(inspected, proof=replace(inspected.proof, origin=inspected.proof.position))):
            with self.subTest(changed=type(changed).__name__), self.db.transaction() as tx:
                with self.assertRaises(StorageError):
                    self.verifier.check_current(tx, changed)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_source_change_after_meter_and_pause_are_current_refusals(self):
        await self.pending()
        original = await self.inspect_pending()
        self.scheduler.set_pause(PauseCommand("loop", 0, "inspect_pause", "pause"))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await self.inspect_pending()
        self.scheduler.set_pause(PauseCommand("loop", 1, "inspect_continue", "continue"))
        self.assertEqual(await self.inspect_pending(), original)
        from devflow.runtime import compaction_successor_context as module
        measure = module.measure_dispatch
        calls = []

        def invalidate(*args, **kwargs):
            result = measure(*args, **kwargs)
            calls.append(result)
            if len(calls) == 2:
                with self.db.transaction() as tx:
                    self.sources.invalidate(tx, run_id="loop", source_id="loop_trigger", expected_validity_version=1,
                        status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
                    tx.commit()
            return result

        before = self.rows("model_steps", "model_attempts", "compaction_successors", "artifacts", "command_receipts")
        with patch.object(module, "measure_dispatch", side_effect=invalidate):
            with self.assertRaises(AdmissionDenied):
                await self.inspect_pending()
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_original_artifact_fault_closes_shared_owner_without_writes(self):
        successor = await self.pending()
        self.store._path(successor.assembly_ref.artifact_id).write_bytes(b"corrupt successor assembly")
        before = self.rows(*self.source_rows(), "artifacts", "command_receipts", "compaction_successors")
        with self.assertRaises(ArtifactIntegrityError):
            await self.inspect_pending()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.gateway._closed)
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()


if __name__ == "__main__":
    unittest.main()
