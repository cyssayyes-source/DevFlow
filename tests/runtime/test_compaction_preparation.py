"""Original context registration and logical limit before a compactor is enabled."""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import sqlite3
from typing import Any, TypedDict
import unittest
from unittest.mock import patch

from langgraph.graph import END, StateGraph

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import encode_graph_document
from devflow.context.builder import ContextError
from devflow.context.compaction_input import CompactionInputError, prepare_compaction_data
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_preparation import CompactionPreparationService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.context.ports import CapacityPolicy
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.application.common.errors import StorageError
from devflow.runtime.sources import RegisteredContext
from tests.runtime import test_logical_preparation as support
from tests.runtime import test_compaction_selection as selection_support


class OriginalContextPreparationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = support.LogicalPreparationTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.setUp()
        self.service = CompactionPreparationService(self.f.runtime)
        self.request = self.f.role_request("original_context_request")

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def facts(self):
        with self.f.db.snapshot() as connection:
            return {name: [tuple(row) for row in connection.execute(f"SELECT rowid,* FROM {name} ORDER BY rowid")]
                    for name in ("runs", "workspace_claims", "model_steps", "model_attempts", "run_events",
                                 "command_receipts", "generic_context_assemblies")}

    def prepare(self):
        return self.service.prepare_original_context(self.f.identity, self.request)

    async def test_context_reentry_does_not_count_task_or_change_its_later_original_input(self):
        before = self.facts()
        context = self.prepare()
        self.assertIsInstance(context, RegisteredContext)
        after = self.facts()
        self.assertEqual(len(after.pop("generic_context_assemblies")), 1)
        before.pop("generic_context_assemblies")
        self.assertEqual(after, before)
        self.assertEqual(self.f.counts()[0:3], (0, 0, 0))
        self.service = CompactionPreparationService(self.f.runtime)
        with patch.object(self.f.runtime, "_build", side_effect=AssertionError("rebuild")):
            self.assertEqual(self.prepare(), context)
            original = await self.f.prepare(self.request)
        self.assertEqual(original.ordinal, 1)
        self.assertEqual(original.step.input_ref, context.input_ref.artifact_id)
        self.assertEqual(original.step.input_sha256, context.input_ref.sha256)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_MODEL_ALREADY_PREPARED"):
            self.prepare()
        self.assertEqual((self.f.requests, self.f.credential_reads), ([], []))

    async def test_exhausted_loop_returns_original_limit_without_new_context_or_step(self):
        await self.f.prepare(self.f.role_request("first"))
        await self.f.prepare(self.f.role_request("second"))
        before = self.f.counts()
        with patch.object(self.f.runtime, "_build", side_effect=AssertionError("build at limit")):
            limit = self.prepare()
            self.assertIsInstance(limit, ModelLoopLimit)
            self.assertEqual(limit.consumed_loops, limit.max_loops)
            self.assertEqual(self.prepare(), limit)
        self.assertEqual(self.f.counts(), (before[0], before[1] + 1, *before[2:]))
        self.assertEqual((self.f.requests, self.f.credential_reads), ([], []))

    async def test_pause_after_context_registration_rejects_return_without_count_or_rewrite(self):
        build = self.f.runtime._build

        def pause(*args):
            build(*args)
            with self.f.db.transaction() as tx:
                tx.execute("UPDATE runs SET pause_status='requested' WHERE id=?", (self.f.run["id"],))
                tx.commit()

        with patch.object(self.f.runtime, "_build", side_effect=pause):
            with self.assertRaises(AdmissionDenied):
                self.prepare()
        self.assertEqual(self.f.counts()[0:3], (0, 0, 0))
        self.assertEqual(self.f.health.snapshot().status, "healthy")
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE runs SET pause_status='active' WHERE id=?", (self.f.run["id"],))
            tx.commit()
        with patch.object(self.f.runtime, "_build", side_effect=AssertionError("original replaced")):
            self.assertIsInstance(self.prepare(), RegisteredContext)

    async def test_another_step_registered_during_build_is_not_a_reserved_summary_slot(self):
        build = self.f.runtime._build
        other = self.f.role_request("other_request")
        arguments = self.f.registered_arguments(other)

        def competing(*args):
            build(*args)
            self.f.gateway.register_logical_step(self.f.identity, other, arguments[0], **arguments[1])

        with patch.object(self.f.runtime, "_build", side_effect=competing):
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_CONTEXT_CHANGED"):
                self.prepare()
        self.assertEqual(self.f.counts()[0:3], (1, 1, 0))
        with self.f.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM model_steps WHERE request_id=?",
                                                 (self.request.request_id,)).fetchone())
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_pending_original_segment_refuses_before_context_io(self):
        self.f.scheduler.reserve(self.f.identity, segment_id="pending_source_context", operation="start",
                                 request={"original_fixture": True})
        before = self.f.counts()
        with patch.object(self.f.runtime, "_build", side_effect=AssertionError("pending context")):
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_UNSETTLED_HISTORY"):
                self.prepare()
        self.assertEqual(self.f.counts(), before)
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_corrupt_registered_hash_faults_shared_owner_without_new_step(self):
        self.prepare()
        with self.f.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_generic_context_assembly")
            tx.execute("UPDATE generic_context_assemblies SET manifest_hash=? WHERE assembly_id=?",
                       ("0" * 64, self.request.request_id))
            tx.commit()
        with self.assertRaises(StorageError):
            self.prepare()
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(self.f.counts()[0:3], (0, 0, 0))
        self.assertEqual((self.f.requests, self.f.credential_reads), ([], []))


