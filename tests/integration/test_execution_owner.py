"""Trusted composition starts only explicit queued Runs and retains original I/O."""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.bootstrap import compose_execution_tools
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.context.meter import ByteEstimatePolicy
from tests.support.conversations import conversation_service
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.capture import RuntimeCapture
from devflow.runtime.execution_owner import AgentExecutionOwner, GRAPH_VERSION, STATE_SCHEMA_VERSION
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.runtime.human import HumanWaitService
from devflow.runtime.inputs import InputService
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.application.runs.control import PauseCommand
from devflow.application.models.ports import ModelBinding
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.runtime import test_agent_runtime as agent_fixture
from tests.runtime.support import RuntimeFixture


class RetainedTransport(httpx.MockTransport):
    def __init__(self, handler):
        super().__init__(handler)
        self.closing = asyncio.Event()
        self.release_close = asyncio.Event()
        self.close_count = 0

    async def aclose(self):
        self.close_count += 1
        self.closing.set()
        await self.release_close.wait()
        await super().aclose()


@unittest.skipUnless(os.name == "nt", "Uses the real registered Windows backend and workspace")
class ExecutionOwnerTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"
    native_read = False
    streaming = False
    question_before_plan = False
    response = agent_fixture.AgentRuntimeFixture.response
    wire_response = agent_fixture.AgentRuntimeFixture.wire_response

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.setup_runtime()
        self.now = datetime.now(timezone.utc)
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.probe = WindowsBackendProcessProbe()
        self.addCleanup(self.probe.close)
        self.backend = BackendOwner(self.db, self.lease, self.saver, self.probe,
            worker_id="execution_worker", instance_id="execution_backend")
        self.backend.register(now=self.now)
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id=self.backend.worker_id,
            owner=self.backend)
        self.catalog_manager = NativeReadCatalog(self.db, self.store)
        installed = self.catalog_manager.install(created_at=self.now.isoformat())
        self.catalog, self.bindings = installed.snapshot, installed.bindings
        self.actor_tools = (("read_note", installed.tools["read_file"]),)
        with self.db.transaction() as tx:
            for tool in installed.tools.values():
                self.catalog_manager.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.catalog["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        self.repo = self.root / "workspace"
        self.repo.mkdir()
        def observe(value):
            return WorkspaceRoot(str(Path(value).absolute()), WindowsWorkspace(value).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="owner workspace", root=str(self.repo))
        self.session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="Owner Run")["id"]
        self.runs = RunService(self.db, self.catalog_manager.metadata, observe_root=observe, health=self.health)
        self.profile = {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
            "config_version": 1, "adapter_version": "owner-fixture-v1", "capability_version": "text-only-v1"}
        self.criterion = AcceptanceCriterion("coherent", "semantic", "original_request")
        self.profiled = FrozenRunProfile.create(profile_id="execution_test", profile_version=1,
            provider_binding=self.binding,
            model_binding=ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile),
            catalog=self.catalog, actor_tools=self.actor_tools, capabilities=frozenset({"workspace_read"}),
            graph_version=GRAPH_VERSION, state_schema_version=STATE_SCHEMA_VERSION, max_tool_calls=1,
            max_output_tokens=1000, timeout_seconds=10, streaming=False,
            capacity=CapacityPolicy(100000, 90000, 1000, 1000),
            estimate_policy=ByteEstimatePolicy(sha256(canonical_bytes(self.profile)).hexdigest(), "owner-fixture-v1", 1, 1024, 32, 64),
            requirements=PlanRequirements(frozenset({"explain"}), (self.criterion,), frozenset(), frozenset(), 4),
            loop_policy=LoopPolicy("owner-fixture", 1, 20, 3, 3, 3, 3, 3, 3))
        self.run = self.create_run(self.profiled, "queued")
        self.requests, self.http_requests, self.transports, self.credential_reads = [], [], [], []
        self.entered = asyncio.Event()
        self.release_request = asyncio.Event()
        self.request_cancelled = False
        self.execution = None
        self.addAsyncCleanup(self.drain_execution)

    def create_run(self, profile, key, session=None):
        request = {"text": "Explain the original requirement", "execution_mode": "controlled_local",
            "model": {key: self.profile[key] for key in ("provider_id", "model_id", "api_profile")}
                | {"configuration_ref": self.binding.config_id},
            "budget": {"max_model_attempts": 20, "max_attempts_per_step": 2, "max_total_tokens": 1000000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 600,
                "deadline_seconds": 3600, "max_graph_steps": 100}}
        return self.runs.create_profiled(session or self.session, request, idempotency_key=key,
            profiles=TrustedRunProfiles((profile,)))

    def secret(self, reference):
        self.credential_reads.append(reference)
        return "offline-owner-secret"

    def transport(self, spec):
        async def handle(request):
            self.http_requests.append(request)
            self.entered.set()
            try:
                await self.release_request.wait()
            except asyncio.CancelledError:
                self.request_cancelled = True
                raise
            return self.response(spec, request)

        transport = RetainedTransport(handle)
        self.transports.append(transport)
        return transport

    def construct(self, **kwargs):
        options = {"tool_factory": compose_execution_tools, "configurations": SqliteProviderConfigurations(self.db),
                   "skill_sources": skill_registry(self.db), "bindings": self.bindings, "secret_reader": self.secret,
            "projection_policy": ApprovalRedactionPolicy("execution_owner_test_v1", 1),
            "http_transport_factory": self.transport, "poll_interval": 0.05, "drain_timeout": 0.05}
        options.update(kwargs)
        return AgentExecutionOwner(self.scheduler, self.runs, self.store, self.saver, **options)

    def build(self, **kwargs):
        self.execution = self.construct(**kwargs)
        return self.execution

    def rows(self, table, run_id=None):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid",
                (run_id or self.run["id"],))]

    def durable(self):
        with self.db.snapshot() as connection:
            return tuple(connection.iterdump())

    async def drain_execution(self):
        self.release_request.set()
        for transport in self.transports:
            transport.release_close.set()
        if self.execution is not None:
            self.assertTrue(await self.execution.stop_and_drain(timeout=10))

    def assert_unstarted(self, run_id=None):
        identifier = run_id or self.run["id"]
        self.assertEqual(self.runs.get(identifier)["status"], "queued")
        for table in ("workspace_claims", "run_backend_owners", "graph_segments", "model_steps", "model_attempts", "tool_calls"):
            self.assertEqual(self.rows(table, identifier), [], table)
        self.assertEqual((self.http_requests, self.requests, self.transports, self.credential_reads), ([], [], [], []))

    async def start_request(self):
        owner = self.build()
        before = self.durable()
        self.assert_unstarted()
        driver = owner.start(self.run["id"])
        self.assertIs(owner.start(self.run["id"]), driver)
        self.assertIs(owner.get(self.run["id"]), driver)
        self.assertNotEqual(self.durable(), before)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT worker_id,instance_id FROM backend_owners").fetchone()
            bound = connection.execute("SELECT worker_id,execution_epoch FROM run_backend_owners WHERE run_id=?",
                (self.run["id"],)).fetchone()
        self.assertEqual(tuple(row), (self.backend.worker_id, self.backend.instance_id))
        self.assertEqual(tuple(bound), (self.backend.worker_id, driver.identity.execution_epoch))
        await asyncio.wait_for(self.entered.wait(), 90)
        self.assertEqual((len(self.http_requests), len(self.transports), len(self.credential_reads)), (1, 1, 1))
        attempts = self.rows("model_attempts")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["status"], "requesting")
        self.assertEqual(owner.models._checkpoint, owner.coordinator.verify_prepared_step)
        self.assertIs(owner.runtime.inputs, owner.inputs)
        self.assertIs(owner.coordinator._inputs, owner.inputs)
        return owner, driver, attempts[0]

    async def test_construction_never_starts_queued_work_and_empty_cleanup_changes_no_facts(self):
        before = self.durable()
        owner = self.build()
        self.assertEqual(self.durable(), before)
        self.assert_unstarted()
        foreign_inputs = InputService(self.scheduler, self.store, HumanWaitService(self.scheduler, self.store))
        with self.assertRaisesRegex(ValueError, "actual shared"):
            AgentRuntimeService(self.scheduler, self.store, sources=owner.sources, gateway=owner.models,
                tools=owner.runtime.tools, inputs=foreign_inputs)
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_RUN_NOT_OWNED"):
            owner.get(self.run["id"])
        self.assertTrue(await owner.stop_and_drain())
        self.assertTrue(await owner.stop_and_drain())
        self.assertEqual(self.durable(), before)
        self.assert_unstarted()

    async def test_unsupported_profile_and_missing_binding_refuse_before_claim(self):
        value = self.profiled.document()
        value["graph_version"] = "unavailable-graph-v1"
        session = conversation_service(self.db).create_session(workspace_id=self.run["workspace_id"], title="Unsupported")["id"]
        wrong = self.create_run(FrozenRunProfile(canonical_bytes(value)), "wrong-graph", session)
        owner = self.build(bindings=())
        before = self.durable()
        for run_id, code in ((wrong["id"], "EXECUTION_PROFILE_UNSUPPORTED"),
                             (self.run["id"], "EXECUTION_TOOL_BINDING_UNAVAILABLE")):
            with self.subTest(code=code):
                with self.assertRaisesRegex(AdmissionDenied, code):
                    owner.start(run_id)
                self.assertEqual(self.durable(), before)
                self.assert_unstarted(run_id)
                with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_RUN_NOT_OWNED"):
                    owner.get(run_id)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_composition_rejects_other_store_and_unregistered_or_missing_original_owner(self):
        before = self.durable()
        other = await self.enterAsyncContext(open_checkpoint_store(self.root / "unrelated.sqlite3"))
        options = {"tool_factory": compose_execution_tools, "configurations": SqliteProviderConfigurations(self.db),
                   "skill_sources": skill_registry(self.db), "bindings": self.bindings, "secret_reader": self.secret,
            "projection_policy": ApprovalRedactionPolicy("execution_owner_test_v1", 1)}
        with self.assertRaisesRegex(ValueError, "original stores"):
            AgentExecutionOwner(self.scheduler, self.runs, self.store, other, **options)
        with self.assertRaisesRegex(ValueError, "original stores"):
            self.construct(configurations=SqliteProviderConfigurations(SqliteDatabase(self.db.path)))
        with self.assertRaisesRegex(ValueError, "Skill sources"):
            self.construct(skill_sources=skill_registry(SqliteDatabase(self.db.path)))
        foreign_runs = RunService(SqliteDatabase(self.db.path), self.catalog_manager.metadata,
            observe_root=self.runs._observe_root, health=self.health)
        with self.assertRaisesRegex(ValueError, "original stores"):
            AgentExecutionOwner(self.scheduler, foreign_runs, self.store, self.saver, **options)
        unbound = RunScheduler(self.db, self.health, self.lease, worker_id="unbound_worker")
        with self.assertRaisesRegex(ValueError, "registered owner"):
            AgentExecutionOwner(unbound, self.runs, self.store, self.saver, **options)
        unregistered = BackendOwner(self.db, self.lease, self.saver, self.probe,
            worker_id="unregistered_worker", instance_id="unregistered_backend")
        scheduler = RunScheduler(self.db, self.health, self.lease, worker_id=unregistered.worker_id, owner=unregistered)
        with self.assertRaisesRegex(AdmissionDenied, "BACKEND_OWNER_NOT_REGISTERED"):
            AgentExecutionOwner(scheduler, self.runs, self.store, self.saver, **options)
        self.assertIsNone(self.scheduler.activity)
        self.assertIsNone(scheduler.activity)
        self.assertEqual(self.durable(), before)
        self.assert_unstarted()

    async def test_actual_sdk_cancel_retains_original_cleanup_then_one_formal_result(self):
        owner, driver, attempt = await self.start_request()
        version = self.runs.get(self.run["id"])["version"]
        receipt = driver.cancellation.request_cancel(driver.identity,
            expected_run_version=version, idempotency_key="execution-cancel")
        driver.notify()
        self.assertEqual(receipt["status"], "cancelling")
        await asyncio.wait_for(self.transports[0].closing.wait(), 15)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(driver.wait(), 0.03)
        self.assertFalse(driver._task.done())
        self.assertTrue(self.request_cancelled)
        self.assertEqual(self.transports[0].close_count, 1)
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in self.rows("run_events")))
        self.transports[0].release_close.set()
        outcome = await asyncio.wait_for(driver.wait(), 30)
        self.assertEqual(outcome.status, "cancelled")
        self.assertIs(owner.start(self.run["id"]), driver)
        self.assertIs(owner.get(self.run["id"]), driver)
        current = self.rows("model_attempts")
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["id"], attempt["id"])
        self.assertIsNotNone(current[0]["local_retirement_ref"])
        self.assertIsNone(self.rows("model_steps")[0]["accepted_attempt_id"])
        self.assertEqual(self.rows("workspace_claims"), [])
        finished = [row for row in self.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(loads(finished[0]["payload"])["validation_status"], "not_run")
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        self.assertEqual((len(self.http_requests), len(self.credential_reads), self.transports[0].close_count), (1, 1, 1))
        self.assertTrue(await owner.release_terminal(self.run["id"]))
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_RUN_NOT_OWNED"):
            owner.get(self.run["id"])

    async def test_local_drain_keeps_original_handle_and_claim_until_transport_retires(self):
        owner, driver, attempt = await self.start_request()
        self.assertFalse(await owner.stop_and_drain(timeout=0.03))
        await asyncio.wait_for(self.transports[0].closing.wait(), 10)
        self.assertIs(owner.get(self.run["id"]), driver)
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_OWNER_CLOSED"):
            owner.start(self.run["id"])
        cleanup = asyncio.create_task(owner.stop_and_drain(timeout=2))
        await asyncio.sleep(0)
        cleanup.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await cleanup
        self.assertIsNotNone(owner._cleanup)
        self.assertFalse(owner._cleanup.done())
        self.assertEqual(self.transports[0].close_count, 1)
        self.transports[0].release_close.set()
        self.assertTrue(await owner.stop_and_drain(timeout=5))
        self.assertTrue(await owner.stop_and_drain(timeout=5))
        self.assertIs(owner.get(self.run["id"]), driver)
        self.assertEqual(self.rows("model_attempts")[0]["id"], attempt["id"])
        self.assertIsNotNone(self.rows("model_attempts")[0]["local_retirement_ref"])
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")
        self.assertFalse(any(row["type"] == "run.finished" for row in self.rows("run_events")))
        self.assertEqual((len(self.http_requests), len(self.credential_reads), self.transports[0].close_count), (1, 1, 1))

    async def test_partial_configuration_retries_original_claim_and_retained_driver(self):
        owner = self.build()
        with patch.object(owner.runtime, "configure_from_run", side_effect=RuntimeError("configuration interrupted")):
            with self.assertRaisesRegex(RuntimeError, "configuration interrupted"):
                owner.start(self.run["id"])
        driver = owner.get(self.run["id"])
        claims = self.rows("workspace_claims")
        origins = self.rows("run_backend_owners")
        self.assertEqual((len(claims), len(origins)), (1, 1))
        self.assertIsNone(driver._task)
        self.assertEqual(self.rows("graph_segments"), [])
        self.assertEqual((self.http_requests, self.credential_reads), ([], []))
        # Profile verification and role configuration share one read session.
        # No connection may be retained by the newly scheduled driver.
        connections = []
        connect = self.db._connect

        def tracked(*, readonly=False):
            connection = connect(readonly=readonly)
            if readonly:
                connections.append(connection)
            return connection

        with patch.object(self.db, "_connect", tracked):
            self.assertIs(owner.start(self.run["id"]), driver)
        self.assertLessEqual(len(connections), 10)
        for connection in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        self.assertEqual(self.rows("workspace_claims"), claims)
        self.assertEqual(self.rows("run_backend_owners"), origins)
        # The first turn has not run; stopping must not open any model connection.
        self.assertTrue(await owner.stop_and_drain(timeout=5))
        self.assertEqual((self.http_requests, self.credential_reads), ([], []))
        self.assertEqual(self.rows("workspace_claims"), claims)

    async def test_start_reports_storage_fault_when_read_session_close_fails(self):
        owner = self.build()
        read_session = self.db.read_session

        @contextmanager
        def fail_on_close():
            with read_session():
                yield
            raise sqlite3.OperationalError("read session close failed")

        with patch.object(self.db, "read_session", fail_on_close):
            with self.assertRaisesRegex(sqlite3.OperationalError, "read session close failed"):
                owner.start(self.run["id"])
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(owner.get(self.run["id"]).started)
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertTrue(await owner.stop_and_drain(timeout=5))
        self.assertEqual((self.http_requests, self.credential_reads), ([], []))

    async def test_paused_original_services_support_capture_after_model_evidence_registration(self):
        owner, driver, _ = await self.start_request()
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
            idempotency_key="assembly-pause", action="pause"))
        self.release_request.set()
        self.transports[0].release_close.set()
        async with asyncio.timeout(60):
            while self.runs.get(self.run["id"])["pause_status"] != "paused":
                if driver._task.done():
                    self.fail(str(driver._task.result()))
                await asyncio.sleep(0.01)
        attempts = self.rows("model_attempts")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["status"], "completed")
        self.assertIsNotNone(self.rows("model_steps")[0]["accepted_attempt_id"])
        artifacts = self.rows("artifacts")
        self.assertTrue(any(row["kind"] == "model" for row in artifacts))
        self.assertIs(owner.models._checkpoint.__self__, owner.coordinator)
        position = driver.position
        before = self.durable()
        capture = RuntimeCapture(owner.activity, self.store, self.saver)

        async def inspect(frozen):
            frozen.require_held()
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                owner.start(self.run["id"])
            await frozen.backup_checkpoints_to(self.root / "assembled-copy.sqlite3")
            frozen.require_held()

        await capture.run(inspect, timeout=5)
        self.assertEqual(self.durable(), before)
        self.assertEqual(driver.position, position)
        self.assertEqual((len(self.http_requests), len(self.credential_reads)), (1, 1))
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(self.runs.get(self.run["id"])["pause_status"], "paused")

    async def test_terminal_release_source_fault_closes_admission_and_retains_original_handle(self):
        owner = self.build()
        with patch.object(owner.runtime, "configure_from_run", side_effect=RuntimeError("not configured")):
            with self.assertRaisesRegex(RuntimeError, "not configured"):
                owner.start(self.run["id"])
        driver = owner.get(self.run["id"])

        def unavailable(_):
            with self.db.snapshot() as connection:
                connection.execute("SELECT * FROM missing_execution_release_table").fetchall()

        with patch.object(self.runs, "get", side_effect=unavailable):
            with self.assertRaisesRegex(sqlite3.OperationalError, "missing_execution_release_table"):
                await owner.release_terminal(self.run["id"])
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(owner._closed and owner.models._closed and owner.coordinator._closed and owner.tools._closed)
        self.assertIs(owner.get(self.run["id"]), driver)
        self.assertEqual((self.http_requests, self.credential_reads), ([], []))
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertTrue(await owner.stop_and_drain(timeout=5))


if __name__ == "__main__":
    unittest.main()
