"""Real approved foreground processes and Windows tree disposal over both stores."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from tests.support.conversations import conversation_service
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.health import HealthGate
from devflow.runtime.human import HumanWaitService
from devflow.runtime.native_process_catalog import NativeProcessCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactError, ArtifactRef
from devflow.application.common.credentials import ProviderBinding
from devflow.application.tool_execution.ports import ExecutionError
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.processes import ProcessJournal
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.agent.test_human import compile_root


NOW = "2026-12-06T00:00:00Z"


class ProcessFixture:
    def setup_process(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.data, self.repo = root / "data", root / "repo"
        self.data.mkdir()
        self.repo.mkdir()
        self.lease = DataDirectoryLease(self.data).__enter__()
        self.addCleanup(self.lease.close)
        self.db = SqliteDatabase(self.data / "business.sqlite3")
        self.db.initialize()
        (self.data / "artifacts").mkdir()
        self.artifacts = SqliteArtifactRegistry(self.db)
        self.store = LocalArtifactStore(self.data / "artifacts", self.artifacts,
            catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        self.catalog = NativeProcessCatalog(self.db, self.store)
        self.installed = self.catalog.install(created_at=NOW)
        self.tool = self.installed.tool
        with self.db.transaction() as tx:
            self.catalog.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled",
                evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        observe = lambda path: WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="workspace", root=str(self.repo))
        session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="session")
        provider = ProviderBinding("provider", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "credential")
        SqliteProviderConfigurations(self.db).register(provider, expected_version=None)
        self.runs = RunService(self.db, self.catalog.metadata, observe_root=observe, process_tools=(self.tool,))
        request = {"text": "Run an approved command", "execution_mode": "controlled_local", "model": {
            "provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60, "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared = self.runs.prepare(session["id"], request, binding=provider, catalog=self.installed.snapshot,
            graph_version="process-human-v2", state_schema_version=2, capabilities=frozenset({"process_execute"}))
        self.run = self.runs.create(session["id"], request, idempotency_key="create", prepared=prepared)
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id="worker")
        self.identity = self.scheduler.schedule(self.run["id"])
        self.source = self.store.publish_raw(self.run["id"], b'{"fixed_plan":"execute approved command"}')
        with self.db.transaction() as tx:
            self.artifacts.register(tx, self.source, kind="fixed_plan", created_at=NOW)
            tx.commit()
        self.journal = self.new_journal()
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal)
        self.human = HumanWaitService(self.scheduler, self.store)
        self.display = ApprovalDisplayService(self.db, self.store, self.store,
            policy=ApprovalRedactionPolicy("process-test-v1", 1))

    def new_journal(self):
        journal = ProcessJournal(self.scheduler, self.runs, self.catalog.metadata, self.store,
            binding=self.installed.binding,
            backend_factory=lambda verifier: WindowsExecutionBackend(verify_reservation=verifier))
        self.addCleanup(journal.close)
        return journal

    def arguments(self, program="print('verified')", *, timeout=5, maximum=4096):
        return {"command": {"mode": "direct", "executable": sys.executable, "argv": ["-I", "-c", program]},
            "cwd": ".", "timeout_seconds": timeout, "max_output_bytes": maximum}

    def prepare(self, arguments=None, *, call_id="process"):
        return self.gateway.prepare(self.identity, call_id, self.tool, arguments or self.arguments(),
            based_input_seq=0, context_revision=0, source_ref=asdict(self.source.reference))

    async def approve(self, prepared, *, consume=True, decision="approve"):
        self.gateway.plan(prepared)
        doc = self.gateway._document(prepared)
        request = self.journal.stage_approval(self.human, self.display, self.identity, doc["request"]["call_id"], request_id="approve_process")
        async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
            coordinator = GraphCoordinator(self.scheduler,
                lambda identity: DurableGraphAdapter(compile_root(saver, self.human), saver, identity), human=self.human)
            initial = {"identity": asdict(self.identity), "wait_request": asdict(request),
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
            started = await coordinator.start(self.identity, "start", initial)
            preparing = await coordinator.advance(started, "prepare")
            waiting = await coordinator.advance(preparing, "enter")
            binding = waiting.waits[0].binding
            current = self.human.get(self.identity, binding)
            self.human.decide(self.identity, binding, {"decision": decision, "approval_revision": binding.revision,
                "expected_approval_version": current["version"], "expected_run_version": self.runs.get(self.run["id"])["version"]},
                idempotency_key="decision")
            if consume:
                await coordinator.resume(waiting, "consume", self.human.pending_intent(self.identity, binding))


@unittest.skipUnless(os.name == "nt", "Real Windows supervised processes required")
class ProcessGatewayTests(ProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_rejected_initial_plan_releases_only_unpublished_preparation(self):
        def denied(tx, doc, reserved):
            raise AdmissionDenied("SOURCE_REVOKED")

        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal, call_check=denied)
        for entry in ("plan", "execute"):
            with self.subTest(entry=entry):
                prepared = self.prepare(call_id=entry)
                self.assertEqual(len(self.journal._prepared), 1)
                with patch.object(self.journal.backend, "start", side_effect=AssertionError("no start")):
                    with self.assertRaisesRegex(AdmissionDenied, "SOURCE_REVOKED"):
                        if entry == "plan":
                            self.gateway.plan(prepared)
                        else:
                            await self.gateway.execute(prepared)
                self.assertEqual((self.journal._prepared, self.journal.backend._workspaces), ({}, {}))
                with self.db.snapshot() as connection:
                    self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
                with self.assertRaisesRegex(AdmissionDenied, "PROCESS_PREPARATION_UNAVAILABLE"):
                    self.gateway.plan(prepared)

    async def test_conflicting_preparations_release_losers_and_keep_durable_owner(self):
        winner, plan_loser, execute_loser = (self.prepare() for _ in range(3))
        reference = self.gateway._document(winner)["process_manifest"]["workspace"]["execution_workspace_ref"]
        self.gateway.plan(winner)
        with self.assertRaises(IdempotencyConflict):
            self.gateway.plan(plan_loser)
        with self.assertRaises(IdempotencyConflict):
            await self.gateway.execute(execute_loser)
        self.assertEqual(set(self.journal._prepared), {reference})
        self.assertEqual(set(self.journal.backend._workspaces), {reference})
        with patch.object(self.journal.backend, "dispose", side_effect=AssertionError("keep durable owner")):
            self.journal.discard_unpublished(self.gateway._document(winner))
            self.gateway.plan(winner)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM process_plans").fetchone()[0], 1)

    async def test_plan_adoption_serializes_cleanup_for_same_preparation(self):
        prepared = self.prepare()
        entered, release = threading.Event(), threading.Event()
        original = self.journal.register_plan

        def registering(tx, doc):
            original(tx, doc)
            entered.set()
            if not release.wait(5):
                raise AssertionError("test did not release plan commit")

        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(self.journal, "register_plan", registering):
            plan = pool.submit(self.gateway.plan, prepared)
            self.assertTrue(entered.wait(5))
            cleanup = pool.submit(self.journal.discard_unpublished, self.gateway._document(prepared))
            release.set()
            result = plan.result(10)
            cleanup.result(10)
        self.assertEqual(len(self.journal._prepared), 1)
        self.assertEqual(len(self.journal.backend._workspaces), 1)
        self.assertEqual(self.gateway.plan(prepared), result)

    async def test_cleanup_storage_uncertainty_keeps_preparation(self):
        prepared = self.prepare()
        with patch.object(self.db, "snapshot", side_effect=sqlite3.OperationalError("unavailable")), \
             patch.object(self.journal.backend, "dispose", side_effect=AssertionError("no unregistered proof")):
            with self.assertRaises(sqlite3.OperationalError):
                self.journal.discard_unpublished(self.gateway._document(prepared))
        self.assertEqual(len(self.journal._prepared), 1)
        self.assertEqual(len(self.journal.backend._workspaces), 1)

    async def test_active_preplan_duplicate_preserves_owner_and_releases_other_preparation(self):
        winner, loser = self.prepare(), self.prepare()
        reference = self.gateway._document(winner)["process_manifest"]["workspace"]["execution_workspace_ref"]
        entered, release = asyncio.Event(), asyncio.Event()
        original = self.gateway._execute

        async def delayed(doc, stop):
            entered.set()
            await release.wait()
            return await original(doc, stop)

        with patch.object(self.gateway, "_execute", delayed), \
             patch.object(self.journal.backend, "start", side_effect=AssertionError("no approval")):
            task = asyncio.create_task(self.gateway.execute(winner))
            await entered.wait()
            try:
                with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
                    await self.gateway.execute(winner)
                self.assertEqual(len(self.journal._prepared), 2)
                with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
                    await self.gateway.execute(loser)
                self.assertEqual(set(self.journal._prepared), {reference})
            finally:
                release.set()
                result = await task
        self.assertEqual(result.result["kind"], "not_started")
        self.assertEqual(self.journal._prepared, {})

    async def test_plan_rollback_releases_unpublished_preparation(self):
        prepared = self.prepare()
        with self.db.transaction() as tx:
            tx.execute("CREATE TRIGGER reject_process_plan BEFORE INSERT ON process_plans "
                       "BEGIN SELECT RAISE(ABORT,'injected'); END")
            tx.commit()
        with self.assertRaises(sqlite3.DatabaseError):
            self.gateway.plan(prepared)
        self.assertEqual((self.journal._prepared, self.journal.backend._workspaces), ({}, {}))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    async def test_real_approval_spec_reservation_stop_and_restart_reuse(self):
        arguments = self.arguments("open('marker', 'a').write('once'); print('verified')")
        prepared = self.prepare(arguments)
        self.assertFalse((self.repo / "marker").exists())
        await self.approve(prepared)
        original = self.journal.backend.start

        def start(spec, reservation):
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
                self.assertEqual(connection.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT spec_digest FROM process_plans").fetchone()[0], reservation.spec_digest)
            with self.db.transaction() as tx:
                tx.execute("SELECT 1")
                tx.commit()
            return original(spec, reservation)

        with patch.object(self.journal.backend, "start", start):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        self.assertEqual((self.repo / "marker").read_text(), "once")
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM process_results").fetchone()
            self.assertEqual(row["disposed"], 1)
            observation = loads(row["observation"])
            self.assertTrue(observation["tree_stopped"])
            self.assertTrue(observation["writers_drained"])
            self.assertEqual(observation["active_processes"], 0)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        stdout = self.artifacts.get_artifact(row["stdout_ref"])
        self.assertEqual(self.store.read_internal(stdout.reference, run_id=self.run["id"]), b"verified\r\n")
        self.journal = self.new_journal()
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store, bindings=(), process=self.journal)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no replay")):
            self.assertEqual(await self.gateway.execute(self.prepare(arguments)), result)
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")

    async def test_unconsumed_approval_never_starts(self):
        prepared = self.prepare(self.arguments("open('marker','w').write('bad')"))
        await self.approve(prepared, consume=False)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no start")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        self.assertFalse((self.repo / "marker").exists())

    async def test_consumed_denial_never_starts(self):
        prepared = self.prepare(self.arguments("open('marker','w').write('bad')"))
        await self.approve(prepared, decision="deny")
        with self.assertRaisesRegex(AdmissionDenied, "PROCESS_NOT_STARTED_UNVERIFIED"):
            self.journal.release_unstarted(self.identity, "process")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no start")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        self.assertFalse((self.repo / "marker").exists())
        self.assertEqual(self.journal._prepared, {})
        with patch.object(self.journal.backend, "dispose", side_effect=AssertionError("already disposed")):
            self.journal.release_unstarted(self.identity, "process")
            self.journal.release_unstarted(self.identity, "process")

    async def test_rebuilt_journal_does_not_recreate_an_approved_execution_workspace(self):
        arguments = self.arguments("open('marker','w').write('bad')")
        prepared = self.prepare(arguments)
        await self.approve(prepared)
        self.journal.close()
        self.journal = self.new_journal()
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal)
        with patch.object(self.journal.backend, "prepare", side_effect=AssertionError("no new environment")), \
             patch.object(self.journal.backend, "start", side_effect=AssertionError("no start")):
            result = await self.gateway.execute(self.prepare(arguments))
        self.assertEqual(result.result["reason_code"], "PROCESS_PREPARATION_UNAVAILABLE")
        self.assertFalse((self.repo / "marker").exists())

    async def test_timeout_stops_child_tree_and_persists_bounded_output(self):
        program = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(60)']); print('ready',flush=True); time.sleep(60)"
        prepared = self.prepare(self.arguments(program, timeout=1))
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "failed")
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM process_results").fetchone()
        observation = loads(row["observation"])
        self.assertTrue(observation["tree_stopped"] and observation["writers_drained"])
        self.assertEqual((observation["active_processes"], row["disposed"]), (0, 1))

    async def test_output_limit_is_bounded_and_marked_truncated(self):
        prepared = self.prepare(self.arguments("import sys; sys.stdout.write('x'*2000000)", maximum=128))
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assertTrue(result.result["truncated"])
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM process_results").fetchone()
        self.assertLessEqual(self.artifacts.get_artifact(row["stdout_ref"]).reference.size_bytes +
            self.artifacts.get_artifact(row["stderr_ref"]).reference.size_bytes, 128)

    async def test_cancel_drains_owned_child_before_return(self):
        prepared = self.prepare(self.arguments("import time; open('started','w').write('yes'); time.sleep(60)", timeout=30))
        await self.approve(prepared)
        task = asyncio.create_task(self.gateway.execute(prepared))
        async with asyncio.timeout(10):
            while not (self.repo / "started").exists():
                await asyncio.sleep(0.02)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(await self.gateway.drain())
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM process_results").fetchone()
        self.assertEqual((row["outcome"], row["disposed"]), ("cancelled", 1))

    async def test_unknown_retains_slot_and_cannot_replay(self):
        prepared = self.prepare()
        await self.approve(prepared)
        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("EXECUTION_NOT_DRAINED")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        with patch.object(self.journal.backend, "dispose", side_effect=AssertionError("keep unknown owner")):
            self.journal.discard_unpublished(self.gateway._document(prepared))
        with self.assertRaisesRegex(AdmissionDenied, "PROCESS_NOT_STARTED_UNVERIFIED"):
            self.journal.release_unstarted(self.identity, "process")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE status='unknown'").fetchone()[0], 1)

    async def test_artifact_failure_after_process_never_replays(self):
        prepared = self.prepare(self.arguments("open('marker','w').write('once')"))
        await self.approve(prepared)
        original = self.store.publish_raw

        def fail_output(run_id, content):
            if content == b"":
                raise ArtifactError("injected stdout write failure")
            return original(run_id, content)

        with patch.object(self.store, "publish_raw", fail_output):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual((self.repo / "marker").read_text(), "once")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)

    async def test_settlement_failure_retains_started_and_refuses_replay(self):
        prepared = self.prepare(self.arguments("open('marker','w').write('once')"))
        await self.approve(prepared)
        with self.db.transaction() as tx:
            tx.execute("CREATE TRIGGER injected_process_failure BEFORE INSERT ON process_results BEGIN SELECT RAISE(ABORT,'injected'); END")
            tx.commit()
        with self.assertRaises(sqlite3.DatabaseError):
            await self.gateway.execute(prepared)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual((self.repo / "marker").read_text(), "once")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no replay")):
            with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
                await self.gateway.execute(prepared)

    async def test_source_changed_after_execution_settles_without_adoption(self):
        revoked = False

        def current(tx, doc, reserved):
            if revoked:
                raise AdmissionDenied("SOURCE_REVOKED")

        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal, call_check=current)
        prepared = self.prepare()
        await self.approve(prepared)
        original = self.journal.backend.dispose

        def dispose(reference):
            nonlocal revoked
            original(reference)
            revoked = True

        with patch.object(self.journal.backend, "dispose", dispose):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.adopted), ("succeeded", False))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT disposed FROM process_results").fetchone()[0], 1)

    async def test_backend_checks_source_again_before_resuming_process(self):
        revoked = False

        def current(tx, doc, reserved):
            if revoked:
                raise AdmissionDenied("SOURCE_REVOKED")

        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal, call_check=current)
        prepared = self.prepare(self.arguments("open('marker','w').write('bad')"))
        await self.approve(prepared)
        original = self.journal.backend.start

        def start(spec, reservation):
            nonlocal revoked
            revoked = True
            return original(spec, reservation)

        with patch.object(self.journal.backend, "start", start):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertFalse((self.repo / "marker").exists())


if __name__ == "__main__":
    unittest.main()