class _ContextBoundary(TypedDict, total=False):
    identity: dict[str, Any]
    trigger_ref: str
    input_cursor: dict[str, int]
    role_request: dict[str, str]


class _HistoricalContextFixture:
    def setUp(self):
        self.f = selection_support.CompactionSelectionTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        self.f.setUp()
        self.service = CompactionPreparationService(self.f.runtime)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def prepare_history(self):
        f = self.f

        async def role(state):
            request = await f.runtime.prepare_role_request(f.identity, "planner", state["trigger_ref"], None)
            return {"role_request": asdict(request)}

        async def unsent(state):
            raise AssertionError("This explicit source-boundary fixture never dispatches a model")

        def factory(identity):
            graph = StateGraph(_ContextBoundary)
            graph.add_node("prepare_role", role)
            graph.add_node("model_boundary", unsent)
            graph.set_entry_point("prepare_role")
            graph.add_edge("prepare_role", "model_boundary")
            graph.add_edge("model_boundary", END)
            compiled = graph.compile(checkpointer=f.saver, interrupt_before=["prepare_role", "model_boundary"])
            f.driver = DurableGraphAdapter(compiled, f.saver, identity)
            self.addAsyncCleanup(f.stop_driver, f.driver)
            return f.driver

        f.driver_factory = factory
        await f.open_graph()
        self.assertEqual(f.position.next_nodes, ("prepare_role",))
        origin = f.position
        await f.next_segment()
        self.assertEqual(f.position.next_nodes, ("model_boundary",))
        with f.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM agent_role_requests WHERE run_id=?", (f.run["id"],)).fetchone()
            request = ModelRoleRequest(row["id"], row["role"], row["purpose_ref"])
            self.assertEqual(loads(row["origin"]), loads(encode_graph_document(origin)))
            self.assertEqual(connection.execute("SELECT count(*) FROM model_steps").fetchone()[0], 0)
        position = await f.driver.inspect()
        original = self.service.prepare_original_context(f.identity, request)
        self.assertIsInstance(original, RegisteredContext)
        with f.db.snapshot() as connection:
            manifest = loads(connection.execute("SELECT manifest FROM generic_context_assemblies WHERE assembly_id=?",
                                                 (request.request_id,)).fetchone()[0])
        units = tuple(unit["unit_id"] for unit in manifest["units"] if unit["source_ids"] in
                      ([identifier] for identifier in f.history_ids))
        return request, original, units, position


