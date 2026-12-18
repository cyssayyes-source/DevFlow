"""Real logical Run/Gateway/approval consumers; model decisions are fixtures."""

import asyncio
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.decisions import AcceptanceCriterion, PlanRequirements
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.logical_run import compile_logical_run_graph
from devflow.context.meter import ByteEstimatePolicy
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
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.runtime.native_patch_catalog import NativePatchCatalog
from devflow.runtime.native_process_catalog import NativeProcessCatalog
from devflow.runtime.patches import PatchJournal
from devflow.agent.ports import ToolCallState
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.models.ports import ModelBinding
from devflow.application.common.errors import StorageError
from devflow.runtime.processes import ProcessJournal
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.readonly import ReadOnlyTools
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.agent.test_logical_run import LogicalRuntime
from tests.integration.test_patch_gateway import PatchFixture
from tests.integration.test_readonly_gateway import GatewayFixture


NOW = "2026-12-08T00:00:00Z"


class ApprovalRuntime(LogicalRuntime):
    """Drive the actual logical graph only as far as original approval consumption."""

    def __init__(self, path, human, request, call_id, identity):
        self.identity = identity
        super().__init__(path)
        self.calls = (call_id,)
        self.request = request
        for name in ("prepare_wait", "recheck_wait_entry", "inspect_wait_entry",
                     "settle_unentered_wait", "after_wait"):
            setattr(self, name, getattr(human, name))

    def current_basis(self):
        return replace(super().current_basis(), run_id=self.identity.run_id, execution_epoch=self.identity.execution_epoch)

    async def inspect_tool_call(self, identity, group, call_id):
        return ToolCallState(call_id, "approval", self.request.proposal_ref, self.request)

    async def execute_tool_once(self, *args):
        raise AssertionError("The deterministic graph fixture cannot dispatch tools")


