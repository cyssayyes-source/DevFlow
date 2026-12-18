"""Original accepted exchange publication, without successor or adoption."""

import asyncio
from dataclasses import asdict
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_ready import CompactionReadyService, ReadyCompaction
from devflow.runtime.models import ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.agent.state.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.runtime import test_compaction_execution as execution_support
from tests.runtime import test_logical_preparation as logical_support
from tests.runtime import test_stopped_compaction as source_support


_ORIGINAL_TABLES = (
    "runs", "workspace_claims", "model_steps", "model_attempts", "model_retirements", "budget_accounts",
    "run_events", "agent_role_requests", "role_candidates", "graph_segments", "generic_context_assemblies",
    "compaction_contexts", "compaction_model_requests", "agent_loop_events", "agent_decisions",
)


class CompactionReadyTests(source_support._StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    graph_version = COMPACTION_GRAPH_VERSION
    state_schema_version = COMPACTION_STATE_VERSION
    gateway_protocol = ModelProtocol.ATTEMPT_V1
    adapter_version = "langchain_attempt_v1"
    driver_factory = execution_support.CompactionExecutionTests.driver_factory
    asyncSetUp = execution_support.CompactionExecutionTests.asyncSetUp
    at_child = execution_support.CompactionExecutionTests.at_child
    logical_receipt = execution_support.CompactionExecutionTests.logical_receipt
    accounting = execution_support.CompactionExecutionTests.accounting
    drain_gateway = execution_support.CompactionExecutionTests.drain_gateway
    rebuild_runtime = execution_support.CompactionExecutionTests.rebuild_runtime
    compaction_checkpoint = execution_support.CompactionExecutionTests.compaction_checkpoint
    retry_checkpoint = execution_support.CompactionExecutionTests.retry_checkpoint
    resolve_model_retry = execution_support.CompactionExecutionTests.resolve_model_retry
    prepare_summary = execution_support.CompactionExecutionTests.prepare_summary
    http_transport = execution_support.CompactionExecutionTests.http_transport
    response = execution_support.CompactionExecutionTests.response
    to_summary_result = execution_support.CompactionExecutionTests.to_summary_result
    attempt = execution_support.CompactionExecutionTests.attempt

    async def register_request(self):
        before = self.rows("model_steps")
        original, units = await self.original_units()
        request = await self.preparation.prepare_request(self.position, unit_ids=units)
        self.assertIsInstance(request, CompactionRequest)
        self.assertEqual(self.rows(*before), before)
        return original, request

    async def accepted_summary(self, *, final_step=False):
        if final_step:
            previous = logical_support.LogicalPreparationTests.role_request(self, "original_previous_step")
            await self.runtime.prepare_logical_model_step(self.identity, previous)
        request = await self.prepare_summary()
        await self.to_summary_result()
        self.assertEqual(self.position.next_nodes, ("compaction_ready",))
        self.assertEqual(self.attempt()["status"], "completed")
        self.ready_service = CompactionReadyService(self.coordinator, self.runtime)
        return request

    async def checkpoint_rows(self):
        result = {}
        for table in ("checkpoints", "writes"):
            async with self.saver.conn.execute(f"SELECT rowid,* FROM {table} ORDER BY rowid") as cursor:
                result[table] = await cursor.fetchall()
        return result

    def assert_no_ready(self):
        self.assertEqual(self.rows("compaction_ready")["compaction_ready"], [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts "
                "WHERE scope='compaction_ready:loop'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM artifacts WHERE kind IN "
                "('compaction_candidate','compaction_history','compaction_ready_evidence')").fetchone()[0], 0)

    def assert_original_send(self):
        self.assertEqual((len(self.requests), len(self.credential_reads), [item.closes for item in self.transports]),
                         (1, 1, [1]))
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])

    async def test_final_admitted_step_registers_three_original_artifacts_and_replays_without_publication(self):
        request = await self.accepted_summary(final_step=True)
        self.assertEqual((self.logical_receipt(request).ordinal, self.logical_receipt(request).max_loops), (2, 2))
        before = self.rows(*_ORIGINAL_TABLES)
        before_artifacts = self.rows("artifacts")["artifacts"]
        before_receipts = self.rows("command_receipts")["command_receipts"]
        checkpoints = await self.checkpoint_rows()
        ready = await self.ready_service.register(self.position)
        self.assertIsInstance(ready, ReadyCompaction)
        self.assertEqual((ready.request, ready.preparation), (request, self.logical_receipt(request)))
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        artifacts = self.rows("artifacts")["artifacts"]
        self.assertEqual(artifacts[:len(before_artifacts)], before_artifacts)
        self.assertEqual(len(artifacts) - len(before_artifacts), 3)
        receipts = self.rows("command_receipts")["command_receipts"]
        self.assertEqual(receipts[:len(before_receipts)], before_receipts)
        self.assertEqual(len(receipts) - len(before_receipts), 1)
        refs = (ready.candidate_ref, ready.history_ref, ready.evidence_ref)
        with self.db.snapshot() as connection:
            records = connection.execute("SELECT id,kind,classification FROM artifacts WHERE id IN (?,?,?)",
                                         tuple(item.artifact_id for item in refs)).fetchall()
            self.assertEqual({row["kind"] for row in records},
                             {"compaction_candidate", "compaction_history", "compaction_ready_evidence"})
            self.assertEqual({row["classification"] for row in records}, {"restricted_raw"})
            row = connection.execute("SELECT * FROM compaction_ready").fetchone()
            self.assertEqual(row["binding_hash"], ready.binding_sha256)
            binding = loads(row["binding"])
            self.assertEqual(binding["replacement_evaluation"], "pending")
            self.assertEqual(binding["candidate_ref"], asdict(ready.candidate_ref))
        evidence = loads(self.store.read_internal(ready.evidence_ref, run_id="loop"))
        self.assertFalse(evidence["adopted"])
        self.assertEqual(evidence["replacement_evaluation"], "pending")
        self.assertEqual(evidence["proof"]["request"], asdict(request))
        for statement in ("UPDATE compaction_ready SET created_at=created_at", "DELETE FROM compaction_ready"):
            with self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as tx:
                    tx.execute(statement)
                    tx.commit()
        stable = self.rows(*_ORIGINAL_TABLES, "artifacts", "command_receipts", "compaction_ready")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("republished ready")):
            self.assertEqual(await CompactionReadyService(self.coordinator, self.runtime).register(self.position), ready)
        self.assertEqual(self.rows(*stable), stable)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assert_original_send()

    async def test_committed_ready_survives_lost_reply_and_reentry(self):
        await self.accepted_summary()
        register = self.ready_service._register
        committed = []

        class LostReply(RuntimeError):
            pass

        def lose_reply(proof):
            ready = register(proof)
            committed.append(ready)
            raise LostReply("Fixture lost the committed nonsecret result")

        with patch.object(self.ready_service, "_register", side_effect=lose_reply):
            with self.assertRaises(LostReply):
                await self.ready_service.register(self.position)
        self.assertEqual(len(committed), 1)
        before = self.rows(*_ORIGINAL_TABLES, "artifacts", "command_receipts", "compaction_ready")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("lost reply republished ready")):
            actual = await CompactionReadyService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(actual, committed[0])
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_final_sql_fault_rolls_back_artifacts_ready_and_receipt(self):
        await self.accepted_summary()
        before = self.rows(*_ORIGINAL_TABLES, "artifacts", "command_receipts", "compaction_ready")
        original = SqliteUnitOfWork.store_receipt
        reached = []

        def broken(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            if args[0] == "compaction_ready:loop":
                reached.append(tx.execute("SELECT count(*) FROM compaction_ready").fetchone()[0])
                tx.execute("SELECT * FROM missing_final_compaction_ready")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", broken):
            with self.assertRaises(sqlite3.OperationalError):
                await self.ready_service.register(self.position)
        self.assertEqual(reached, [1])
        self.assertEqual(self.rows(*before), before)
        self.assert_no_ready()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def publication_control(self, control):
        await self.accepted_summary()
        before = self.rows("artifacts", "compaction_ready", "model_steps", "model_attempts", "model_retirements")
        publish = self.store.publish_raw
        entered = []

        def changed(run_id, content):
            publication = publish(run_id, content)
            if not entered:
                entered.append(True)
                control()
            return publication

        with patch.object(self.store, "publish_raw", side_effect=changed):
            with self.assertRaises(AdmissionDenied):
                await self.ready_service.register(self.position)
        self.assertEqual(entered, [True])
        self.assertEqual(self.rows(*before), before)
        self.assert_no_ready()
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_pause_between_publication_and_commit_refuses_ready(self):
        await self.publication_control(lambda: self.scheduler.set_pause(
            PauseCommand("loop", 0, "ready_publication_pause", "pause")))

    async def test_guidance_between_publication_and_commit_refuses_ready(self):
        await self.publication_control(lambda: self.runtime.inputs.guidance("loop",
            {"kind": "guidance", "text": "Changed original requirement"}, idempotency_key="ready_publication_guidance"))

    async def test_original_owner_stop_between_publication_and_commit_refuses_ready(self):
        await self.publication_control(lambda: self.coordinator.signal_stop(self.identity))

    async def test_source_invalidation_between_publication_and_commit_refuses_ready(self):
        def invalidate():
            with self.db.transaction() as tx:
                self.sources.invalidate(tx, run_id=self.identity.run_id, source_id=self.history_ids[0],
                    expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
                tx.commit()

        await self.publication_control(invalidate)

    async def test_passive_and_read_owner_cancel_join_original_publication_worker(self):
        await self.accepted_summary()
        entered, release = Event(), Event()
        publish = self.store.publish_raw

        def blocked(run_id, content):
            if not entered.is_set():
                entered.set()
                if not release.wait(20):
                    raise AssertionError("Original ready publication was not released")
            return publish(run_id, content)

        with patch.object(self.store, "publish_raw", side_effect=blocked):
            caller = asyncio.create_task(self.ready_service.register(self.position))
            owner = None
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
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "ready_publication_busy")
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Publication worker lost its original lifecycle ownership")
                self.assert_no_ready()
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
            self.assertTrue(owner.cancelled())
        self.assertEqual(len(self.rows("compaction_ready")["compaction_ready"]), 1)
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("cancelled reply republished ready")):
            ready = await CompactionReadyService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(ready.preparation.ordinal, 1)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_damaged_ready_receipt_seals_original_owner(self):
        await self.accepted_summary()
        ready = await self.ready_service.register(self.position)
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_ready:loop'")
            tx.commit()
        before = self.rows(*_ORIGINAL_TABLES, "artifacts", "command_receipts", "compaction_ready")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("corrupt receipt republished ready")):
            with self.assertRaisesRegex(StorageError, "COMPACTION_READY_CORRUPT"):
                await self.ready_service.register(self.position)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertEqual(ready.preparation.ordinal, 1)
        self.assert_original_send()

    async def test_damaged_published_artifact_seals_original_owner_without_republication(self):
        await self.accepted_summary()
        ready = await self.ready_service.register(self.position)
        self.store._path(ready.history_ref.artifact_id).write_bytes(b"corrupt original ready history")
        before = self.rows(*_ORIGINAL_TABLES, "artifacts", "command_receipts", "compaction_ready")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("corrupt artifact republished ready")):
            with self.assertRaises(ArtifactIntegrityError):
                await self.ready_service.register(self.position)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()