class HistoricalContextPreparationTests(_HistoricalContextFixture, unittest.IsolatedAsyncioTestCase):
    async def test_actual_role_origin_stops_before_model_then_selects_original_history(self):
        f = self.f
        request, original, units, position = await self.prepare_history()
        selected = self.service.selections.select(f.identity, request, unit_ids=units)
        self.assertEqual(tuple(item.original for item in selected.originals), tuple(f.history_bytes))
        self.assertEqual(tuple(item.origin_status for item in selected.selection.units), ("failed", "cancelled"))
        self.assertEqual(selected.selection.input_ref, original.input_ref)
        self.assertEqual(await f.driver.inspect(), position)
        with f.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_steps").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        step = await f.runtime.prepare_model_step(f.identity, request)
        self.assertEqual((step.input_ref, step.input_sha256), (original.input_ref.artifact_id, original.input_ref.sha256))
        self.assertEqual((f.requests, f.credential_reads), ([], []))


class MaterialPreparationTests(_HistoricalContextFixture, unittest.IsolatedAsyncioTestCase):
    def receipts(self):
        with self.f.db.snapshot() as connection:
            return [tuple(row) for row in connection.execute(
                "SELECT * FROM command_receipts WHERE scope=? ORDER BY rowid",
                ("compaction_material:" + self.f.identity.run_id,))]

    async def test_original_terminal_facts_reconstruct_without_prose_duplication_or_model_work(self):
        f = self.f
        request, context, units, position = await self.prepare_history()
        before = f.facts()
        result = self.service.prepare_material(f.identity, request, unit_ids=units)
        self.assertEqual(result.original.input_ref, context.input_ref)
        self.assertEqual(tuple(item.text.encode() for item in result.material.excerpts), tuple(f.history_bytes))
        self.assertEqual(tuple(item.kind for item in result.material.excerpts), ("formal_result", "formal_result"))
        self.assertEqual(tuple(item.kind for item in result.facts), ("FormalResultMetadata",) * 2)
        for fact, unit in zip(result.facts, result.original.units, strict=True):
            metadata = loads(fact.content)["result"]
            self.assertEqual(metadata["source_run_id"], unit.origin_run_id)
            self.assertEqual(metadata["source_run_status"], unit.origin_status)
            self.assertEqual(metadata["session_id"], result.original.session_id)
            self.assertEqual(metadata["source"], asdict(unit.source))
            self.assertNotIn("content", metadata)
        self.assertEqual([loads(item.content)["result"]["source_run_status"] for item in result.facts],
                         ["failed", "cancelled"])
        self.assertEqual(result.data.sha256, sha256(result.data.content).hexdigest())
        with f.db.snapshot() as connection:
            receipt = loads(connection.execute("SELECT response_body FROM command_receipts WHERE scope=?",
                ("compaction_material:" + f.identity.run_id,)).fetchone()[0])
        self.assertEqual(receipt["sha256"], result.sha256)
        self.assertEqual(receipt["data"]["sha256"], result.data.sha256)
        self.assertEqual(receipt["data"]["size_bytes"], len(result.data.content))
        self.assertNotIn("content", receipt["data"])
        original_receipts = self.receipts()
        self.service = CompactionPreparationService(f.runtime)
        self.assertEqual(self.service.prepare_material(f.identity, request, unit_ids=units), result)
        self.assertEqual(self.receipts(), original_receipts)
        self.assertEqual(f.facts(), before)
        self.assertEqual(await f.driver.inspect(), position)
        self.assertEqual((f.requests, f.credential_reads), ([], []))

    async def test_source_invalidation_during_material_build_rejects_before_commit(self):
        f = self.f
        request, _, units, position = await self.prepare_history()

        def changed(**kwargs):
            result = prepare_compaction_data(**kwargs)
            with f.db.transaction() as tx:
                f.sources.invalidate(tx, run_id=f.identity.run_id, source_id=f.history_ids[0],
                    expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=f.now)
                tx.commit()
            return result

        with patch("devflow.application.context.compaction_material.prepare_compaction_data", side_effect=changed):
            with self.assertRaises(AdmissionDenied):
                self.service.prepare_material(f.identity, request, unit_ids=units)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(await f.driver.inspect(), position)
        self.assertEqual(f.health.snapshot().status, "healthy")

    async def test_pause_during_material_build_retains_ingress_and_refuses_material(self):
        f = self.f
        request, _, units, _ = await self.prepare_history()

        def paused(**kwargs):
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                with f.health.lifecycle.hold_ingress():
                    self.fail("material owner was lost")
            result = prepare_compaction_data(**kwargs)
            with f.db.transaction() as tx:
                tx.execute("UPDATE runs SET pause_status='requested' WHERE id=?", (f.identity.run_id,))
                tx.commit()
            return result

        with patch("devflow.application.context.compaction_material.prepare_compaction_data", side_effect=paused):
            with self.assertRaisesRegex(AdmissionDenied, "PAUS"):
                self.service.prepare_material(f.identity, request, unit_ids=units)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(f.health.snapshot().status, "healthy")
        with f.health.lifecycle.hold_ingress() as hold:
            hold.require_held()

    async def test_corrupt_material_receipt_is_a_source_fault_without_replacement(self):
        f = self.f
        request, _, units, _ = await self.prepare_history()
        self.service.prepare_material(f.identity, request, unit_ids=units)
        with f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=?",
                       ("compaction_material:" + f.identity.run_id,))
            tx.commit()
        before, receipt = f.facts(), self.receipts()
        with self.assertRaisesRegex(StorageError, "COMPACTION_MATERIAL_CORRUPT"):
            self.service.prepare_material(f.identity, request, unit_ids=units)
        self.assertEqual(f.facts(), before)
        self.assertEqual(self.receipts(), receipt)
        self.assertEqual(f.health.snapshot().status, "storage_fault")

    async def test_material_receipt_write_fault_rolls_back_without_changing_original_sources(self):
        f = self.f
        request, _, units, _ = await self.prepare_history()
        before = f.facts()
        store = SqliteUnitOfWork.store_receipt

        def failed(tx, scope, *args, **kwargs):
            result = store(tx, scope, *args, **kwargs)
            if scope.startswith("compaction_material:"):
                tx.execute("SELECT * FROM missing_material_commit")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", new=failed):
            with self.assertRaises(sqlite3.DatabaseError):
                self.service.prepare_material(f.identity, request, unit_ids=units)
        self.assertEqual(f.facts(), before)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(f.health.snapshot().status, "storage_fault")


