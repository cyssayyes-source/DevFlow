"""Pending successor context over the original accepted and measured exchange."""

import asyncio
from dataclasses import asdict, replace
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_successor import CompactionSuccessorService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.agent.state.compaction_successor import CompactionSuccessor
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.runtime import test_compaction_replacement as replacement_support


class CompactionSuccessorTests(replacement_support._Fixture, unittest.IsolatedAsyncioTestCase):
    history_padding = "Original historical detail remains unresolved. " * 180

    async def prepare_useful(self, *, final_step=False):
        await self.prepare_ready(final_step=final_step)
        self.measured = await self.replacement.evaluate(self.position)
        self.assertEqual(self.measured.disposition, "useful")
        self.successors = CompactionSuccessorService(self.coordinator, self.runtime)

    def source_rows(self):
        return self.rows(*self.originals(), "agent_context_bindings", "agent_context_snapshots",
                         "context_source_versions")

    def assert_no_successor(self):
        self.assertEqual(self.rows("compaction_successors")["compaction_successors"], [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts "
                "WHERE scope='compaction_successor:loop'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM artifacts WHERE kind IN "
                "('compaction_successor_manifest','compaction_successor_assembly')").fetchone()[0], 0)

    async def test_final_slot_registers_distinct_pending_context_without_preparation_or_adoption(self):
        await self.prepare_useful(final_step=True)
        original = self.material.original
        before = self.source_rows()
        artifacts = self.rows("artifacts")["artifacts"]
        receipts = self.rows("command_receipts")["command_receipts"]
        checkpoints = await self.checkpoint_rows()
        with self.db.transaction() as tx:
            basis = self.sources.basis_for(tx, original.basis.sources.assembly_id, self.identity)
            snapshot = canonical_bytes(self.sources._bound(tx, basis))
        result = await self.successors.register(self.position)
        self.assertIsInstance(result, CompactionSuccessor)
        self.assertNotIn(result.request.request_id, (
            result.compaction.original_request.request_id, result.compaction.summary_request.request_id))
        self.assertEqual(result.request,
            replace(result.compaction.original_request, request_id=result.request.request_id))
        self.assertEqual(result.compaction.identity, self.identity)
        self.assertEqual(result.source_guard.assembly_id, result.request.request_id)
        self.assertEqual(result.input_ref, self.measured.input_ref)
        self.assertEqual(result.exposure_ref, original.exposure_ref)
        self.assertEqual(result.source_guard.sources, original.basis.sources.sources)
        pending_basis = replace(basis, sources=result.source_guard)
        self.assertEqual(result.measurement, self.measured.replacement_measurement)
        self.assertEqual((result.ready_ref, result.evaluation_ref),
                         (self.ready.ready_ref, self.measured.evaluation_ref))
        self.assertEqual(self.store.read_internal(result.original_snapshot_ref, run_id="loop"), snapshot)
        manifest = loads(self.store.read_internal(result.manifest_ref, run_id="loop"))
        assembly = loads(self.store.read_internal(result.assembly_ref, run_id="loop"))
        self.assertEqual(manifest["state"], "pending_adoption")
        self.assertEqual(manifest["request"], asdict(result.request))
        self.assertEqual(manifest["origin"]["snapshot_ref"], asdict(result.original_snapshot_ref))
        old_manifest = loads(self.store.read_internal(original.manifest_ref, run_id="loop"))
        self.assertEqual(manifest["original_units"], old_manifest["units"])
        old_bundle = loads(self.store.read_internal(original.input_ref, run_id="loop"))
        new_bundle = loads(self.store.read_internal(result.input_ref, run_id="loop"))
        self.assertEqual(canonical_bytes(assembly["bundle"]), canonical_bytes(new_bundle))
        start, end = manifest["original_message_interval"]
        self.assertEqual(canonical_bytes(new_bundle["messages"][:start]),
                         canonical_bytes(old_bundle["messages"][:start]))
        self.assertEqual(canonical_bytes(new_bundle["messages"][start + 1:]),
                         canonical_bytes(old_bundle["messages"][end:]))
        self.assertEqual({key: value for key, value in new_bundle.items() if key != "messages"},
                         {key: value for key, value in old_bundle.items() if key != "messages"})
        self.assertEqual(self.source_rows(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        with self.db.snapshot() as connection:
            created = connection.execute("SELECT id,kind,classification FROM artifacts WHERE kind IN "
                "('compaction_successor_manifest','compaction_successor_assembly')").fetchall()
            self.assertEqual({(row["kind"], row["classification"]) for row in created},
                {("compaction_successor_manifest", "restricted_raw"),
                 ("compaction_successor_assembly", "restricted_raw")})
            self.assertEqual({row["id"] for row in created},
                             {result.manifest_ref.artifact_id, result.assembly_ref.artifact_id})
            row = connection.execute("SELECT * FROM compaction_successors").fetchone()
            self.assertEqual((row["id"], row["binding_hash"]), (result.request.request_id, result.binding_sha256))
        self.assertEqual(self.rows("artifacts")["artifacts"][:len(artifacts)], artifacts)
        self.assertEqual(len(self.rows("artifacts")["artifacts"]), len(artifacts) + 2)
        self.assertEqual(self.rows("command_receipts")["command_receipts"][:len(receipts)], receipts)
        self.assertEqual(len(self.rows("command_receipts")["command_receipts"]), len(receipts) + 1)
        for statement in ("UPDATE compaction_successors SET created_at=created_at", "DELETE FROM compaction_successors"):
            with self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as tx:
                    tx.execute(statement)
                    tx.commit()
        stable = self.rows(*before, "artifacts", "command_receipts", "compaction_successors")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Pending context republished")):
            self.assertEqual(await CompactionSuccessorService(self.coordinator, self.runtime).register(self.position), result)
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_ROLE_REQUEST_MISMATCH"):
                await self.runtime.prepare_logical_model_step(self.identity, result.request)
            with self.db.transaction() as tx:
                with self.assertRaises(AdmissionDenied):
                    self.sources.source_check(tx, pending_basis, self.now)
            with self.db.transaction() as tx:
                with self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_REQUIRED"):
                    self.sources.basis_for(tx, result.request.request_id, self.identity)
            with self.db.transaction() as tx:
                self.assertEqual(self.sources.basis_for(tx, original.basis.sources.assembly_id, self.identity), basis)
        self.assertEqual(self.rows(*stable), stable)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_final_sql_fault_rolls_back_both_artifacts_row_and_receipt(self):
        await self.prepare_useful()
        before = self.rows(*self.source_rows(), "artifacts", "command_receipts", "compaction_successors")
        checkpoints = await self.checkpoint_rows()
        original = SqliteUnitOfWork.store_receipt
        reached = []

        def broken(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            if args[0] == "compaction_successor:loop":
                reached.append(tx.execute("SELECT count(*) FROM compaction_successors").fetchone()[0])
                tx.execute("SELECT * FROM missing_successor_commit_table")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=broken, autospec=True):
            with self.assertRaises(sqlite3.OperationalError):
                await self.successors.register(self.position)
        self.assertEqual(reached, [1])
        self.assert_no_successor()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_control_then_source_change_during_publication_refuses_pending_registration(self):
        await self.prepare_useful()
        tables = ("artifacts", "model_steps", "model_attempts", "model_retirements", "compaction_ready",
                  "generic_context_assemblies", "agent_context_bindings", "agent_context_snapshots")
        before = self.rows(*tables)
        checkpoints = await self.checkpoint_rows()
        publish = self.store.publish_raw
        changed = []

        def pause(run_id, content):
            record = publish(run_id, content)
            if not changed:
                changed.append("pause")
                self.scheduler.set_pause(PauseCommand("loop", 0, "successor_pause", "pause"))
            return record

        with patch.object(self.store, "publish_raw", side_effect=pause):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await self.successors.register(self.position)
        self.assertEqual(changed, ["pause"])
        self.assert_no_successor()
        self.assertEqual(self.rows(*tables), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.scheduler.set_pause(PauseCommand("loop", 1, "successor_continue", "continue"))

        def invalidate(run_id, content):
            record = publish(run_id, content)
            if changed == ["pause"]:
                changed.append("source")
                with self.db.transaction() as tx:
                    self.sources.invalidate(tx, run_id="loop", source_id="loop_trigger",
                        expected_validity_version=1, status="stale", reason="withdrawn",
                        actor="runtime", server_now=self.now)
                    tx.commit()
            return record

        with patch.object(self.store, "publish_raw", side_effect=invalidate):
            with self.assertRaises(AdmissionDenied):
                await self.successors.register(self.position)
        self.assertEqual(changed, ["pause", "source"])
        self.assert_no_successor()
        self.assertEqual(self.rows(*tables), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_cancelled_callers_retain_original_publication_worker_until_completion(self):
        await self.prepare_useful()
        before = self.source_rows()
        checkpoints = await self.checkpoint_rows()
        entered, release = Event(), Event()
        publish = self.store.publish_raw

        def blocked(run_id, content):
            if not entered.is_set():
                entered.set()
                if not release.wait(25):
                    raise AssertionError("Original successor publication was not released")
            return publish(run_id, content)

        with patch.object(self.store, "publish_raw", side_effect=blocked):
            caller = asyncio.create_task(self.successors.register(self.position))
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
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "successor_publication_busy")
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Successor publication lost its lifecycle ownership")
                self.assert_no_successor()
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
        self.assertTrue(owner.cancelled())
        self.assertEqual(len(self.rows("compaction_successors")["compaction_successors"]), 1)
        stable = self.rows(*before, "artifacts", "command_receipts", "compaction_successors")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Cancelled result republished")):
            result = await CompactionSuccessorService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(result.compaction, self.ready.request)
        self.assertEqual(self.rows(*stable), stable)
        self.assertEqual(self.source_rows(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_malformed_successor_receipt_faults_without_republication(self):
        await self.prepare_useful()
        await self.successors.register(self.position)
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_successor:loop'")
            tx.commit()
        before = self.rows(*self.source_rows(), "artifacts", "command_receipts", "compaction_successors")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Corrupt receipt republished")):
            with self.assertRaisesRegex(StorageError, "COMPACTION_SUCCESSOR_CORRUPT"):
                await self.successors.register(self.position)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_damaged_original_input_faults_before_successor_publication(self):
        await self.prepare_useful()
        self.store._path(self.material.original.input_ref.artifact_id).write_bytes(b"Damaged original task input")
        before = self.rows(*self.source_rows(), "artifacts", "command_receipts", "compaction_successors")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Damaged source was published")):
            with self.assertRaises(ArtifactIntegrityError):
                await self.successors.register(self.position)
        self.assert_no_successor()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()


class NoBenefitSuccessorTests(replacement_support._Fixture, unittest.IsolatedAsyncioTestCase):
    assert_no_successor = CompactionSuccessorTests.assert_no_successor

    async def test_original_ready_and_useful_evaluation_are_required(self):
        await self.accepted_summary()
        service = CompactionSuccessorService(self.coordinator, self.runtime)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_READY_REQUIRED"):
            await service.register(self.position)
        self.assert_no_successor()
        self.ready = await self.ready_service.register(self.position)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_REPLACEMENT_REQUIRED"):
            await service.register(self.position)
        self.assert_no_successor()
        measured = await service.replacement.evaluate(self.position)
        self.assertEqual(measured.disposition, "no_benefit")
        before = self.rows(*self.originals(), "artifacts", "command_receipts")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("No-benefit input published")):
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_REPLACEMENT_NOT_USEFUL"):
                await service.register(self.position)
        self.assert_no_successor()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()