class LogicalToolFixture:
    def setup_tool(self, kind):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.data, self.repo = root / "data", root / "repo"
        self.data.mkdir()
        self.repo.mkdir()
        (self.repo / "one.txt").write_bytes(b"original\n")
        (self.repo / "two.txt").write_bytes(b"second\n")
        self.lease = DataDirectoryLease(self.data).__enter__()
        self.addCleanup(self.lease.close)
        self.db = SqliteDatabase(self.data / "business.sqlite3")
        self.db.initialize()
        (self.data / "artifacts").mkdir()
        self.artifacts = SqliteArtifactRegistry(self.db)
        self.store = LocalArtifactStore(self.data / "artifacts", self.artifacts,
            catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        self.kind = kind
        catalog_type = {"read": NativeReadCatalog, "patch": NativePatchCatalog, "process": NativeProcessCatalog}[kind]
        self.catalog = catalog_type(self.db, self.store)
        self.installed = self.catalog.install(created_at=NOW)
        self.tool = self.installed.tools["read_file"] if kind == "read" else self.installed.tool
        tools = tuple(self.installed.tools.values()) if kind == "read" else (self.tool,)
        with self.db.transaction() as tx:
            for tool in tools:
                self.catalog.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        observe = lambda path: WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="workspace", root=str(self.repo))
        session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="session")
        provider = ProviderBinding("provider", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "credential")
        SqliteProviderConfigurations(self.db).register(provider, expected_version=None)
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.runs = RunService(self.db, self.catalog.metadata, observe_root=observe, health=self.health,
            patch_tools=(self.tool,) if kind == "patch" else (), process_tools=(self.tool,) if kind == "process" else ())
        model = {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
                 "config_version": 1, "adapter_version": "langchain_attempt_v1", "capability_version": "text-v1"}
        capabilities = {"read": {"workspace_read"}, "patch": {"workspace_read", "workspace_write"},
                        "process": {"process_execute"}}[kind]
        profile = FrozenRunProfile.create(profile_id="logical_tool_test", profile_version=1,
            provider_binding=provider, model_binding=ModelBinding(provider.endpoint, provider.credential_ref, model),
            catalog=self.installed.snapshot, actor_tools=((kind, self.tool),), capabilities=frozenset(capabilities),
            graph_version=LOGICAL_RUN_GRAPH_VERSION, state_schema_version=LOGICAL_RUN_STATE_VERSION,
            max_tool_calls=1, max_output_tokens=1000, timeout_seconds=10, streaming=False,
            capacity=CapacityPolicy(100000, 90000, 1000, 1000),
            estimate_policy=ByteEstimatePolicy(sha256(canonical_bytes(model)).hexdigest(), "test-v1", 1, 1024, 32, 64),
            requirements=PlanRequirements(frozenset({"task"}), (AcceptanceCriterion("done", "semantic", "trigger"),),
                frozenset(), frozenset(), 4), loop_policy=None)
        request = {"contract_version": "logical-run.v1", "text": "Execute the original tool", "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
                      "configuration_ref": "provider"}, "execution_limits": {"mode": "loop_only.v1", "max_loops": 1}}
        self.run = self.runs.create_profiled(session["id"], request, idempotency_key="create",
            profiles=TrustedRunProfiles((profile,)))
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id="worker")
        self.identity = self.scheduler.schedule(self.run["id"])
        self.source = self.store.publish_raw(self.run["id"], b'{"fixed_plan":"original tool"}')
        with self.db.transaction() as tx:
            self.artifacts.register(tx, self.source, kind="fixed_plan", created_at=NOW)
            tx.commit()
        self.journal = None
        if kind == "patch":
            self.journal = PatchJournal(self.scheduler, self.runs, self.catalog.metadata, self.store, binding=self.installed.binding)
        elif kind == "process":
            self.journal = ProcessJournal(self.scheduler, self.runs, self.catalog.metadata, self.store,
                binding=self.installed.binding, backend_factory=lambda verifier: WindowsExecutionBackend(verify_reservation=verifier))
            self.addCleanup(self.journal.close)
        self.gateway = self.new_gateway()
        self.human = HumanWaitService(self.scheduler, self.store)
        self.display = ApprovalDisplayService(self.db, self.store, self.store, policy=ApprovalRedactionPolicy("logical-test-v1", 1))

    def new_gateway(self):
        return ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=self.installed.bindings if self.kind == "read" else (),
            patch=self.journal if self.kind == "patch" else None, process=self.journal if self.kind == "process" else None)

    def prepare(self, arguments=None, call_id="call"):
        if arguments is None:
            if self.kind == "read":
                arguments = {"path": "one.txt", "start_line": 1, "max_lines": 20}
            elif self.kind == "patch":
                arguments = PatchFixture.arguments(self)
            else:
                arguments = {"command": {"mode": "direct", "executable": sys.executable,
                    "argv": ["-I", "-c", "print('logical-process')"]}, "cwd": ".", "timeout_seconds": 5, "max_output_bytes": 4096}
        return self.gateway.prepare(self.identity, call_id, self.tool, arguments,
            based_input_seq=0, context_revision=0, source_ref=asdict(self.source.reference))

    async def approve(self, prepared, *, consume=True):
        arguments = self.gateway.plan(prepared)
        doc = self.gateway._document(prepared)
        if self.kind == "process":
            request = self.journal.stage_approval(self.human, self.display, self.identity,
                doc["request"]["call_id"], request_id="approve")
        else:
            display = self.store.publish_projection(self.run["id"], canonical_bytes(doc["request"]["arguments"]),
                projection_rule_version=1, source_artifact_id=arguments.reference.artifact_id)
            with self.db.transaction() as tx:
                self.artifacts.register(tx, display, kind="test_review", created_at=NOW)
                tx.commit()
            review = {"tool_name": "apply_patch", "tool_version": 1, "arguments_hash": arguments.reference.sha256,
                "arguments_display": {"mode": "reference", "content_ref": asdict(display.reference)}, "cwd": ".",
                "execution_policy_digest": self.runs.configuration(self.run["id"])["execution_policy_digest"],
                "policy_summary": "Write the exact approved paths.", "permissions": [{"capability": "filesystem_write",
                    "scope": "paths", "paths": [item["path"] for item in doc["request"]["arguments"]["operations"]],
                    "description": "Exact patch targets"}], "redaction_policy_version": "test-v1"}
            request = self.journal.stage_approval(self.human, self.identity, doc["request"]["call_id"],
                request_id="approve", review=review)
        runtime = ApprovalRuntime(self.data / "fixture-model-receipts.sqlite3", self.human, request,
            doc["request"]["call_id"], self.identity)
        try:
            async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
                coordinator = GraphCoordinator(self.scheduler, lambda identity: DurableGraphAdapter(
                    compile_logical_run_graph(runtime, saver, logical_runtime=runtime, retry_resolver=runtime, max_tool_calls=1),
                    saver, identity), human=self.human)
                try:
                    position = await coordinator.start(self.identity, "start", {"identity": asdict(self.identity),
                        "trigger_ref": self.source.reference.artifact_id, "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
                    for index in range(50):
                        if position.waits:
                            break
                        position = await coordinator.advance(position, "advance-" + str(index))
                    self.assertEqual(len(position.waits), 1)
                    binding = position.waits[0].binding
                    current = self.human.get(self.identity, binding)
                    self.human.decide(self.identity, binding, {"decision": "approve", "approval_revision": binding.revision,
                        "expected_approval_version": current["version"], "expected_run_version": self.runs.get(self.run["id"])["version"]},
                        idempotency_key="decision")
                    if consume:
                        await coordinator.resume(position, "consume", self.human.pending_intent(self.identity, binding))
                finally:
                    coordinator.stop_all()
                    self.assertTrue(await coordinator.drain_for_termination(self.identity))
        finally:
            runtime.close()

    def assert_original_limits(self, call_id="call"):
        with self.db.snapshot() as reader:
            limits = read_run_limits(reader, self.run["id"])
            self.assertEqual((limits.mode, limits.max_loops, limits.budget, limits.deadline_at), ("loop_only.v1", 1, None, None))
            row = reader.execute("SELECT invocation,started_at FROM tool_calls WHERE id=?", (call_id,)).fetchone()
            invocation = loads(row["invocation"])
            deadline = datetime.fromisoformat(invocation["deadline_at"].replace("Z", "+00:00"))
            start = datetime.fromisoformat(row["started_at"].replace("Z", "+00:00"))
            remaining = (deadline - start).total_seconds()
            self.assertGreater(remaining, 0)
            self.assertLessEqual(remaining, invocation["limits"]["timeout_ms"] / 1000)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_steps").fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def asyncTearDown(self):
        self.gateway.stop_all()
        self.assertTrue(await self.gateway.drain())


@unittest.skipUnless(os.name == "nt", "Real Windows native tools required")
class LogicalReadGatewayTests(LogicalToolFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_tool("read")

    async def test_null_deadline_read_adoption_and_original_receipt_replay(self):
        original = ReadOnlyTools.read_file
        clock = self.scheduler.clock

        def read(native, arguments):
            result = original(native, arguments)
            self.scheduler.clock = lambda: clock() + timedelta(days=2)
            return result

        prepared = self.prepare()
        with patch.object(ReadOnlyTools, "read_file", read):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        self.assert_original_limits()
        with self.db.snapshot() as reader:
            before = list(reader.iterdump())
        self.gateway = self.new_gateway()
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("No second read")):
            self.assertEqual(await self.gateway.execute(self.prepare()), result)
        with self.db.snapshot() as reader:
            self.assertEqual(list(reader.iterdump()), before)

    async def test_unknown_keeps_original_claim_and_blocks_following_call(self):
        with patch.object(ReadOnlyTools, "read_file", side_effect=RuntimeError("injected unknown")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.adopted), ("unknown", False))
        self.assertEqual(await self.gateway.execute(self.prepare()), result)
        following = await self.gateway.execute(self.prepare(call_id="following"))
        self.assertEqual(following.result["reason_code"], "TOOL_CALL_UNSETTLED")
        self.assert_original_limits()
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls WHERE status='unknown'").fetchone()[0], 1)

    async def test_revocation_after_native_read_preserves_fact_without_adoption(self):
        original = ReadOnlyTools.read_file

        def read(native, arguments):
            result = original(native, arguments)
            with self.db.transaction() as tx:
                self.catalog.metadata.set_availability(tx, self.tool, expected_revision=2, status="revoked",
                    evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
                tx.commit()
            return result

        with patch.object(ReadOnlyTools, "read_file", read):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.adopted), ("succeeded", False))
        self.assert_original_limits()

    async def test_expired_technical_invocation_never_enters_native_handler(self):
        timeout = self.catalog.metadata.definition(self.tool)["limits"]["timeout_ms"]
        clock = self.scheduler.clock
        self.scheduler.clock = lambda: clock() - timedelta(milliseconds=timeout + 1000)
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("Expired invocation")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.result["kind"], result.result["reason_code"]), ("not_started", "TOOL_TIMEOUT"))
        self.assert_original_limits()
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_corrupt_limits_at_result_commit_faults_and_keeps_original_slot(self):
        original = ReadOnlyTools.read_file

        def read(native, arguments):
            result = original(native, arguments)
            # Deliberate storage corruption after real creation and dispatch.
            with self.db.transaction() as tx:
                tx.execute("DROP TRIGGER immutable_run_configuration")
                tx.execute("UPDATE run_configurations SET deadline_at=? WHERE run_id=?", (NOW, self.run["id"]))
                tx.commit()
            return result

        with patch.object(ReadOnlyTools, "read_file", read):
            with self.assertRaisesRegex(StorageError, "RUN_LIMITS_CORRUPT"):
                await self.gateway.execute(self.prepare())
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        with self.db.snapshot() as reader:
            row = reader.execute("SELECT status,result FROM tool_calls").fetchone()
            self.assertEqual(tuple(row), ("started", None))
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_observations").fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)