class MaterialCapacityTests(_HistoricalContextFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        create = MessageRepository.create

        def large(repository, tx, message):
            if message["id"] == "formal_0":
                message = dict(message, content="Original failed result " + "\U00020000" * 16_000)
                message["content_offset"] = len(message["content"])
            return create(repository, tx, message)

        with patch.object(MessageRepository, "create", new=large):
            super().setUp()

    async def test_real_oversized_data_is_refused_whole_without_clipping_or_storage_fault(self):
        f = self.f
        request, _, units, position = await self.prepare_history()
        before = f.facts()
        with self.assertRaises(CompactionInputError):
            self.service.prepare_material(f.identity, request, unit_ids=units)
        self.assertEqual(f.facts(), before)
        self.assertEqual(await f.driver.inspect(), position)
        with f.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM command_receipts WHERE scope=?",
                              ("compaction_material:" + f.identity.run_id,)).fetchone())
        self.assertEqual((f.requests, f.credential_reads), ([], []))
        self.assertEqual(f.health.snapshot().status, "healthy")


class CapacityPreparationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.object(support, "CapacityPolicy", return_value=CapacityPolicy(1001, 1, 1000, 0)):
            OriginalContextPreparationTests.setUp(self)

    async def test_actual_builder_capacity_rejection_is_not_a_source_storage_fault(self):
        with self.assertRaises(ContextError) as raised:
            self.service.prepare_original_context(self.f.identity, self.request)
        self.assertEqual(raised.exception.code, "CONTEXT_LIMIT_EXCEEDED")
        self.assertEqual(self.f.health.snapshot().status, "healthy")
        self.assertEqual(self.f.counts()[0:3], (0, 0, 0))
        self.assertEqual(self.f.counts()[4], 0)
        self.assertEqual((self.f.requests, self.f.credential_reads), ([], []))


if __name__ == "__main__":
    unittest.main()
