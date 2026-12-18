"""Original B127 graph, A source ledger and retained preparation workers."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.role_preparation import compile_role_preparation_run_graph, StoppedRolePreparationReader
from devflow.context.meter import ByteEstimatePolicy
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.compaction_context import CompactionContextService, RegisteredCompactionContext
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.context import CapacityPolicy
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.runtime.ports.model import ModelBinding
from devflow.agent.state.role_preparation import ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.sources import RegisteredContext
from devflow.runtime.stopped_compaction import StoppedCompactionPreparation
from devflow.tools.validation import canonical_bytes
from tests.runtime.loop_limits_support import insert_loop_run
from tests.runtime.test_agent_runtime import AgentRuntimeFixture
from tests.runtime import test_logical_preparation as logical_support


class _StoppedCompactionFixture(AgentRuntimeFixture):
    history_padding = ""
    dispatch_timeout_seconds = 10
    graph_version = ROLE_PREPARATION_GRAPH_VERSION
    state_schema_version = ROLE_PREPARATION_STATE_VERSION
    adapter_version = "agent-runtime-test-v1"

    def setUp(self):
        self.setup_runtime()
        self.now = datetime.now(timezone.utc)
        self.history_ids, self.history_bytes = [], []
        request = {"text": "Inspect workspace", "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                "deadline_seconds": 600, "max_graph_steps": 30}}
        for index, status in enumerate(("failed", "cancelled")):
            origin = self.create_template(request, "history_" + str(index))
            content = (status + ": original unresolved work\n" + self.history_padding).encode()
            raw = self.store.publish_raw(origin["id"], content)
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, raw, kind="fixture", created_at=self.now.isoformat())
                tx.commit()
            projection = self.store.publish_projection(origin["id"], content, projection_rule_version=1,
                                                        source_artifact_id=raw.reference.artifact_id)
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, projection, kind="message_projection", created_at=self.now.isoformat())
                tx.execute("UPDATE runs SET status=?,finished_at=? WHERE id=?", (status, self.now.isoformat(), origin["id"]))
                message = {"id": "formal_" + str(index), "session_id": "third", "run_id": origin["id"],
                    "role": "assistant", "status": "final", "version": 1, "content_offset": len(content.decode()),
                    "created_at": self.now.isoformat(), "source_model_step_id": None, "source_attempt_id": None,
                    "source_input_entry_id": None, "based_input_seq": 0, "context_revision": 0,
                    "usage_class": "run_result", "superseded_reason": None}
                if index == 0 and not self.history_padding:
                    message["content"] = content.decode()
                else:
                    message.update(content_ref=projection.reference.artifact_id, content_hash=sha256(content).hexdigest())
                MessageRepository(self.db).create(tx, message)
                tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message["id"], origin["id"]))
                tx.commit()
            self.history_ids.append(message["id"])
            self.history_bytes.append(content)
        request["source_message_ids"] = self.history_ids
        template = self.create_template(request, "template")
        # Explicit new candidate Run storage fixture; no production profile is selected.
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=? WHERE id=?", (self.now.isoformat(), template["id"]))
            tx.commit()
        identifier = insert_loop_run(self.db, template["id"], max_loops=2, session_id="third",
            graph_version=self.graph_version, state_schema_version=self.state_schema_version)
        self.run = {"id": identifier, "workspace_id": "two"}
        with self.db.transaction() as tx:
            original = loads(tx.execute("SELECT input_snapshot FROM run_inputs WHERE run_id=?", (template["id"],)).fetchone()[0])
            message = MessageRepository(self.db).create(tx, dict(original["trigger_message"], id="loop_trigger", run_id=identifier))
            configuration = tx.execute("SELECT config_hash FROM run_configurations WHERE run_id=?", (identifier,)).fetchone()[0]
            content = canonical_bytes(dict(original, run_id=identifier, trigger_message=message, config_hash=configuration))
            tx.execute("INSERT INTO run_inputs VALUES(?,?,?,?,?)",
                       (identifier, message["id"], canonical_bytes(self.history_ids).decode(), content.decode(), sha256(content).hexdigest()))
            tx.execute("INSERT INTO run_source_messages SELECT ?,ordinal,source_message_id,source_version "
                       "FROM run_source_messages WHERE run_id=?", (identifier, template["id"]))
            tx.commit()
        self.identity = self.scheduler.schedule(identifier)
        self.tool_bindings, self.actor_tools = (), ()
        self.profile = {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
            "config_version": 1, "adapter_version": self.adapter_version, "capability_version": "text-only-v1"}
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile)
        self.capacity = CapacityPolicy(100000, 90000, 1000, 1000)
        self.policy = ByteEstimatePolicy(sha256(canonical_bytes(self.profile)).hexdigest(), "fixture-v1", 1, 1024, 32, 64)
        self.requests, self.transports, self.credential_reads = [], [], []
        self.configurations = SqliteProviderConfigurations(self.db)
        self.resolver = PersistentCredentialResolver(self.configurations, secret_reader=self.secret)
        self.requirements = PlanRequirements(frozenset({"explain"}),
            (AcceptanceCriterion("coherent", "semantic", "original_request"),), frozenset(), frozenset(), 4)
        self.loop_policy = LoopPolicy("fixture", 1, 20, 3, 3, 3, 3, 3, 3)
        self.segment_count = 0
        self.rebuild_runtime()
        specs = []
        for role in ("planner", "actor", "evaluator", "reporter"):
            publication = self.sources.prepare_exposure(identifier, model_profile=self.profile, role=role, tools=())
            with self.db.transaction() as tx:
                exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
                tx.commit()
            specs.append(FrozenModelDispatchSpec.create(run_id=identifier, provider_binding=self.binding,
                model_binding=self.model, role=role, tool_catalog=self.catalog, tool_exposure_ref=asdict(exposure.reference),
                max_output_tokens=1000, timeout_seconds=self.dispatch_timeout_seconds, streaming=False,
                capacity=self.capacity, estimate_policy=self.policy))
        self.runtime.configure(self.identity, requirements=self.requirements, loop_policy=self.loop_policy, dispatches=tuple(specs))

    def create_template(self, request, key):
        prepared = self.service.prepare("third", request, binding=self.binding, catalog=self.catalog,
            graph_version="runtime-fixture-v1", state_schema_version=1, capabilities=frozenset())
        return self.service.create("third", request, idempotency_key=key, prepared=prepared)

    async def resolve_model_retry(self, *args):
        raise AssertionError("This source preparation fixture never enters model retry")

    def driver_factory(self, identity):
        compiled = compile_role_preparation_run_graph(self.runtime, self.saver,
            logical_runtime=self.runtime, retry_resolver=self, max_tool_calls=1)
        self.driver = DurableGraphAdapter(compiled, self.saver, identity)
        self.addAsyncCleanup(self.stop_driver, self.driver)
        return self.driver

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "role.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory, human=self.human,
            inputs=self.runtime.inputs, role_preparation_reader=StoppedRolePreparationReader)
        self.position = await self.coordinator.start(self.identity, self.segment(), {"identity": asdict(self.identity),
            "trigger_ref": "loop_trigger", "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        for _ in range(6):
            if self.position.next_nodes == ("prepare_role",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("prepare_role",))
        self.origin = self.position
        await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("model",))
        self.contexts = CompactionContextService(self.runtime)
        self.preparation = StoppedCompactionPreparation(self.coordinator, self.contexts)

    def rows(self, *tables):
        with self.db.snapshot() as connection:
            return {table: [tuple(row) for row in connection.execute(f"SELECT rowid,* FROM {table} ORDER BY rowid")]
                    for table in tables}

    async def prepare_original(self):
        return await self.preparation.prepare_original(self.position)

    async def original_units(self):
        original = await self.prepare_original()
        self.assertIsInstance(original, RegisteredContext)
        manifest = loads(self.store.read_internal(original.manifest_ref, run_id=self.identity.run_id))
        units = tuple(unit["unit_id"] for unit in manifest["units"]
                      if unit["source_ids"] in ([item] for item in self.history_ids))
        self.assertEqual(len(units), 2)
        return original, units


class StoppedCompactionTests(_StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    async def test_actual_role_boundary_registers_and_reenters_without_graph_or_model_writes(self):
        before = self.rows("runs", "workspace_claims", "graph_segments", "agent_role_requests", "model_steps", "model_attempts")
        original, units = await self.original_units()
        result = await self.preparation.prepare_compaction(self.position, unit_ids=units)
        self.assertIsInstance(result, RegisteredCompactionContext)
        self.assertEqual(result.context.guard.sources[1:],
                         tuple(source for source in original.guard.sources if source.source_id in self.history_ids))
        self.preparation = StoppedCompactionPreparation(self.coordinator, CompactionContextService(self.runtime))
        with patch.object(self.runtime, "_build", side_effect=AssertionError("rebuild")), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("republish")):
            self.assertEqual(await self.prepare_original(), original)
            self.assertEqual(await self.preparation.prepare_compaction(self.position, unit_ids=units), result)
        with self.assertRaises(IdempotencyConflict):
            await self.preparation.prepare_compaction(self.position, unit_ids=units[:1])
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(await self.preparation.prepare_compaction(self.position, unit_ids=units), result)
        self.assertEqual(before, self.rows(*before))
        self.assertEqual(await self.driver.inspect(), self.position)
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))

    async def test_real_logical_limit_reuses_receipt_before_context_material_or_new_step(self):
        for identifier in ("previous_one", "previous_two"):
            request = logical_support.LogicalPreparationTests.role_request(self, identifier)
            await self.runtime.prepare_logical_model_step(self.identity, request)
        before = self.rows("model_steps", "model_attempts", "generic_context_assemblies", "artifacts", "graph_segments")
        with patch.object(self.runtime, "_build", side_effect=AssertionError("build past limit")), \
                patch.object(self.contexts, "prepare", side_effect=AssertionError("compactor past limit")):
            result = await self.prepare_original()
            self.assertIsInstance(result, ModelLoopLimit)
            self.assertEqual((result.consumed_loops, result.max_loops), (2, 2))
            self.assertEqual(await self.preparation.prepare_compaction(self.position, unit_ids=("unused",)), result)
        self.assertEqual(self.rows(*before), before)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts WHERE scope='logical_step:loop'").fetchone()[0], 3)
        self.assertEqual((self.requests, self.credential_reads), ([], []))

    async def test_original_role_and_segment_binding_are_required_before_source_io(self):
        with self.db.transaction() as tx:
            role = dict(tx.execute("SELECT * FROM agent_role_requests WHERE run_id='loop'").fetchone())
            segment = dict(tx.execute("SELECT * FROM graph_segments WHERE run_id='loop' ORDER BY rowid DESC LIMIT 1").fetchone())
            tx.execute("DROP TRIGGER immutable_agent_role_request")
            tx.execute("DROP TRIGGER immutable_graph_segment_binding")
            tx.commit()
        changes = [("agent_role_requests", role, field, value) for field, value in (
            ("origin", "{}"), ("purpose_ref", "other_trigger"), ("plan_step_id", "other_step"),
            ("based_input_seq", 1), ("context_revision", 1))]
        changes.append(("graph_segments", segment, "request", "{}"))
        with patch.object(self.contexts.preparation, "prepare_original_context", side_effect=AssertionError("unbound I/O")):
            for table, row, field, value in changes:
                with self.subTest(table=table, field=field):
                    with self.db.transaction() as tx:
                        tx.execute(f"UPDATE {table} SET {field}=? WHERE id=?", (value, row["id"]))
                        tx.commit()
                    try:
                        with self.assertRaises(AdmissionDenied):
                            await self.prepare_original()
                    finally:
                        with self.db.transaction() as tx:
                            tx.execute(f"UPDATE {table} SET {field}=? WHERE id=?", (row[field], row["id"]))
                            tx.commit()
        self.assertIsInstance(await self.prepare_original(), RegisteredContext)

    async def test_current_input_and_pause_refuse_original_boundary_without_source_io(self):
        before = self.rows("generic_context_assemblies")
        with patch.object(self.contexts.preparation, "prepare_original_context", side_effect=AssertionError("stale I/O")):
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET pause_status='requested' WHERE id='loop'")
                tx.commit()
            with self.assertRaises(AdmissionDenied):
                await self.prepare_original()
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET pause_status='active' WHERE id='loop'")
                tx.commit()
            self.runtime.inputs.guidance("loop", {"kind": "guidance", "text": "Changed requirement"}, idempotency_key="changed")
            with self.assertRaises(AdmissionDenied):
                await self.prepare_original()
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(self.rows(*before), before)

    async def test_passive_and_repeated_owner_cancellation_keep_actual_worker_and_ingress(self):
        entered, release = Event(), Event()
        build = self.runtime._build

        def blocked(*args):
            entered.set()
            if not release.wait(20):
                raise AssertionError("Test release missing")
            return build(*args)

        with patch.object(self.runtime, "_build", side_effect=blocked):
            caller = asyncio.create_task(self.prepare_original())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                original_task, = self.coordinator._runs[self.identity].reads
                before = self.rows("graph_segments", "model_steps", "model_attempts")
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                for _ in range(2):
                    original_task.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(original_task.done())
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "must_not_advance")
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Ingress opened during the original worker")
                self.assertEqual(self.rows(*before), before)
            finally:
                release.set()
                if not caller.done():
                    await asyncio.gather(caller, return_exceptions=True)
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.shield(original_task)
        self.assertIsInstance(await self.prepare_original(), RegisteredContext)
        self.coordinator.capture_idle()
        with self.health.lifecycle.hold_ingress() as held:
            held.require_held()

    async def test_stop_joins_preparation_and_refuses_post_stop_result(self):
        entered, release = Event(), Event()
        build = self.runtime._build
        before = len(self.rows("generic_context_assemblies")["generic_context_assemblies"])

        def blocked(*args):
            entered.set()
            if not release.wait(20):
                raise AssertionError("Test release missing")
            return build(*args)

        with patch.object(self.runtime, "_build", side_effect=blocked):
            caller = asyncio.create_task(self.prepare_original())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                self.coordinator.signal_stop(self.identity)
                self.assertFalse(await self.coordinator.drain_run(self.identity, timeout=0.02))
                self.assertFalse(caller.done())
            finally:
                release.set()
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
                await caller
        self.assertTrue(await self.coordinator.drain_run(self.identity))
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(len(self.rows("generic_context_assemblies")["generic_context_assemblies"]), before + 1)

    async def test_original_sql_fault_survives_repeated_owner_cancel_and_seals_coordinator(self):
        entered, release = Event(), Event()

        def broken(*args):
            entered.set()
            if not release.wait(20):
                raise AssertionError("Test release missing")
            with self.db.snapshot() as connection:
                connection.execute("SELECT * FROM missing_compaction_source")

        with patch.object(self.runtime, "_build", side_effect=broken):
            caller = asyncio.create_task(self.prepare_original())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                original_task, = self.coordinator._runs[self.identity].reads
                for _ in range(2):
                    original_task.cancel()
                    await asyncio.sleep(0)
                self.assertFalse(original_task.done())
            finally:
                release.set()
            with self.assertRaises(sqlite3.OperationalError):
                await caller
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertEqual(self.rows("model_steps")["model_steps"], [])

    async def test_explicit_reader_and_original_scheduler_are_required(self):
        with patch.object(self.coordinator, "_role_preparation_reader", None), \
                patch.object(self.runtime, "_build", side_effect=AssertionError("missing reader I/O")):
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ROLE_PREPARATION_READER_REQUIRED"):
                await self.prepare_original()
        with patch.object(self.contexts, "scheduler", object()):
            with self.assertRaises(ValueError):
                StoppedCompactionPreparation(self.coordinator, self.contexts)

    async def test_initial_and_final_proof_cancel_join_actual_sqlite_query(self):
        inspect = StoppedRolePreparationReader.inspect_role_preparation
        for blocked_phase in (1, 2):
            entered, release = Event(), Event()
            phase = [0]

            async def inspecting(reader, expected):
                phase[0] += 1
                return await inspect(reader, expected)

            def trace(sql):
                if phase[0] == blocked_phase and not entered.is_set() and "SELECT" in sql and "checkpoints" in sql:
                    entered.set()
                    release.wait(20)

            with self.subTest(phase=blocked_phase), \
                    patch.object(StoppedRolePreparationReader, "inspect_role_preparation", new=inspecting):
                await self.saver.conn.set_trace_callback(trace)
                caller = asyncio.create_task(self.prepare_original())
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                    self.assertTrue(self.saver.driver_active(self.identity.graph_thread_id))
                    owner, = self.coordinator._runs[self.identity].reads
                    for _ in range(2):
                        owner.cancel()
                        await asyncio.sleep(0)
                        self.assertFalse(owner.done())
                    with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                        self.coordinator.capture_idle()
                    with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                        with self.health.lifecycle.hold_ingress():
                            self.fail("Proof query lost its owner")
                    with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                        await self.coordinator.advance(self.position, "proof_query_busy")
                finally:
                    release.set()
                    result, = await asyncio.gather(caller, return_exceptions=True)
                    await self.saver.conn.set_trace_callback(None)
                self.assertIsInstance(result, asyncio.CancelledError)
                self.assertFalse(self.saver.driver_active(self.identity.graph_thread_id))
                self.coordinator.capture_idle()
        self.assertIsInstance(await self.prepare_original(), RegisteredContext)

    async def test_prepared_task_cannot_reopen_compaction_boundary(self):
        await self.prepare_original()
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM agent_role_requests WHERE run_id='loop'").fetchone()
            request = ModelRoleRequest(row["id"], row["role"], row["purpose_ref"])
        await self.runtime.prepare_logical_model_step(self.identity, request)
        with patch.object(self.contexts.preparation, "prepare_original_context", side_effect=AssertionError("prepared I/O")):
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ROLE_MODEL_ALREADY_PREPARED"):
                await self.prepare_original()
