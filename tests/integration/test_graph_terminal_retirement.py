"""Original graph termination evidence does not relabel or replay unknown work."""

import asyncio
from dataclasses import asdict, replace
import unittest
from unittest.mock import Mock, patch

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document
from devflow.context.builder import ContextError
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.graph import DrainEvidence
from devflow.tools.validation import canonical_bytes
from tests.context.test_facade_capacity import FacadeCapacityContract
from tests.integration.test_graph_retirement import checkpoint_counts, compile_boundary, initial
from tests.runtime.support import RuntimeFixture
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class TerminalAssertions:
    def terminal_facts(self, coordinator, identity=None):
        with self.db.transaction() as tx:
            return coordinator.terminal_retirement_check(tx, identity or self.identity)

    def business_facts(self):
        with self.db.snapshot() as connection:
            return {
                "segments": [dict(row) for row in connection.execute(
                    "SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid", (self.identity.run_id,))],
                "run": dict(connection.execute("SELECT * FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()),
                "claims": [dict(row) for row in connection.execute(
                    "SELECT * FROM workspace_claims WHERE run_id=?", (self.identity.run_id,))],
                "events": [dict(row) for row in connection.execute(
                    "SELECT * FROM run_events WHERE run_id=? ORDER BY seq", (self.identity.run_id,))],
            }

    def unknown_proof(self, facts, *, failure_code=None, never_dispatched=False):
        self.assertEqual(facts["mode"], "terminal_only")
        self.assertEqual(facts["identity"], asdict(self.identity))
        unknown = [item for item in facts["segments"] if item.get("status") == "unknown"]
        self.assertEqual(len(unknown), 1)
        item = unknown[0]
        self.assertEqual(item["failure_code"], failure_code)
        self.assertEqual(item["never_dispatched"], never_dispatched)
        self.assertEqual(item["error_code"], "GRAPH_OPERATION_UNVERIFIED")
        if never_dispatched:
            self.assertIsNone(item["drain"])
        else:
            proof = decode_graph_document(canonical_bytes(item["drain"]),
                expected_type=DrainEvidence, expected_identity=self.identity)
            self.assertTrue(proof.driver_stopped)
            self.assertTrue(proof.writers_stopped)
            self.assertEqual((proof.pending_writes, proof.write_failures), (0, 0))
        return item

    async def strict_refuses(self, coordinator):
        self.assertFalse(await coordinator.drain_run(self.identity, timeout=0.02))
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                coordinator.retirement_check(tx, self.identity)


class GraphTerminalRetirementTests(TerminalAssertions, RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_runtime()
        self.identity = self.scheduler.schedule(self.new_run()["id"])
        self.path = self.root / "checkpoints.sqlite3"

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def coordinator(self, saver, operation=None):
        graph = compile_boundary(saver, operation)
        drivers = []

        def factory(identity):
            driver = DurableGraphAdapter(graph, saver, identity)
            drivers.append(driver)
            return driver

        return GraphCoordinator(self.scheduler, factory, drain_timeout=0.05), drivers

    async def failed_node(self, coordinator, error):
        position = await coordinator.start(self.identity, "start", initial(self.identity))
        with self.assertRaises(type(error)) as failure:
            await coordinator.advance(position, "failure")
        self.assertIs(failure.exception, error)
        return position

    async def test_actual_node_error_has_no_capacity_authority_and_keeps_unknown_row(self):
        class CapacityLookalike(ValueError):
            code = "CONTEXT_LIMIT_EXCEEDED"

        error = CapacityLookalike("Mandatory context or replay units exceed capacity")

        def fail(state):
            raise error

        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver, fail)
            position = await self.failed_node(coordinator, error)
            before = self.business_facts()
            writes = await checkpoint_counts(saver)
            self.assertFalse(await coordinator.drain_for_termination(self.identity))
            coordinator.signal_stop(self.identity)
            await self.strict_refuses(coordinator)
            self.assertTrue(await coordinator.drain_for_termination(self.identity))
            facts = self.terminal_facts(coordinator)
            self.unknown_proof(facts)
            await self.strict_refuses(coordinator)
            self.assertEqual(self.terminal_facts(coordinator), facts)
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
                await coordinator.advance(position, "replay")
            self.assertTrue(await coordinator.drain_for_termination(self.identity))
            self.assertEqual(self.terminal_facts(coordinator), facts)
            self.assertEqual(self.business_facts(), before)
            self.assertEqual(before["segments"][-1]["status"], "unknown")
            self.assertEqual(len(before["claims"]), 1)
            self.assertEqual(await checkpoint_counts(saver), writes)
            self.assertEqual(len(drivers), 2)

    async def test_caller_cancellation_requires_original_node_to_finish_before_terminal_proof(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def operation(state):
            entered.set()
            await release.wait()
            return {"count": 1}

        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver, operation)
            position = await coordinator.start(self.identity, "start", initial(self.identity))
            caller = asyncio.create_task(coordinator.advance(position, "cancelled"))
            try:
                await asyncio.wait_for(entered.wait(), 3)
                original = drivers[-1]
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                before = self.business_facts()
                coordinator.signal_stop(self.identity)
                self.assertFalse(await coordinator.drain_for_termination(self.identity, timeout=0.02))
                self.assertTrue(saver.driver_active(self.identity.graph_thread_id))
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                    self.terminal_facts(coordinator)
                release.set()
                self.assertTrue(await coordinator.drain_for_termination(self.identity, timeout=3))
                self.unknown_proof(self.terminal_facts(coordinator))
                self.assertFalse(saver.driver_active(self.identity.graph_thread_id))
                self.assertEqual(saver.pending(self.identity.graph_thread_id), 0)
                await self.strict_refuses(coordinator)
                self.assertEqual(self.business_facts(), before)
                self.assertIs(drivers[-1], original)
                self.assertEqual(len(drivers), 2)
                writes = await checkpoint_counts(saver)
                await asyncio.sleep(0.02)
                self.assertEqual(await checkpoint_counts(saver), writes)
            finally:
                release.set()
                await asyncio.gather(caller, return_exceptions=True)
                await coordinator.drain_for_termination(self.identity, timeout=3)
                await coordinator.drain_cleanup()

    async def test_stop_after_reservation_before_factory_proves_only_never_dispatched(self):
        async with open_checkpoint_store(self.path) as saver:
            factory = Mock(side_effect=AssertionError("Factory must not be called"))
            coordinator = GraphCoordinator(self.scheduler, factory)
            reserve = self.scheduler.reserve

            def reserve_then_stop(*args, **kwargs):
                reservation = reserve(*args, **kwargs)
                coordinator.signal_stop(self.identity)
                return reservation

            with patch.object(self.scheduler, "reserve", side_effect=reserve_then_stop):
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
                    await coordinator.start(self.identity, "start", initial(self.identity))
            before = self.business_facts()
            await self.strict_refuses(coordinator)
            self.assertTrue(await coordinator.drain_for_termination(self.identity))
            facts = self.terminal_facts(coordinator)
            self.unknown_proof(facts, never_dispatched=True)
            self.assertEqual(facts["stopped_drivers"], 0)
            factory.assert_not_called()
            self.assertEqual(self.business_facts(), before)
            self.assertEqual(await checkpoint_counts(saver), (0, 0))

    async def test_factory_exception_cannot_claim_never_dispatched_or_capacity_retirement(self):
        async with open_checkpoint_store(self.path) as saver:
            factory = Mock(side_effect=ContextError("CONTEXT_LIMIT_EXCEEDED", "Factory failed"))
            coordinator = GraphCoordinator(self.scheduler, factory)
            with self.assertRaisesRegex(ContextError, "Factory failed"):
                await coordinator.start(self.identity, "start", initial(self.identity))
            before = self.business_facts()
            coordinator.signal_stop(self.identity)
            self.assertFalse(await coordinator.drain_for_termination(self.identity))
            await self.strict_refuses(coordinator)
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                self.terminal_facts(coordinator)
            factory.assert_called_once_with(self.identity)
            self.assertEqual(self.business_facts(), before)
            self.assertEqual(before["segments"][0]["status"], "unknown")
            self.assertEqual(await checkpoint_counts(saver), (0, 0))

    async def test_delayed_actual_writer_retains_original_until_timeout_retry_completes(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver)
            position = await coordinator.start(self.identity, "start", initial(self.identity))
            original_write = saver._write

            async def delayed(thread_id, write):
                async def held():
                    entered.set()
                    await release.wait()
                    return await write()
                return await original_write(thread_id, held)

            with patch.object(saver, "_write", side_effect=delayed):
                caller = asyncio.create_task(coordinator.advance(position, "writer"))
                try:
                    await asyncio.wait_for(entered.wait(), 3)
                    original = drivers[-1]
                    caller.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await caller
                    before = self.business_facts()
                    coordinator.signal_stop(self.identity)
                    self.assertFalse(await coordinator.drain_for_termination(self.identity, timeout=0.02))
                    self.assertGreater(saver.pending(self.identity.graph_thread_id), 0)
                    with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                        self.terminal_facts(coordinator)
                    release.set()
                    self.assertTrue(await coordinator.drain_for_termination(self.identity, timeout=3))
                    facts = self.terminal_facts(coordinator)
                    self.unknown_proof(facts)
                    self.assertEqual(saver.pending(self.identity.graph_thread_id), 0)
                    self.assertIs(drivers[-1], original)
                    self.assertEqual(len(drivers), 2)
                    await self.strict_refuses(coordinator)
                    self.assertEqual(self.business_facts(), before)
                    writes = await checkpoint_counts(saver)
                    self.assertTrue(await coordinator.drain_for_termination(self.identity, timeout=3))
                    self.assertEqual(self.terminal_facts(coordinator), facts)
                    self.assertEqual(await checkpoint_counts(saver), writes)
                finally:
                    release.set()
                    await asyncio.gather(caller, return_exceptions=True)
                    await coordinator.drain_for_termination(self.identity, timeout=3)
                    await coordinator.drain_cleanup()

    async def test_fresh_owner_and_stale_epoch_cannot_reuse_original_terminal_proof(self):
        error = ContextError("CONTEXT_SOURCE_STALE", "Source rejected")

        def fail(state):
            raise error

        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver, fail)
            await self.failed_node(coordinator, error)
            coordinator.signal_stop(self.identity)
            self.assertTrue(await coordinator.drain_for_termination(self.identity))
            self.unknown_proof(self.terminal_facts(coordinator))
            factory = Mock(side_effect=AssertionError("Retirement must not create a driver"))
            fresh = GraphCoordinator(self.scheduler, factory)
            fresh.signal_stop(self.identity)
            self.assertFalse(await fresh.drain_for_termination(self.identity))
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                self.terminal_facts(fresh)
            other_epoch = replace(self.identity, execution_epoch=self.identity.execution_epoch + 1)
            coordinator.signal_stop(other_epoch)
            self.assertFalse(await coordinator.drain_for_termination(other_epoch))
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                self.terminal_facts(coordinator, other_epoch)
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET execution_epoch=execution_epoch+1 WHERE id=?", (self.identity.run_id,))
                tx.commit()
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_EPOCH_CONFLICT"):
                self.terminal_facts(coordinator)
            self.assertFalse(await coordinator.drain_for_termination(self.identity))
            factory.assert_not_called()
            self.assertEqual(len(drivers), 2)


class CapacityTerminalRetirementTests(TerminalAssertions, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    streaming = True

    def setUp(self):
        FacadeCapacityContract.setUp(self)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_real_root_capacity_failure_proves_only_original_stopped_terminal_evidence(self):
        await self.open_graph()
        with self.assertRaisesRegex(ContextError, "Mandatory context or replay units exceed") as refused:
            for _ in range(8):
                await self.next_segment()
        self.assertEqual(refused.exception.code, "CONTEXT_LIMIT_EXCEEDED")
        original_driver = self.driver
        before = self.business_facts()
        writes = await checkpoint_counts(self.saver)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))
        self.coordinator.signal_stop(self.identity)
        await self.strict_refuses(self.coordinator)
        with patch.object(self.coordinator, "_factory", side_effect=AssertionError("No fresh retirement driver")):
            self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=5))
            facts = self.terminal_facts(self.coordinator)
            self.unknown_proof(facts, failure_code="CONTEXT_LIMIT_EXCEEDED")
            self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=5))
            self.assertEqual(self.terminal_facts(self.coordinator), facts)
        await self.strict_refuses(self.coordinator)
        self.assertIs(self.driver, original_driver)
        self.assertEqual(self.business_facts(), before)
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        self.assertEqual(before["run"]["status"], "recovering")
        self.assertIsNone(before["run"]["result_message_id"])
        self.assertEqual(len(before["claims"]), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in before["events"]))
        with self.db.snapshot() as connection:
            for table in ("generic_context_assemblies", "model_steps", "model_attempts", "tool_calls", "agent_completion_candidates"):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))


if __name__ == "__main__":
    unittest.main()
