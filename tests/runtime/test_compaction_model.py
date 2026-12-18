"""Actual state9 graph and source ledger; compactor dispatch stays disabled."""

import asyncio
from dataclasses import asdict, replace
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from langgraph.errors import NodeCancelledError

from contracts.validation import loads
from devflow.agent.compaction_run import compile_compaction_run_graph
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.logical_model import preparation
from devflow.agent.role_preparation import StoppedRolePreparationReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.accounting import read_loop_accounting
from devflow.runtime.compaction_context import CompactionContextService
from devflow.runtime.compaction_model import ActiveCompactionPreparation
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.runtime.stopped_compaction import StoppedCompactionPreparation
from tests.runtime import test_stopped_compaction as support
from tests.runtime import test_logical_preparation as logical_support


class CompactionModelTests(support._StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    graph_version = COMPACTION_GRAPH_VERSION
    state_schema_version = COMPACTION_STATE_VERSION
    gateway_protocol = ModelProtocol.ATTEMPT_V1
    adapter_version = "langchain_attempt_v1"

    def driver_factory(self, identity):
        graph = compile_compaction_run_graph(self.runtime, self.saver, logical_runtime=self.runtime,
            retry_resolver=self, compaction_runtime=self.active, max_tool_calls=1)
        self.driver = DurableGraphAdapter(graph, self.saver, identity)
        self.addAsyncCleanup(self.stop_driver, self.driver)
        return self.driver

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "compactor.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory, human=self.human,
            inputs=self.runtime.inputs, role_preparation_reader=StoppedRolePreparationReader)
        self.active = ActiveCompactionPreparation(self.coordinator, self.runtime)
        self.position = await self.coordinator.start(self.identity, self.segment(), {"identity": asdict(self.identity),
            "trigger_ref": "loop_trigger", "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        for _ in range(7):
            if self.position.next_nodes == ("compaction_route",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("compaction_route",))
        self.contexts = CompactionContextService(self.runtime)
        self.preparation = StoppedCompactionPreparation(self.coordinator, self.contexts)

    async def register_request(self):
        original, units = await self.original_units()
        request = await self.preparation.prepare_request(self.position, unit_ids=units)
        self.assertIsInstance(request, CompactionRequest)
        self.assertEqual(self.rows("model_steps")["model_steps"], [])
        return original, request

    async def at_child(self, node):
        for _ in range(4):
            if self.position.tasks and self.position.tasks[-1].node == node:
                return self.position
            await self.next_segment()
        self.fail(f"Did not reach compactor {node}: {self.position}")

    def logical_receipt(self, request):
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("logical_step:" + self.identity.run_id, request.summary_request.request_id)).fetchall()
        self.assertEqual(len(rows), 1)
        return preparation(loads(rows[0][0])["preparation"])

    def assert_no_model_send(self):
        self.assertEqual(self.rows("model_attempts")["model_attempts"], [])
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))

    def accounting(self):
        with self.db.snapshot() as connection:
            return read_loop_accounting(connection, self.identity.run_id)

    async def test_original_compactor_counts_once_and_actual_request_once_stays_closed(self):
        _, request = await self.register_request()
        await self.at_child("prepare_model_step")
        self.assertEqual(self.rows("model_steps")["model_steps"], [])
        await self.at_child("request_once")
        result = self.logical_receipt(request)
        self.assertIsInstance(result, PreparedLogicalModel)
        self.assertEqual((result.ordinal, result.max_loops, result.request), (1, 2, request.summary_request))
        self.assertEqual((result.step.input_ref, result.step.input_sha256),
                         (request.context_ref.artifact_id, request.context_ref.sha256))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_steps WHERE role='compactor'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_role_requests WHERE role='compactor'").fetchone()[0], 0)
            events = connection.execute("SELECT payload FROM run_events WHERE run_id='loop' AND type='accounting.updated'").fetchall()
            self.assertEqual(loads(events[-1][0])["consumed"]["logical_steps"], 1)
        self.assert_no_model_send()
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_DISPATCH_NOT_ENABLED"):
            await self.next_segment()
        self.assert_no_model_send()
        self.assertEqual(self.logical_receipt(request), result)

    async def test_rebuilt_sources_and_gateway_reuse_original_active_preparation_receipt(self):
        _, request = await self.register_request()
        await self.at_child("prepare_model_step")
        prepare = self.active.prepare_compaction_step
        seen = []

        async def twice(identity, original):
            first = await prepare(identity, original)
            before = self.rows("model_steps", "model_attempts", "command_receipts", "run_events", "artifacts")
            self.rebuild_runtime()
            rebuilt = ActiveCompactionPreparation(self.coordinator, self.runtime)
            with patch.object(self.runtime, "_build", side_effect=AssertionError("rebuilt original input")), \
                    patch.object(self.store, "publish_raw", side_effect=AssertionError("republished original input")):
                second = await rebuilt.prepare_compaction_step(identity, original)
            self.assertEqual(first, second)
            self.assertEqual(self.rows(*before), before)
            seen.append(second)
            return second

        with patch.object(self.active, "prepare_compaction_step", side_effect=twice):
            await self.at_child("request_once")
        self.assertEqual(seen, [self.logical_receipt(request)])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assert_no_model_send()

    async def test_no_registration_keeps_the_ordinary_original_model_path(self):
        facts = await StoppedRolePreparationReader(self.driver).inspect_role_preparation(self.position)
        with patch.object(self.active, "prepare_compaction_step", side_effect=AssertionError("unselected compactor")):
            await self.at_child("request_once")
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT request_id,role FROM model_steps WHERE run_id='loop'").fetchall()
            self.assertEqual([tuple(row) for row in rows], [(facts.request.request_id, "planner")])
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_model_requests").fetchone()[0], 0)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assert_no_model_send()

    async def test_registered_summary_returns_typed_limit_after_two_original_steps(self):
        _, request = await self.register_request()
        for identifier in ("previous_one", "previous_two"):
            prior = logical_support.LogicalPreparationTests.role_request(self, identifier)
            await self.runtime.prepare_logical_model_step(self.identity, prior)
        before = self.rows("model_steps", "model_attempts", "artifacts", "generic_context_assemblies")
        for _ in range(5):
            if self.position.next_nodes == ("compaction_limit",):
                break
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("compaction_limit",))
        result = self.logical_receipt(request)
        self.assertIsInstance(result, ModelLoopLimit)
        self.assertEqual((result.request, result.consumed_loops, result.max_loops), (request.summary_request, 2, 2))
        proof = await self.driver.inspect_compaction_result(self.position)
        self.assertEqual((proof.request, proof.preparation, proof.outcome), (request, result, None))
        self.assertEqual(self.rows(*before), before)
        self.assert_no_model_send()

    async def test_missing_active_driver_and_tampered_complete_request_are_refused(self):
        _, request = await self.register_request()
        before = self.rows("model_steps", "command_receipts")
        for action in (self.active.load_compaction_request(self.identity, request.original_request),
                       self.active.prepare_compaction_step(self.identity, request)):
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
                await action
        self.assertEqual(self.rows(*before), before)
        await self.at_child("prepare_model_step")
        prepare = self.active.prepare_compaction_step

        async def checked(identity, original):
            for invalid in (replace(original, decision_ref="different_receipt"),
                    replace(original, context_ref=replace(original.context_ref, size_bytes=original.context_ref.size_bytes + 1)),
                    replace(original, binding_sha256="0" * 64)):
                with self.assertRaises(ValueError):
                    await prepare(identity, invalid)
                self.assertEqual(self.rows(*before), before)
            return await prepare(identity, original)

        with patch.object(self.active, "prepare_compaction_step", side_effect=checked):
            await self.at_child("request_once")
        self.assertEqual(self.logical_receipt(request).ordinal, 1)
        self.assert_no_model_send()

    async def test_changed_current_source_refuses_preparation_without_counting(self):
        _, request = await self.register_request()
        await self.at_child("prepare_model_step")
        before = self.rows("model_steps", "model_attempts", "command_receipts")
        prepare = self.active.prepare_compaction_step

        async def changed(identity, original):
            self.runtime.inputs.guidance("loop", {"kind": "guidance", "text": "New original requirement"},
                                         idempotency_key="compactor_source_changed")
            return await prepare(identity, original)

        with patch.object(self.active, "prepare_compaction_step", side_effect=changed):
            with self.assertRaises(AdmissionDenied):
                await self.next_segment()
        self.assertEqual(self.rows("model_steps", "model_attempts"),
                         {key: before[key] for key in ("model_steps", "model_attempts")})
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("logical_step:loop", request.summary_request.request_id)).fetchone())
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_no_model_send()

    async def _assert_atomic_failure(self, method):
        _, request = await self.register_request()
        await self.at_child("prepare_model_step")
        before = self.rows("model_steps", "model_attempts", "budget_accounts")
        original = getattr(SqliteUnitOfWork, method)
        reached = []

        def broken(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            is_summary = (args[0] == "logical_step:loop" and args[1] == request.summary_request.request_id
                          if method == "store_receipt" else
                          tx.execute("SELECT 1 FROM model_steps WHERE role='compactor'").fetchone() is not None)
            if is_summary:
                reached.append(True)
                tx.execute("SELECT * FROM missing_compactor_atomic_source")
            return result

        with patch.object(SqliteUnitOfWork, method, broken):
            with self.assertRaises(sqlite3.OperationalError):
                await self.next_segment()
        self.assertEqual(reached, [True])
        self.assertEqual(self.rows(*before), before)
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("logical_step:loop", request.summary_request.request_id)).fetchone())
            payloads = [loads(row[0]) for row in connection.execute(
                "SELECT payload FROM run_events WHERE run_id='loop' AND type='accounting.updated'")]
            self.assertTrue(all(item["consumed"]["logical_steps"] == 0 for item in payloads))
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_no_model_send()

    async def test_receipt_sql_failure_rolls_back_step_and_seals_original_owner(self):
        await self._assert_atomic_failure("store_receipt")

    async def test_accounting_sql_failure_rolls_back_step_and_receipt(self):
        await self._assert_atomic_failure("append_accounting_events")

    async def test_passive_waiter_and_repeated_read_owner_cancel_keep_actual_worker(self):
        await self.register_request()
        await self.at_child("prepare_model_step")
        entered, release = Event(), Event()
        prepare = self.active._prepare

        def blocked(*args):
            entered.set()
            if not release.wait(20):
                raise AssertionError("Original worker release missing")
            return prepare(*args)

        async def wait(original):
            return await asyncio.shield(original)

        with patch.object(self.active, "_prepare", side_effect=blocked):
            operation = asyncio.create_task(self.next_segment())
            caller = asyncio.create_task(wait(operation))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                self.assertFalse(operation.done())
                for _ in range(2):
                    owner.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "compactor_worker_busy")
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Worker lost its ingress ownership")
                self.assertEqual(self.accounting()["consumed"]["logical_steps"], 0)
                self.assert_no_model_send()
            finally:
                release.set()
                results = await asyncio.gather(operation, caller, return_exceptions=True)
            self.assertIsInstance(results[0], NodeCancelledError)
            self.assertTrue(owner.cancelled())
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_no_model_send()
