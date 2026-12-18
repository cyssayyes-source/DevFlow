"""Original state10 adoption; successor sending remains outside this fixture."""

import asyncio
from hashlib import sha256
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.compaction_link_documents import encode_compaction_link_document
from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_adoption import CompactionAdoptionService
from devflow.runtime.compaction_adoption_records import load_adoption_record
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.runtime.test_successor_preparation_live import SuccessorPreparationFixture


class CompactionAdoptionTests(SuccessorPreparationFixture, unittest.IsolatedAsyncioTestCase):
    dispatch_timeout_seconds = 30

    async def prepared_link(self):
        await self.pending()
        await self.at_child("successor_adoption_gate")
        self.adoptions = CompactionAdoptionService(self.coordinator, self.runtime)
        proof = await self.driver.inspect_compaction_link(self.position)
        self.assertEqual(proof.origin, self.preparation_position)
        self.assertEqual(proof.link.successor, self.successor)
        self.assertEqual(proof.link.preparation, self.successor_receipt())
        return proof

    def original_rows(self):
        return self.rows(*self.originals(), "artifacts", "compaction_successors",
            "agent_context_bindings", "agent_context_snapshots", "context_source_versions")

    def historical(self):
        with self.db.transaction() as tx:
            return load_adoption_record(tx, self.identity, self.successor.request)

    def assert_no_adoption(self):
        self.assertEqual(self.rows("compaction_adoptions")["compaction_adoptions"], [])
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("compaction_adoption:" + self.identity.run_id, self.successor.request.request_id)).fetchone())

    def assert_original_claim(self):
        with self.db.snapshot() as connection:
            self.assertIsNotNone(connection.execute("SELECT 1 FROM workspace_claims WHERE run_id=?",
                (self.identity.run_id,)).fetchone())

    async def test_actual_stopped_link_adopts_once_and_history_survives_owner_stop(self):
        proof = await self.prepared_link()
        original = self.original_rows()
        receipts = self.rows("command_receipts")["command_receipts"]
        checkpoints = await self.checkpoint_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Adoption republished input")), \
                patch.object(self.runtime, "_build", side_effect=AssertionError("Adoption rebuilt input")):
            adopted = await self.adoptions.adopt(self.position)
        self.assertEqual(adopted.proof, proof)
        self.assertEqual(adopted.adoption_ref, "compaction_adoption_" + adopted.binding_sha256)
        self.assertEqual(self.original_rows(), original)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        actual_receipts = self.rows("command_receipts")["command_receipts"]
        self.assertEqual(actual_receipts[:-1], receipts)
        self.assertEqual(len(actual_receipts), len(receipts) + 1)
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT * FROM compaction_adoptions").fetchall()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual((row["successor_id"], row["run_id"], row["model_step_id"], row["graph_segment_id"]),
                (self.successor.request.request_id, self.identity.run_id, proof.link.preparation.step.model_step_id,
                 adopted.segment_id))
            self.assertEqual(row["link_hash"], sha256(encode_compaction_link_document(proof.link)).hexdigest())
            binding = loads(row["binding"])
            self.assertEqual(binding["origin"], loads(encode_graph_document(proof.origin)))
            self.assertEqual(binding["position"], loads(encode_graph_document(proof.position)))
            self.assertEqual(sha256(row["binding"].encode()).hexdigest(), row["binding_hash"])
            self.assertEqual(connection.execute("SELECT status FROM model_steps WHERE id=?",
                (proof.link.preparation.step.model_step_id,)).fetchone()[0], "prepared")
            self.assertIsNone(connection.execute("SELECT 1 FROM model_attempts WHERE model_step_id=?",
                (proof.link.preparation.step.model_step_id,)).fetchone())
        complete = self.rows(*original, "command_receipts", "compaction_adoptions")
        rebuilt = CompactionAdoptionService(self.coordinator, self.runtime)
        self.assertEqual(await rebuilt.adopt(self.position), adopted)
        self.assertEqual(self.historical(), adopted)
        self.assertEqual(self.rows(*complete), complete)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual((proof.link.preparation.ordinal, proof.link.preparation.max_loops), (2, 2))
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.coordinator.signal_stop(self.identity)
        self.assertTrue(await self.coordinator.drain_run(self.identity, timeout=5))
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
            await rebuilt.adopt(self.position)
        self.assertEqual(self.historical(), adopted)
        self.assertEqual(self.rows(*complete), complete)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_claim()
        self.assert_original_send()

    async def test_sql_failure_after_row_and_receipt_rolls_back_both(self):
        await self.prepared_link()
        before = self.rows(*self.original_rows(), "command_receipts", "compaction_adoptions")
        checkpoints = await self.checkpoint_rows()
        original = SqliteUnitOfWork.store_receipt
        reached = []

        def broken(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            if args[:2] == ("compaction_adoption:" + self.identity.run_id, self.successor.request.request_id):
                reached.append((tx.execute("SELECT count(*) FROM compaction_adoptions").fetchone()[0],
                    tx.execute("SELECT count(*) FROM command_receipts WHERE scope=? AND idempotency_key=?",
                        args[:2]).fetchone()[0]))
                tx.execute("SELECT * FROM missing_compaction_adoption_commit")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=broken, autospec=True):
            with self.assertRaises(sqlite3.OperationalError):
                await self.adoptions.adopt(self.position)
        self.assertEqual(reached, [(1, 1)])
        self.assert_no_adoption()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_claim()
        self.assert_original_send()

    async def test_control_then_source_change_after_inspection_refuses_adoption(self):
        await self.prepared_link()
        tables = ("model_steps", "model_attempts", "model_retirements", "artifacts", "graph_segments",
            "compaction_successors", "compaction_ready", "generic_context_assemblies")
        before = self.rows(*tables)
        checkpoints = await self.checkpoint_rows()
        inspect = self.adoptions.verifier.inspect
        reached = []

        def pause(*args, **kwargs):
            result = inspect(*args, **kwargs)
            self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "adoption_pause", "pause"))
            reached.append("pause")
            return result

        with patch.object(self.adoptions.verifier, "inspect", side_effect=pause):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await self.adoptions.adopt(self.position)
        self.assertEqual(reached, ["pause"])
        self.assert_no_adoption()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.scheduler.set_pause(PauseCommand(self.identity.run_id, 1, "adoption_continue", "continue"))

        def invalidate(*args, **kwargs):
            result = inspect(*args, **kwargs)
            with self.db.transaction() as tx:
                self.sources.invalidate(tx, run_id=self.identity.run_id, source_id="loop_trigger",
                    expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
                tx.commit()
            reached.append("source")
            return result

        with patch.object(self.adoptions.verifier, "inspect", side_effect=invalidate):
            with self.assertRaises(AdmissionDenied):
                await self.adoptions.adopt(self.position)
        self.assertEqual(reached, ["pause", "source"])
        self.assert_no_adoption()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_claim()
        self.assert_original_send()

    async def test_cancelled_passive_caller_retains_worker_and_scope_until_commit(self):
        proof = await self.prepared_link()
        entered, release = Event(), Event()
        original = self.adoptions._adopt
        checks = []

        def blocked(value, check_graph):
            checks.append(check_graph)
            entered.set()
            if not release.wait(30):
                raise AssertionError("Original adoption worker was not released")
            return original(value, check_graph)

        owner = None
        with patch.object(self.adoptions, "_adopt", side_effect=blocked):
            caller = asyncio.create_task(self.adoptions.adopt(self.position))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 20))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "adoption_while_worker_retained")
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Original adoption worker lost its lifecycle owner")
                self.assert_no_adoption()
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
        self.assertIsNotNone(owner)
        adopted = owner.result()
        self.assertEqual(adopted.proof, proof)
        self.assertEqual(self.historical(), adopted)
        self.assertEqual(len(checks), 1)
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "GRAPH_STOPPED_READER_CHANGED"):
            checks[0](tx)
        self.assertEqual(await self.adoptions.adopt(self.position), adopted)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_claim()
        self.assert_original_send()

    async def test_committed_receipt_survives_failed_post_commit_delivery(self):
        proof = await self.prepared_link()
        original = self.driver.inspect_compaction_link
        inspected = []

        async def lost_reply(expected):
            result = await original(expected)
            inspected.append(result)
            if len(inspected) == 2:
                self.assertIsNotNone(self.historical())
                raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
            return result

        with patch.object(self.driver, "inspect_compaction_link", side_effect=lost_reply):
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_STOPPED_READER_CHANGED"):
                await self.adoptions.adopt(self.position)
        self.assertEqual(inspected, [proof, proof])
        adopted = self.historical()
        self.assertIsNotNone(adopted)
        self.assertEqual(adopted.proof, proof)
        before = self.rows(*self.original_rows(), "command_receipts", "compaction_adoptions")
        checkpoints = await self.checkpoint_rows()
        self.assertEqual(await CompactionAdoptionService(self.coordinator, self.runtime).adopt(self.position), adopted)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_claim()
        self.assert_original_send()

    async def test_damaged_logical_receipt_faults_without_reconstructing_adoption(self):
        await self.prepared_link()
        adopted = await self.adoptions.adopt(self.position)
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=? AND idempotency_key=?",
                ("logical_step:" + self.identity.run_id, self.successor.request.request_id))
            tx.commit()
        before = self.rows(*self.original_rows(), "command_receipts", "compaction_adoptions")
        checkpoints = await self.checkpoint_rows()
        with self.assertRaisesRegex(StorageError, "COMPACTION_ADOPTION_CORRUPT"):
            self.historical()
        with self.assertRaises(StorageError):
            await self.adoptions.adopt(self.position)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT binding_hash FROM compaction_adoptions WHERE successor_id=?",
                (self.successor.request.request_id,)).fetchone()
            self.assertEqual(row[0], adopted.binding_sha256)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_claim()
        self.assert_original_send()


if __name__ == "__main__":
    unittest.main()