@unittest.skipUnless(os.name == "nt", "Real Windows writes required")
class LogicalPatchGatewayTests(LogicalToolFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_tool("patch")

    async def test_real_approval_consumption_writes_once_with_null_run_deadline(self):
        prepared = self.prepare()
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"updated two.txt\n")
        self.assert_original_limits()
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("No second write")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 1)

    async def test_stop_after_first_write_keeps_partial_journal(self):
        prepared = self.prepare()
        await self.approve(prepared)
        original = WindowsWorkspace.write_file

        def write(workspace, expected, content):
            result = original(workspace, expected, content)
            self.gateway.stop_all()
            return result

        with patch.object(WindowsWorkspace, "write_file", write):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT status FROM change_sets").fetchone()[0], "partial")
        self.assert_original_limits()


@unittest.skipUnless(os.name == "nt", "Real Windows supervised processes required")
class LogicalProcessGatewayTests(LogicalToolFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_tool("process")

    async def test_real_approval_reservation_and_process_receipt_replay(self):
        prepared = self.prepare()
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        self.assert_original_limits()
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No second process")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 1)

    async def test_decision_without_consumption_never_starts_process(self):
        prepared = self.prepare()
        await self.approve(prepared, consume=False)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No consumed approval")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 0)

    async def test_per_call_timeout_stops_tree_without_a_run_deadline(self):
        program = ("import subprocess,sys,time; "
            "subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(60)']); "
            "print('ready',flush=True); time.sleep(60)")
        prepared = self.prepare({"command": {"mode": "direct", "executable": sys.executable,
            "argv": ["-I", "-c", program]}, "cwd": ".", "timeout_seconds": 1, "max_output_bytes": 4096})
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "failed")
        self.assert_original_limits()
        with self.db.snapshot() as reader:
            row = reader.execute("SELECT * FROM process_results").fetchone()
        observation = loads(row["observation"])
        self.assertTrue(observation["tree_stopped"] and observation["writers_drained"])
        self.assertEqual((observation["active_processes"], row["disposed"]), (0, 1))


@unittest.skipUnless(os.name == "nt", "Real Windows native tools required")
class LegacyInvocationDeadlineTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_gateway()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_budget_mode_keeps_original_invocation_deadline_bytes(self):
        deadline = self.runs.configuration(self.run["id"])["deadline_at"]
        result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        with self.db.snapshot() as reader:
            invocation = loads(reader.execute("SELECT invocation FROM tool_calls").fetchone()[0])
            self.assertEqual(invocation["deadline_at"], deadline)
            limits = read_run_limits(reader, self.run["id"])
            self.assertEqual((limits.mode, limits.deadline_at), ("budget.v1", deadline))


if __name__ == "__main__":
    unittest.main()
