"""Real role/source/preparation services at the explicit candidate graph stop.

Run records use A's explicit SQL candidate fixture. This is not a published
profile, a compactor request, or a replacement for the source owner's ledger.
"""

import asyncio
from dataclasses import asdict
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import decode_graph_document
from devflow.agent.logical_model import preparation
from devflow.agent.role_preparation import compile_role_preparation_run_graph, StoppedRolePreparationReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.compaction_preparation import CompactionPreparationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import GraphPosition
from devflow.agent.state.logical_model import PreparedLogicalModel
from devflow.agent.state.role_preparation import ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION
from devflow.runtime.sources import RegisteredContext
from tests.runtime import test_logical_preparation as support


class RolePreparationCompositionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Select only the candidate identity in the existing explicit record
        # fixture. No production constant or profile validator is patched.
        f = support.LogicalPreparationTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        with patch.multiple(support, LOGICAL_RUN_GRAPH_VERSION=ROLE_PREPARATION_GRAPH_VERSION,
                            LOGICAL_RUN_STATE_VERSION=ROLE_PREPARATION_STATE_VERSION):
            f.setUp()
        self.f, self.sequence, self.drivers = f, 0, []
        self.path = f.root / "role-preparation-composition.sqlite3"

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def segment(self):
        self.sequence += 1
        return "role_preparation_" + str(self.sequence)

    def driver(self, identity):
        f = self.f
        graph = compile_role_preparation_run_graph(f.runtime, self.saver,
            logical_runtime=f.runtime, retry_resolver=f.runtime.model_retries, max_tool_calls=1)
        f.driver = DurableGraphAdapter(graph, self.saver, identity)
        self.drivers.append(f.driver)
        return f.driver

    def coordinator(self):
        f = self.f
        return GraphCoordinator(f.scheduler, self.driver, human=f.human, inputs=f.runtime.inputs)

    async def close_graph(self, coordinator):
        self.assertTrue(await coordinator.drain_cleanup())
        for driver in self.drivers:
            proof = await driver.stop_and_drain(timeout=5)
            self.assertTrue(proof.driver_stopped and proof.writers_stopped)
        self.drivers.clear()

    async def role_boundary(self, coordinator):
        f = self.f
        with f.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                                         (f.identity.run_id,)).fetchone()[0]
        position = await coordinator.start(f.identity, self.segment(), {
            "identity": asdict(f.identity), "trigger_ref": trigger,
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        for _ in range(8):
            if position.next_nodes == ("model",) and len(position.tasks) == 1:
                break
            position = await coordinator.advance(position, self.segment())
        self.assertEqual(position.next_nodes, ("model",))
        facts = await StoppedRolePreparationReader(f.driver).inspect_role_preparation(position)
        with f.db.snapshot() as connection:
            requests = connection.execute("SELECT * FROM agent_role_requests WHERE run_id=?",
                                          (f.identity.run_id,)).fetchall()
            self.assertEqual(len(requests), 1)
            request = requests[0]
            self.assertEqual((request["id"], request["role"], request["purpose_ref"]),
                             (facts.request.request_id, facts.request.role, facts.request.purpose_ref))
            self.assertEqual(decode_graph_document(request["origin"].encode(), expected_type=GraphPosition), facts.origin)
            self.assertEqual((request["based_input_seq"], request["context_revision"], request["plan_step_id"]),
                             (facts.applied_input_seq, facts.context_revision, facts.step_id))
            segments = connection.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid",
                                          (f.identity.run_id,)).fetchall()
            matching = [row for row in segments if row["operation"] == "advance"
                        and loads(row["request"])["expected"] == loads(request["origin"])]
            self.assertEqual(len(matching), 1)
            self.assertEqual(decode_graph_document(matching[0]["position"].encode(), expected_type=GraphPosition), position)
            self.assertTrue(all(row["status"] == "settled" for row in segments))
        self.assertEqual(f.counts()[:3], (0, 0, 0))
        return facts

    async def checkpoint_rows(self):
        rows = []
        for table in ("checkpoints", "writes"):
            rows.append(tuple(await self.saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")))
        return tuple(rows)

    def fixed_rows(self):
        f = self.f
        with f.db.snapshot() as connection:
            return {table: [tuple(row) for row in connection.execute(
                "SELECT * FROM " + table + " WHERE run_id=? ORDER BY rowid", (f.identity.run_id,))]
                for table in ("workspace_claims", "agent_role_requests", "graph_segments", "run_events")}

    def assert_no_external_work(self):
        f = self.f
        self.assertEqual((f.requests, f.transports, f.credential_reads), ([], [], []))
        with f.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT status,result_message_id FROM runs WHERE id=?",
                (f.identity.run_id,)).fetchone()), ("running", None))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                (f.identity.run_id,)).fetchone()[0], 1)
            for table in ("model_attempts", "tool_calls", "compaction_contexts"):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table + " WHERE run_id=?",
                    (f.identity.run_id,)).fetchone()[0], 0, table)

    async def test_real_original_context_reopens_then_prepares_one_original_step(self):
        f = self.f
        async with open_checkpoint_store(self.path) as self.saver:
            coordinator = self.coordinator()
            try:
                facts = await self.role_boundary(coordinator)
                graph_rows, before = await self.checkpoint_rows(), self.fixed_rows()
                service = CompactionPreparationService(f.runtime)
                original = await asyncio.to_thread(service.prepare_original_context, f.identity, facts.request)
                self.assertIsInstance(original, RegisteredContext)
                self.assertEqual(f.counts()[:3], (0, 0, 0))
                self.assertEqual(self.fixed_rows(), before)
                self.assertEqual(await self.checkpoint_rows(), graph_rows)
                self.assertEqual(await StoppedRolePreparationReader(f.driver).inspect_role_preparation(facts.position), facts)
                self.assert_no_external_work()
            finally:
                await self.close_graph(coordinator)
        f.rebuild_runtime()
        async with open_checkpoint_store(self.path) as self.saver:
            coordinator = self.coordinator()
            try:
                reopened = self.driver(f.identity)
                self.assertEqual(await reopened.inspect(), facts.position)
                proof = await reopened.stop_and_drain(timeout=5)
                self.assertTrue(proof.driver_stopped and proof.writers_stopped)
                self.assertEqual(await StoppedRolePreparationReader(reopened).inspect_role_preparation(facts.position), facts)
                service = CompactionPreparationService(f.runtime)
                with patch.object(f.runtime, "_build", side_effect=AssertionError("original context replaced")):
                    self.assertEqual(await asyncio.to_thread(service.prepare_original_context,
                        f.identity, facts.request), original)
                    self.assertEqual(f.counts()[:3], (0, 0, 0))
                    self.assertEqual(self.fixed_rows(), before)
                    self.assertEqual(await self.checkpoint_rows(), graph_rows)
                    position = await coordinator.advance(facts.position, self.segment())
                self.assertEqual(position.tasks[-1].node, "request_once")
                with f.db.snapshot() as connection:
                    receipt = connection.execute("SELECT response_body FROM command_receipts WHERE scope=?",
                        ("logical_step:" + f.identity.run_id,)).fetchone()
                prepared = preparation(loads(receipt[0])["preparation"])
                self.assertIsInstance(prepared, PreparedLogicalModel)
                self.assertEqual((prepared.request, prepared.ordinal), (facts.request, 1))
                self.assertEqual((prepared.step.input_ref, prepared.step.input_sha256),
                                 (original.input_ref.artifact_id, original.input_ref.sha256))
                self.assertEqual(f.counts()[:3], (1, 1, 0))
                before_reentry = f.counts()
                self.assertEqual(await f.runtime.prepare_logical_model_step(f.identity, facts.request), prepared)
                self.assertEqual(f.counts(), before_reentry)
                with self.assertRaises(GraphConflict):
                    await StoppedRolePreparationReader(f.driver).inspect_role_preparation(facts.position)
                self.assert_no_external_work()
            finally:
                await self.close_graph(coordinator)

    async def test_historical_graph_fact_does_not_authorize_paused_or_invalidated_sources(self):
        f = self.f
        async with open_checkpoint_store(self.path) as self.saver:
            coordinator = self.coordinator()
            try:
                facts = await self.role_boundary(coordinator)
                service = CompactionPreparationService(f.runtime)
                original = await asyncio.to_thread(service.prepare_original_context, f.identity, facts.request)
                self.assertIsInstance(original, RegisteredContext)
                graph_rows = await self.checkpoint_rows()
                paused = f.scheduler.set_pause(PauseCommand(f.identity.run_id, 0, "candidate_pause", "pause"))
                with self.assertRaises(AdmissionDenied):
                    await asyncio.to_thread(service.prepare_original_context, f.identity, facts.request)
                self.assertEqual(await StoppedRolePreparationReader(f.driver).inspect_role_preparation(facts.position), facts)
                f.scheduler.set_pause(PauseCommand(f.identity.run_id, paused.pause_generation, "candidate_continue", "continue"))
                source = next(item for item in original.guard.sources if item.source_id == facts.trigger_ref)
                with f.db.transaction() as tx:
                    f.sources.invalidate(tx, run_id=f.identity.run_id, source_id=source.source_id,
                        expected_validity_version=source.validity_version, status="stale",
                        reason="original source withdrawn", actor="runtime", server_now=f.scheduler.clock())
                    tx.commit()
                with self.assertRaises(AdmissionDenied):
                    await asyncio.to_thread(service.prepare_original_context, f.identity, facts.request)
                self.assertEqual(await StoppedRolePreparationReader(f.driver).inspect_role_preparation(facts.position), facts)
                self.assertEqual(await self.checkpoint_rows(), graph_rows)
                self.assertEqual(f.counts()[:3], (0, 0, 0))
                self.assertEqual(f.health.snapshot().status, "healthy")
                self.assert_no_external_work()
            finally:
                await self.close_graph(coordinator)


if __name__ == "__main__":
    unittest.main()
