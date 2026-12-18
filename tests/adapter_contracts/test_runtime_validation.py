"""The same approved validation ledger workflow over both execution factories.

Only Windows executes tests. The controlled backend must preserve missing report
evidence even when its simulated process exits successfully.
"""

import asyncio
from contextlib import closing
from dataclasses import asdict
import os
import sqlite3
import threading
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.backups import materialize, verify_backup
from devflow.infrastructure.backups.materialize import BackupMaterializationError
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.infrastructure.write_barrier import WriteBarrierError
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.backup import BackupExporter
from devflow.runtime.capture import RuntimeCapture
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.failure import RunFailureService
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.ports import ExecutionError
from devflow.runtime.processes import ProcessJournal
from devflow.runtime.supervision import RunSupervisor
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.runtime.validation_records import ValidationJournal
from devflow.tools.input_manifest import ManifestCollector
from devflow.tools.validation_environment import PythonEnvironmentCollector
from devflow.tools.validation_evidence import ValidationEvidenceCollector
from tests.adapter_contracts.execution_factories import ControlledExecutionBackend
from tests.agent.test_human import compile_root
from tests.integration.test_process_validation import ValidationProcessFixture


class RuntimeValidationAssertions(ValidationProcessFixture):
    def setUp(self):
        self.setup_validation_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def new_journal(self):
        self.validation = ValidationJournal(self.scheduler, self.store)
        return self.process_journal(self.validation)

    def process_journal(self, validation):
        journal = ProcessJournal(self.scheduler, self.runs, self.catalog.metadata, self.store,
            binding=self.installed.binding, validation=validation,
            backend_factory=lambda verifier: self.execution_factory(verify_reservation=verifier))
        self.addCleanup(journal.close)
        return journal

    def durable_facts(self):
        with self.db.snapshot() as connection:
            return {table: [dict(row) for row in connection.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("validation_requests", "validation_precaptures", "validation_records",
                    "tool_calls", "tool_observations", "process_authorizations", "process_results",
                    "artifacts", "run_events", "budget_accounts", "workspace_claims", "runs")}

    def assert_nonterminal_result(self):
        self.assertEqual(self.runs.get(self.run["id"])["validation_status"], "not_run")
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT status,result_message_id FROM runs").fetchone()
            self.assertEqual(tuple(run), ("running", None))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.completed'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    async def supervised_validation(self):
        self.elapsed_ns = 0
        timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.elapsed_ns)
        timer.configure(self.identity)
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.data / "checkpoints.sqlite3"))
        coordinator = GraphCoordinator(self.scheduler,
            lambda identity: DurableGraphAdapter(compile_root(self.saver, self.human), self.saver, identity),
            human=self.human)

        def no_model(*args):
            raise AssertionError("Validation lifecycle checks must not dispatch models")

        models = ModelGateway(self.db, self.scheduler, self.store, no_model,
            source_check=no_model, checkpoint_check=no_model)
        self.activity = RunActivityService(self.scheduler, timer, coordinator=coordinator,
            models=models, tools=self.gateway)
        prepared = self.prepare_validation()
        self.gateway.plan(prepared)
        request = self.journal.stage_approval(self.human, self.display, self.identity,
            "validation", request_id="approve_validation")
        initial = {"identity": asdict(self.identity), "wait_request": asdict(request),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
        started = await coordinator.start(self.identity, "start", initial)
        preparing = await coordinator.advance(started, "prepare")
        waiting = await coordinator.advance(preparing, "enter")
        binding = waiting.waits[0].binding
        current = self.human.get(self.identity, binding)
        self.human.decide(self.identity, binding, {"decision": "approve", "approval_revision": binding.revision,
            "expected_approval_version": current["version"], "expected_run_version": self.runs.get(self.run["id"])["version"]},
            idempotency_key="decision")
        await coordinator.resume(waiting, "consume", self.human.pending_intent(self.identity, binding))
        for owner in (coordinator, models, self.gateway):
            self.assertTrue(await owner.wait_quiescent(self.identity))
        failure = RunFailureService(self.scheduler, self.store, coordinator=coordinator, models=models,
            tools=self.gateway, projection_policy=ApprovalRedactionPolicy("validation-lifecycle-v1", 1))
        supervisor = RunSupervisor(self.activity, failure, self.identity, flush_interval=0.02)
        self.addAsyncCleanup(supervisor.stop_and_drain)
        supervisor.start()
        return prepared, supervisor

    async def checkpoint_facts(self):
        facts = {}
        for table in ("checkpoints", "writes"):
            async with self.saver.conn.execute("SELECT * FROM " + table + " ORDER BY rowid") as cursor:
                facts[table] = await cursor.fetchall()
        return facts

    async def test_runtime_export_retains_validation_evidence_after_destination_failure(self):
        prepared, supervisor = await self.supervised_validation()
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assertTrue(await self.gateway.wait_quiescent(self.identity))
        row, observed = self.validation_result()
        self.assertEqual(observed["report_verified"], self.produces_report)
        documents = self.assert_document_closure(row)
        before = self.durable_facts()
        checkpoints = await self.checkpoint_facts()
        watcher = supervisor._task
        parent = self.data.parent / "validation-backups"
        parent.mkdir()
        exporter = BackupExporter(RuntimeCapture(self.activity, self.store, self.saver), parent)
        original_write = materialize._write_new
        refused = []

        def destination_failure(path, content):
            if path.name == row["result_ref"] + ".blob":
                refused.append(path)
                raise PermissionError("Test destination refuses the validation result")
            return original_write(path, content)

        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No process replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("No collector replay")):
            with patch.object(materialize, "_write_new", destination_failure):
                with self.assertRaises(BackupMaterializationError):
                    await exporter.export()
            self.assertEqual(len(refused), 1)
            pending = tuple(parent.glob("pending_*"))
            self.assertEqual(len(pending), 1)
            self.assertEqual(list(parent.glob("backup_*")), [])
            self.assertFalse((pending[0] / "manifest.json").exists())
            self.assertEqual(self.durable_facts(), before)
            self.assertEqual(await self.checkpoint_facts(), checkpoints)
            self.assertEqual(self.health.snapshot().status, "healthy")
            self.assertFalse(self.health.snapshot().maintenance_reasons)
            self.assertIs(supervisor._task, watcher)
            self.assertFalse(watcher.done())
            exported = await exporter.export()
            self.assertEqual(await exporter.wait(), exported)
            self.assertEqual(await self.gateway.execute(prepared), result)

        verified = verify_backup(exported.path)
        self.assertEqual(verified.manifest_sha256, exported.manifest_sha256)
        self.assertEqual(verified.manifest.backup_id, exported.backup_id)
        self.assertEqual(list(parent.glob("backup_*")), [exported.path])
        self.assertEqual(tuple(parent.glob("pending_*")), pending)
        entries = {entry.artifact_id: entry for entry in verified.manifest.artifacts}
        self.assertTrue(documents)
        for item in documents.values():
            reference = item["reference"]
            entry = entries[reference["artifact_id"]]
            self.assertEqual((entry.classification, entry.owner_kind, entry.owner_id),
                             ("restricted_raw", "run", self.identity.run_id))
            self.assertEqual((entry.sha256, entry.size_bytes), (reference["sha256"], reference["size_bytes"]))
            self.assertEqual((exported.path / entry.path).read_bytes(), self.artifact_bytes(reference))
        with closing(sqlite3.connect(exported.path / "business.sqlite3")) as copied:
            copied.row_factory = sqlite3.Row
            for table, rows in before.items():
                self.assertEqual([dict(value) for value in copied.execute("SELECT * FROM " + table + " ORDER BY rowid")], rows)
            self.assertEqual(copied.execute("PRAGMA foreign_key_check").fetchall(), [])
        with closing(sqlite3.connect(exported.path / "checkpoints.sqlite3")) as copied:
            for table, rows in checkpoints.items():
                self.assertEqual(copied.execute("SELECT * FROM " + table + " ORDER BY rowid").fetchall(), rows)
        boundary, = verified.manifest.runs
        self.assertEqual((boundary.run_id, boundary.status), (self.identity.run_id, "running"))
        self.assertEqual((verified.checkpoint_rows, verified.write_rows),
                         (len(checkpoints["checkpoints"]), len(checkpoints["writes"])))
        self.assertEqual(self.durable_facts(), before)
        self.assertEqual(await self.checkpoint_facts(), checkpoints)
        self.assert_nonterminal_result()
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.assertIs(supervisor._task, watcher)
        self.assertFalse(watcher.done())

    async def test_runtime_capture_waits_for_original_validation_collection(self):
        prepared, supervisor = await self.supervised_validation()
        capture = RuntimeCapture(self.activity, self.store, self.saver)
        parent = self.data.parent / "busy-validation-backups"
        parent.mkdir()
        exporter = BackupExporter(capture, parent)
        watcher = supervisor._task
        entered, release = threading.Event(), threading.Event()
        finish = ValidationEvidenceCollector.finish
        collected = []

        def held_finish(collector, capture, **facts):
            observation = facts["facts"].observation
            self.assertEqual(facts["facts"].outcome, "succeeded")
            self.assertTrue(observation.tree_stopped)
            self.assertTrue(observation.writers_drained)
            self.assertEqual(observation.active_processes, 0)
            entered.set()
            if not release.wait(20):
                raise AssertionError("Original validation worker was not released")
            result = finish(collector, capture, **facts)
            collected.append(result)
            return result

        with patch.object(ValidationEvidenceCollector, "finish", held_finish), \
             patch.object(self.journal.backend, "start", wraps=self.journal.backend.start) as start, \
             patch.object(self.journal.backend, "dispose", wraps=self.journal.backend.dispose) as dispose:
            execution = asyncio.create_task(self.gateway.execute(prepared))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 15))
                self.assertEqual(dispose.call_count, 1)
                self.assertFalse(execution.done())
                self.assertEqual(self.validation_rows("validation_records"), [])
                self.assertFalse(await self.gateway.wait_quiescent(self.identity, timeout=0))
                passive = asyncio.create_task(self.gateway.wait_quiescent(self.identity))
                await asyncio.sleep(0)
                passive.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await passive
                self.assertFalse(execution.done())
                with self.db.snapshot() as connection:
                    self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
                    self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

                async def forbidden(proof):
                    self.fail("A live postprocess worker must not enter the capture callback")

                health = self.health.snapshot()
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_TOOL_BUSY"):
                    await capture.run(forbidden)
                with patch("devflow.runtime.backup.materialize_backup", side_effect=AssertionError("No busy export copy")):
                    with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_TOOL_BUSY"):
                        await exporter.export()
                self.assertEqual(list(parent.glob("backup_*")), [])
                pending, = parent.glob("pending_*")
                self.assertEqual(list(pending.iterdir()), [pending / "artifacts"])
                self.assertEqual(list((pending / "artifacts").iterdir()), [])
                self.assertEqual(self.health.snapshot(), health)
                with self.health.lifecycle.hold_ingress() as ingress:
                    self.assertEqual(ingress.watchers, (supervisor,))
                    self.health.hold("validation-capture")
                    try:
                        with self.assertRaisesRegex(AdmissionDenied, "TOOL_RETIREMENT_UNVERIFIED"):
                            async with supervisor.hold_updates("validation-capture"):
                                self.fail("A live postprocess worker must prevent capture")
                        ingress.require_held()
                        self.assertIs(supervisor._task, watcher)
                        self.assertFalse(watcher.done())
                        self.assertFalse(execution.done())
                    finally:
                        self.health.release("validation-capture")
            finally:
                release.set()
                result = await execution
            self.assertEqual((start.call_count, dispose.call_count, len(collected)), (1, 1, 1))
        self.assertEqual(result.status, "succeeded")
        row, observed = self.validation_result()
        self.assertEqual(observed["report_verified"], self.produces_report)
        self.assert_document_closure(row)
        self.assert_nonterminal_result()
        self.assertTrue(await self.gateway.wait_quiescent(self.identity))

        self.elapsed_ns = 2_000_000_000
        captured, finish_capture = asyncio.Event(), asyncio.Event()
        frozen = {}
        proofs = []
        target = self.data.parent / "captured-checkpoints.sqlite3"

        async def collect(proof):
            proofs.append(proof)
            with self.db.snapshot() as connection:
                frozen["business"] = tuple(connection.iterdump())
            frozen["checkpoints"] = await self.checkpoint_facts()
            frozen["artifacts"] = {path.name: path.read_bytes() for path in (self.data / "artifacts").iterdir()}
            captured.set()
            await finish_capture.wait()
            proof.require_held()
            await proof.backup_checkpoints_to(target)
            proof.require_held()

        waiter = asyncio.create_task(capture.run(collect))
        try:
            await asyncio.wait_for(captured.wait(), 10)
            self.assertTrue(frozen["checkpoints"]["checkpoints"])
            health = self.health.snapshot()
            self.assertEqual(len(health.maintenance_reasons), 1)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_BUSY"):
                await capture.run(collect)
            self.elapsed_ns = 5_000_000_000
            with self.assertRaises(WriteBarrierError):
                with self.db.transaction():
                    self.fail("Cancelled passive waiter must not release the business freeze")
            with self.assertRaises(WriteBarrierError):
                self.store.publish_raw(self.identity.run_id, b"must-not-publish")
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                with self.health.lifecycle.operation():
                    self.fail("Cancelled passive waiter must not reopen ingress")
            with self.db.snapshot() as connection:
                self.assertEqual(tuple(connection.iterdump()), frozen["business"])
            self.assertEqual(await self.checkpoint_facts(), frozen["checkpoints"])
            self.assertEqual({path.name: path.read_bytes() for path in (self.data / "artifacts").iterdir()}, frozen["artifacts"])
            self.assertEqual(self.health.snapshot(), health)
            self.assertIs(supervisor._task, watcher)
            self.assertFalse(watcher.done())
        finally:
            finish_capture.set()
            await capture.wait()
            await asyncio.gather(waiter, return_exceptions=True)
        with closing(sqlite3.connect(target)) as copied:
            self.assertEqual(copied.execute("PRAGMA quick_check").fetchall(), [("ok",)])
            for table, rows in frozen["checkpoints"].items():
                self.assertEqual(copied.execute("SELECT * FROM " + table + " ORDER BY rowid").fetchall(), rows)
        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_NOT_HELD"):
            proofs[0].require_held()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0], 5)
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.assertIs(supervisor._task, watcher)
        self.assertFalse(watcher.done())
        self.assert_nonterminal_result()
        self.assertEqual(self.validation_rows("validation_records"), [row])
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No process replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("No collector replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)

    async def test_runtime_capture_preserves_unknown_disposal_after_backend_close(self):
        prepared, supervisor = await self.supervised_validation()
        capture = RuntimeCapture(self.activity, self.store, self.saver)
        parent = self.data.parent / "unknown-validation-backups"
        parent.mkdir()
        exporter = BackupExporter(capture, parent)
        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("DISPOSAL_UNVERIFIED")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        row, observed = self.validation_result()
        self.assertFalse(observed["disposed"])
        self.assertFalse(observed["report_verified"])
        self.assert_nonterminal_result()
        before = self.durable_facts()

        async def forbidden(proof):
            self.fail("Unknown disposal cannot enter the capture callback")

        for closed in (False, True):
            with self.subTest(backend_closed=closed):
                if closed:
                    self.journal.backend.close()
                self.assertFalse(await self.gateway.wait_quiescent(self.identity, timeout=0))
                health = self.health.snapshot()
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_UNSETTLED_HISTORY"):
                    await capture.run(forbidden)
                with patch("devflow.runtime.backup.materialize_backup", side_effect=AssertionError("No unknown export copy")):
                    with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_UNSETTLED_HISTORY"):
                        await exporter.export()
                self.assertEqual(list(parent.glob("backup_*")), [])
                pending = list(parent.glob("pending_*"))
                self.assertEqual(len(pending), 2 if closed else 1)
                for stage in pending:
                    self.assertEqual(list(stage.iterdir()), [stage / "artifacts"])
                    self.assertEqual(list((stage / "artifacts").iterdir()), [])
                self.assertEqual(self.health.snapshot(), health)
                with self.health.lifecycle.hold_ingress() as ingress:
                    self.health.hold("unknown-validation-capture")
                    try:
                        with self.assertRaisesRegex(AdmissionDenied, "TOOL_RETIREMENT_UNVERIFIED"):
                            async with supervisor.hold_updates("unknown-validation-capture"):
                                self.fail("Unknown disposal cannot become a frozen execution boundary")
                        ingress.require_held()
                    finally:
                        self.health.release("unknown-validation-capture")
                self.assertEqual(self.durable_facts(), before)
                self.assertEqual(self.validation_rows("validation_records"), [row])
                self.assertFalse(supervisor._task.done())

    async def test_original_approval_capture_and_evidence_survive_result_replay(self):
        request = self.validation_request()
        prepared = self.prepare_validation(request)
        await self.approve(prepared)
        original = self.original_request()
        start = self.journal.backend.start
        starts = []

        def verified_start(spec, reservation):
            capture = self.validation_rows("validation_precaptures")
            self.assertEqual(len(capture), 1)
            self.assertEqual(capture[0]["reservation_id"], reservation.reservation_id)
            self.assertEqual(capture[0]["request_hash"], self.validation_rows("validation_requests")[0]["request_hash"])
            self.assertEqual(spec.argv[0], original["arguments"]["command"]["executable"])
            self.assertEqual(spec.argv[1:], tuple(original["arguments"]["command"]["argv"]))
            self.assertEqual(spec.argv[spec.argv.index("--nonce") + 1], original["report"]["nonce"])
            starts.append(spec)
            return start(spec, reservation)

        with patch.object(self.journal.backend, "start", verified_start):
            result = await self.gateway.execute(prepared)
        self.assertEqual(len(starts), 1)
        self.assertEqual(result.status, "succeeded")
        row, observed = self.validation_result()
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertTrue(observed["disposed"])
        self.assertEqual(observed["report_verified"], self.produces_report)
        documents = self.assert_document_closure(row)
        if self.produces_report:
            self.assertEqual(observed["counts"]["tests"], 1)
            self.assertEqual(self.artifact_bytes(documents["report"]["reference"]),
                (self.repo / original["report"]["path"]).read_bytes())
            self.assertIn("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT", observed["uncertainty_reasons"])
        else:
            self.assertIsNone(observed["counts"])
            self.assertIn("REPORT_MISSING", observed["uncertainty_reasons"])
            self.assertNotIn("report", documents)
        self.assert_nonterminal_result()
        persisted = self.durable_facts()
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No execution replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("No evidence replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
            self.assertEqual(await self.gateway.retry_validation_settlement(self.identity, "validation"), result)
        self.assertEqual(self.durable_facts(), persisted)

    async def test_unknown_disposal_never_reads_report_or_becomes_acceptance(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        report_file = ValidationEvidenceCollector._report_file
        reads = []

        def track_report(collector, path):
            reads.append(path)
            return report_file(collector, path)

        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("DISPOSAL_UNVERIFIED")), \
             patch.object(ValidationEvidenceCollector, "_report_file", track_report):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(reads, [self.original_request()["report"]["path"]])
        row, observed = self.validation_result()
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertTrue(observed["physical"]["observation"]["tree_stopped"])
        self.assertTrue(observed["physical"]["observation"]["writers_drained"])
        self.assertFalse(observed["disposed"])
        self.assertFalse(observed["report_verified"])
        self.assertIsNone(observed["counts"])
        self.assertIn("REPORT_NOT_READ_WHILE_WRITERS_UNVERIFIED", observed["uncertainty_reasons"])
        self.assertNotIn("report", self.assert_document_closure(row))
        self.assert_nonterminal_result()
        persisted = self.durable_facts()
        self.journal.backend.close()
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("Unknown cannot execute again")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual(self.durable_facts(), persisted)

    async def test_rollback_keeps_original_candidate_and_refuses_new_owner(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        finish = ValidationEvidenceCollector.finish
        settle = self.validation.settle_in
        candidates = []

        def finished(collector, *args, **kwargs):
            value = finish(collector, *args, **kwargs)
            candidates.append(value.document.content)
            return value

        def rollback(tx, doc, *, adopted):
            settle(tx, doc, adopted=adopted)
            self.assertEqual(tx.execute("SELECT count(*) FROM validation_records").fetchone()[0], 1)
            self.assertEqual(tx.execute("SELECT count(*) FROM process_results").fetchone()[0], 1)
            raise sqlite3.OperationalError("Injected result transaction failure")

        with patch.object(ValidationEvidenceCollector, "finish", finished), \
             patch.object(self.validation, "settle_in", rollback):
            with self.assertRaises(sqlite3.DatabaseError):
                await self.gateway.execute(prepared)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(self.validation_rows("validation_records"), [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        fresh = self.process_journal(ValidationJournal(self.scheduler, self.store))
        gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=fresh)
        with self.assertRaisesRegex(AdmissionDenied, "VALIDATION_OWNER_REQUIRED"):
            await gateway.retry_validation_settlement(self.identity, "validation")
        # Workspace changes after collection must not replace the retained sample.
        self.write_test("self.fail('changed after original collection')")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No process replay")), \
             patch.object(ValidationEvidenceCollector, "finish", side_effect=AssertionError("No collector replay")), \
             patch.object(ManifestCollector, "capture", side_effect=AssertionError("No input resampling")), \
             patch.object(PythonEnvironmentCollector, "capture_current", side_effect=AssertionError("No environment resampling")):
            result = await self.gateway.retry_validation_settlement(self.identity, "validation")
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)
        row, observed = self.validation_result()
        self.assertEqual(observed["report_verified"], self.produces_report)
        documents = self.assert_document_closure(row)
        self.assertEqual(self.artifact_bytes(documents["evidence"]["reference"]), candidates[0])
        self.assert_nonterminal_result()
        persisted = self.durable_facts()
        self.assertEqual(await self.gateway.retry_validation_settlement(self.identity, "validation"), result)
        self.assertEqual(self.durable_facts(), persisted)


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace and validation capture required")
class ControlledRuntimeValidationTests(RuntimeValidationAssertions, unittest.IsolatedAsyncioTestCase):
    execution_factory = staticmethod(ControlledExecutionBackend)
    produces_report = False


@unittest.skipUnless(os.name == "nt", "Actual Windows Job and validation capture required")
class WindowsRuntimeValidationTests(RuntimeValidationAssertions, unittest.IsolatedAsyncioTestCase):
    execution_factory = staticmethod(WindowsExecutionBackend)
    produces_report = True


if __name__ == "__main__":
    unittest.main()
