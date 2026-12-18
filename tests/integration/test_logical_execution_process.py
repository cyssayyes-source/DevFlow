"""Original logical Owner, approved Windows Job and retained backend close."""

import asyncio
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.validation import loads
from tests.support.conversations import conversation_service
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.runtime.models import ModelProtocol
from devflow.runtime.native_process_catalog import NativeProcessCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.tool_execution.ports import ExecutionError
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunService
from devflow.runtime.tools import NativeReadBinding
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.integration import test_logical_execution_owner as logical
from tests.integration import test_logical_execution_patch as patch_consumer
from tests.models.generic_fixtures import tool_response
from tests.runtime.support import RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses the original Windows Job and execution owner")
class LogicalExecutionProcessTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id, native_read, streaming, question_before_plan = "openai", False, False, False
    create_run = logical.LogicalExecutionOwnerTests.create_run
    build = logical.LogicalExecutionOwnerTests.build
    rows = logical.LogicalExecutionOwnerTests.rows
    durable = logical.LogicalExecutionOwnerTests.durable
    secret = logical.LogicalExecutionOwnerTests.secret
    wire_response = logical.LogicalExecutionOwnerTests.wire_response
    transport = logical.LogicalExecutionOwnerTests.transport
    accounting = logical.LogicalExecutionOwnerTests.accounting
    assert_unstarted = logical.LogicalExecutionOwnerTests.assert_unstarted
    until = patch_consumer.LogicalExecutionPatchTests.until

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        await logical.LogicalExecutionOwnerTests.asyncSetUp(self)
        self.repo = Path(directory.name)
        self.catalog_manager = NativeProcessCatalog(self.db, self.store)
        installed = self.catalog_manager.install(created_at=self.now.isoformat())
        self.process_binding, self.catalog, self.bindings = installed.binding, installed.snapshot, ()
        with self.db.transaction() as tx:
            self.catalog_manager.metadata.set_availability(tx, installed.tool, expected_revision=1,
                status="enabled", evidence_ref=self.catalog["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        self.observe = lambda value: WorkspaceRoot(str(Path(value).absolute()), WindowsWorkspace(value).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=self.observe).create(name="Process", root=str(self.repo))
        session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="Original process")
        self.runs = RunService(self.db, self.catalog_manager.metadata, observe_root=self.observe,
            health=self.health, process_tools=(installed.tool,))
        document = self.profiled.document()
        document.update(profile_id="logical_process_owner", tool_catalog=self.catalog,
            actor_tools=[{"provider_name": "run_command", "tool": installed.tool}], capabilities=["process_execute"])
        self.profiled = FrozenRunProfile(canonical_bytes(document))
        self.run = self.runs.create_profiled(session["id"], self.creation, idempotency_key="process",
            profiles=TrustedRunProfiles((self.profiled,)))
        self.program = "print('original-process', flush=True)"
        self.process_timeout = 5

    def construct(self, **kwargs):
        return logical.LogicalExecutionOwnerTests.construct(self,
            **({"process_binding": self.process_binding,
                "backend_factory": lambda verifier: WindowsExecutionBackend(verify_reservation=verifier)} | kwargs))

    async def drain_execution(self):
        self.release_request.set()
        for transport in self.transports:
            transport.release_close.set()
        if self.execution is not None:
            if any(self.runs.get(key)["status"] not in {"succeeded", "failed", "cancelled"}
                    for key in self.execution._handles):
                self.assertTrue(await ExecutionShutdown(self.execution).finish("test-cleanup"))
            else:
                self.assertTrue(await self.execution.stop_and_drain(timeout=10))

    def response(self, spec, request):
        if spec.document()["role"] != "actor":
            return logical.LogicalExecutionOwnerTests.response(self, spec, request)
        if any(role == "actor" for role, _ in self.requests):
            raise AssertionError("No additional model step may be prepared")
        self.requests.append(("actor", request))
        arguments = {"command": {"mode": "direct", "executable": sys.executable,
            "argv": ["-I", "-c", self.program]}, "cwd": ".", "timeout_seconds": self.process_timeout,
            "max_output_bytes": 4096}
        return self.wire_response(tool_response(self.provider_id, name="run_command",
            arguments=arguments, call_id="original_process_call"))

    async def approve(self, owner, driver):
        await self.until(driver, lambda: driver.phase == "human_wait" and driver._turn_task is None)
        wait = driver.position.waits[0]
        approval = owner.human.get(driver.identity, wait.binding)
        decision = {"decision": "approve", "approval_revision": wait.binding.revision,
            "expected_approval_version": approval["version"],
            "expected_run_version": self.runs.get(self.run["id"])["version"]}
        receipt = owner.human.decide(driver.identity, wait.binding, decision, idempotency_key="approve-process")
        driver.notify()
        return wait, decision, receipt

    async def test_process_binding_requires_original_allowlist_and_logical_mode(self):
        before = self.durable()
        with self.assertRaisesRegex(ValueError, "logical execution owner"):
            self.construct(model_protocol=ModelProtocol.GENERIC_V2)
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.construct(bindings=(NativeReadBinding(self.process_binding.tool, "read_file",
                self.process_binding.handler_key, self.process_binding.implementation_digest),))
        reviewed = self.runs
        self.runs = RunService(self.db, self.catalog_manager.metadata, observe_root=self.observe, health=self.health)
        try:
            with self.assertRaisesRegex(ValueError, "exact native process binding"):
                self.construct()
        finally:
            self.runs = reviewed
        self.assertEqual(self.durable(), before)
        self.assert_unstarted()
        self.assertIsNone(self.scheduler.activity)

    async def test_missing_process_binding_refuses_before_claim(self):
        owner = self.build(process_binding=None)
        before = self.durable()
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_PROFILE_UNSUPPORTED"):
            owner.start(self.run["id"])
        self.assertIsNone(owner.tools._process)
        self.assert_unstarted()
        self.assertEqual(self.durable(), before)

    async def test_changed_process_digest_refuses_before_claim(self):
        owner = self.build(process_binding=replace(self.process_binding, implementation_digest="0" * 64))
        before = self.durable()
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_TOOL_BINDING_MISMATCH"):
            owner.start(self.run["id"])
        self.assert_unstarted()
        self.assertEqual(self.durable(), before)

    async def test_process_binding_requires_injected_backend(self):
        with self.assertRaisesRegex(ValueError, "execution backend factory"):
            self.construct(backend_factory=None)

    async def test_failed_composition_closes_original_unused_backend(self):
        closed = []
        original = WindowsExecutionBackend.close

        def close(backend):
            original(backend)
            closed.append(backend)

        before = self.durable()
        with patch.object(WindowsExecutionBackend, "close", close), patch(
                "devflow.runtime.execution_owner.RunActivityService", side_effect=RuntimeError("assembly failed")):
            with self.assertRaisesRegex(RuntimeError, "assembly failed"):
                self.construct()
        self.assertEqual(len(closed), 1)
        self.assertTrue(closed[0]._closed)
        self.assertEqual((closed[0]._processes, closed[0]._workspaces), ({}, {}))
        self.assert_unstarted()
        self.assertEqual(self.durable(), before)

    async def test_backend_close_is_retained_through_timeout_and_repeated_cancellation(self):
        owner = self.build()
        backend = owner.tools._process.backend
        original = backend.close
        entered, release = threading.Event(), threading.Event()
        calls = []

        def close():
            calls.append(True)
            entered.set()
            if not release.wait(10):
                raise AssertionError("Original close was abandoned")
            original()

        before = self.durable()
        with patch.object(backend, "close", close):
            try:
                self.assertFalse(await owner.stop_and_drain(timeout=0.05))
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                task = owner._process_close
                shutdown = ExecutionShutdown(owner)
                self.assertIn(task, shutdown._pending())
                for _ in range(2):
                    task.cancel()
                    await asyncio.sleep(0)
                    waiter = asyncio.create_task(owner.stop_and_drain(timeout=0.05))
                    await asyncio.sleep(0)
                    waiter.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await waiter
                    self.assertIs(owner._process_close, task)
                    self.assertFalse(task.done())
                    with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_EXECUTION_OWNER_BUSY"):
                        owner.capture_idle()
                self.assertEqual(len(calls), 1)
                self.assertEqual(self.durable(), before)
            finally:
                release.set()
            await asyncio.wait_for(asyncio.shield(task), 5)
            while not await owner.stop_and_drain(timeout=1):
                await asyncio.sleep(0)
        self.assertTrue(backend._closed)
        self.assertEqual((backend._processes, backend._workspaces), ({}, {}))
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.durable(), before)

    async def test_unverified_backend_close_refuses_and_retries_original_backend(self):
        owner = self.build()
        backend = owner.tools._process.backend
        original = backend.close
        attempts = []

        def close():
            attempts.append(backend)
            if len(attempts) == 1:
                raise ExecutionError("EXECUTION_STOP_UNVERIFIED")
            original()

        before = self.durable()
        with patch.object(backend, "close", close):
            self.assertFalse(await owner.stop_and_drain(timeout=2))
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_EXECUTION_OWNER_BUSY"):
                owner.capture_idle()
            self.assertTrue(await owner.stop_and_drain(timeout=2))
            self.assertTrue(await owner.stop_and_drain(timeout=2))
        self.assertEqual(attempts, [backend, backend])
        self.assertEqual(self.durable(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_last_actor_process_approval_pause_and_original_job_finish_before_limit(self):
        owner = self.build()
        journal = owner.tools._process
        backend = journal.backend
        self.assertIs(owner.runtime.tools.gateway._process, journal)
        self.assertEqual(backend._verify, journal.verify_reservation)
        self.assertEqual(self.catalog["version"], 15)
        self.release_request.set()
        routes, starts = [], []
        original_after, original_start = owner.runtime.after_wait, backend.start

        async def after_wait(*args):
            if not routes:
                self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
                    idempotency_key="approved-process-pause", action="pause"))
            result = await original_after(*args)
            routes.append(result)
            return result

        def start(spec, reservation):
            result = original_start(spec, reservation)
            starts.append((spec, reservation, result))
            return result

        with patch.object(owner.runtime, "after_wait", after_wait), patch.object(backend, "start", start):
            driver = owner.start(self.run["id"])
            loop, watcher = driver._task, driver.supervisor._task
            wait, decision, receipt = await self.approve(owner, driver)
            await self.until(driver, lambda: self.runs.get(self.run["id"])["pause_status"] == "paused"
                and driver._turn_task is None)
            self.assertEqual(routes, ["paused"])
            self.assertEqual(driver.position.tasks[-1].node, "recheck_after_wait")
            self.assertEqual(starts, [])
            self.assertIsNone(self.rows("tool_calls")[0]["reservation_id"])
            approval = self.rows("approvals")
            self.assertEqual(approval[0]["settled"], 1)
            mapping = self.rows("role_tool_mappings")
            self.scheduler.set_pause(PauseCommand(self.run["id"], self.runs.get(self.run["id"])["pause_generation"],
                idempotency_key="continue-process", action="continue"))
            driver.notify()
            outcome = await asyncio.wait_for(driver.wait(), 240)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertIs(driver._task, loop)
        self.assertIs(driver.supervisor._task, watcher)
        self.assertEqual(len(starts), 1)
        spec, reservation, identity = starts[0]
        call = self.rows("tool_calls")[0]
        self.assertEqual((call["status"], call["adopted"]), ("succeeded", 1))
        self.assertEqual(spec.reservation_id, call["reservation_id"])
        self.assertEqual(reservation.call_id, call["id"])
        self.assertGreater(identity.pid, 0)
        self.assertGreater(identity.creation_time_100ns, 0)
        with self.db.snapshot() as reader:
            result = dict(reader.execute("SELECT * FROM process_results WHERE call_id=?", (call["id"],)).fetchone())
        observed = loads(result["observation"])
        self.assertEqual((result["outcome"], result["disposed"]), ("succeeded", 1))
        self.assertTrue(observed["tree_stopped"] and observed["writers_drained"])
        self.assertEqual(observed["exit_code"], 0)
        artifact = SqliteArtifactRegistry(self.db).get_artifact(result["stdout_ref"])
        self.assertEqual(self.store.read_internal(artifact.reference, run_id=self.run["id"]), b"original-process\r\n")
        self.assertEqual((backend._processes, backend._workspaces, journal._prepared), ({}, {}, {}))
        self.assertEqual(self.rows("approvals"), approval)
        self.assertEqual(self.rows("role_tool_mappings"), mapping)
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        self.assertEqual(len(self.http_requests), 2)
        account = self.accounting()
        self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"],
            account["consumed"]["tokens"]), (2, 2, 40))
        self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(self.rows("agent_loop_states"), [])
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        with self.db.snapshot() as reader:
            row = reader.execute("SELECT budget_limits,deadline_at FROM run_configurations WHERE run_id=?",
                (self.run["id"],)).fetchone()
            self.assertEqual(tuple(row), (None, None))
        before = self.durable()
        self.assertEqual(owner.human.decide(driver.identity, wait.binding, decision, idempotency_key="approve-process"), receipt)
        self.assertEqual(owner.tools.result(driver.identity, call["id"]).status, "succeeded")
        self.assertEqual(await driver.wait(), outcome)
        self.assertTrue(await owner.release_terminal(self.run["id"]))
        self.assertEqual(self.durable(), before)
        self.assertTrue(await owner.stop_and_drain(timeout=5))
        self.assertTrue(backend._closed)

    async def test_desktop_shutdown_retains_original_job_output_worker_and_claim(self):
        self.program = "import time; print('before-cancel', flush=True); time.sleep(60)"
        self.process_timeout = 60
        self.release_request.set()
        owner = self.build()
        backend = owner.tools._process.backend
        started, collecting, release = threading.Event(), threading.Event(), threading.Event()
        identities, closed = [], []
        original_start, original_collect, original_close = backend.start, backend.collect, backend.close

        def start(spec, reservation):
            identity = original_start(spec, reservation)
            identities.append(identity)
            started.set()
            return identity

        def collect(identity):
            output = original_collect(identity)
            collecting.set()
            if not release.wait(30):
                raise AssertionError("Original output collection was abandoned")
            return output

        def close():
            self.assertTrue(release.is_set())
            original_close()
            closed.append(backend)

        with patch.object(backend, "start", start), patch.object(backend, "collect", collect), \
                patch.object(backend, "close", close):
            driver = owner.start(self.run["id"])
            await self.approve(owner, driver)
            shutdown = ExecutionShutdown(owner)
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 30))
                self.assertEqual(len(identities), 1)
                self.assertFalse(await shutdown.stop("original-exit", timeout=0.05))
                self.assertTrue(await asyncio.to_thread(collecting.wait, 10))
                observed = backend.inspect(identities[0])
                self.assertTrue(observed.tree_stopped and observed.writers_drained)
                call = self.rows("tool_calls")[0]
                self.assertEqual(call["status"], "started")
                self.assertIsNotNone(call["reservation_id"])
                self.assertEqual(len(self.rows("workspace_claims")), 1)
                self.assertEqual(self.runs.get(self.run["id"])["status"], "cancelling")
                self.assertFalse(any(row["type"] == "run.finished" for row in self.rows("run_events")))
                self.assertIsNone(owner._process_close)
                self.assertEqual(closed, [])
                waiter = asyncio.create_task(shutdown.stop("original-exit", timeout=0.05))
                await asyncio.sleep(0)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                self.assertTrue(owner.tools._tasks)
                self.assertEqual(len(self.rows("workspace_claims")), 1)
            finally:
                release.set()
            self.assertTrue(await asyncio.wait_for(shutdown.finish("original-exit"), 30))
            self.assertTrue(await shutdown.stop("original-exit"))
        self.assertEqual(len(identities), 1)
        self.assertEqual(closed, [backend])
        self.assertEqual((backend._processes, backend._workspaces), ({}, {}))
        call = self.rows("tool_calls")[0]
        self.assertEqual((call["status"], call["adopted"]), ("cancelled", 0))
        with self.db.snapshot() as reader:
            result = dict(reader.execute("SELECT * FROM process_results WHERE call_id=?", (call["id"],)).fetchone())
        self.assertEqual((result["outcome"], result["disposed"]), ("cancelled", 1))
        final = self.runs.get(self.run["id"])
        self.assertEqual((final["status"], final["validation_status"]), ("cancelled", "not_run"))
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(len(self.http_requests), 2)
        before = self.durable()
        self.assertEqual(owner.tools.result(driver.identity, call["id"]).status, "cancelled")
        self.assertTrue(await shutdown.stop("original-exit"))
        self.assertEqual(self.durable(), before)


if __name__ == "__main__":
    unittest.main()
