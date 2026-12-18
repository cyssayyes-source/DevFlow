import asyncio
from dataclasses import asdict, replace
import unittest
from unittest.mock import patch

from langgraph.graph import START, StateGraph

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.agent.test_human import compile_root
from tests.integration.test_graph_dispatch import State
from tests.runtime.support import RuntimeFixture
from tests.runtime.test_human import HumanFixture


def initial(identity):
    return {"identity": asdict(identity), "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}


def compile_boundary(saver, operation=None):
    builder = StateGraph(State)
    builder.add_node("initialize", lambda state: {})
    builder.add_node("operation", operation or (lambda state: {"count": state.get("count", 0) + 1}))
    builder.add_node("input_sync", lambda state: {})
    builder.add_edge(START, "initialize")
    builder.add_edge("initialize", "operation")
    builder.add_edge("operation", "input_sync")
    builder.add_edge("input_sync", "operation")
    return builder.compile(checkpointer=saver, interrupt_before=["operation", "input_sync"])


async def checkpoint_counts(saver):
    async with saver.conn.execute("SELECT count(*) FROM checkpoints") as cursor:
        checkpoints = (await cursor.fetchone())[0]
    async with saver.conn.execute("SELECT count(*) FROM writes") as cursor:
        writes = (await cursor.fetchone())[0]
    return checkpoints, writes


class GraphRetirementTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_runtime()
        self.identity = self.scheduler.schedule(self.new_run()["id"])
        self.path = self.root / "checkpoints.sqlite3"

    def coordinator(self, saver, operation=None):
        graph = compile_boundary(saver, operation)
        drivers = []

        def factory(identity):
            driver = DurableGraphAdapter(graph, saver, identity)
            drivers.append(driver)
            return driver

        return GraphCoordinator(self.scheduler, factory), drivers

    def facts(self, coordinator, identity=None):
        with self.db.transaction() as tx:
            return coordinator.retirement_check(tx, identity or self.identity)

    async def test_stopped_boundary_retires_exact_segments_without_new_writes(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver)
            position = await coordinator.start(self.identity, "start", initial(self.identity))
            position = await coordinator.advance(position, "operation")
            self.assertFalse(await coordinator.drain_run(self.identity))
            before = await checkpoint_counts(saver)
            coordinator.signal_stop(self.identity)
            self.assertTrue(await coordinator.drain_run(self.identity))
            facts = self.facts(coordinator)
            self.assertEqual([item["segment_id"] for item in facts["segments"]], ["start", "operation"])
            self.assertEqual(facts["stopped_drivers"], 2)
            self.assertEqual(coordinator._runs[self.identity].drivers, {})
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
                await coordinator.advance(position, "forbidden")
            self.assertTrue(await coordinator.drain_run(self.identity, timeout=0))
            self.assertEqual(self.facts(coordinator), facts)
            await asyncio.sleep(0.02)
            self.assertEqual(await checkpoint_counts(saver), before)
            self.assertEqual(len(drivers), 2)
            with self.db.snapshot() as connection:
                self.assertIsNone(connection.execute("SELECT id FROM graph_segments WHERE id='forbidden'").fetchone())
                self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_stop_before_first_dispatch_reserves_nothing(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver)
            coordinator.signal_stop(self.identity)
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
                await coordinator.start(self.identity, "start", initial(self.identity))
            self.assertTrue(await coordinator.drain_run(self.identity))
            self.assertEqual(self.facts(coordinator)["segments"], [])
            self.assertEqual(self.facts(coordinator)["stopped_drivers"], 0)
            self.assertEqual(drivers, [])
            self.assertEqual(await checkpoint_counts(saver), (0, 0))
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments").fetchone()[0], 0)

    async def test_reservation_to_factory_stop_keeps_unknown_segment(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver)
            reserve = self.scheduler.reserve

            def reserve_then_stop(*args, **kwargs):
                reservation = reserve(*args, **kwargs)
                coordinator.signal_stop(self.identity)
                return reservation

            with patch.object(self.scheduler, "reserve", side_effect=reserve_then_stop):
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
                    await coordinator.start(self.identity, "start", initial(self.identity))
            self.assertFalse(await coordinator.drain_run(self.identity))
            self.assertEqual(drivers, [])
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT status FROM graph_segments").fetchone()[0], "unknown")
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                self.facts(coordinator)

    async def test_real_writer_timeout_and_cancelled_drainers_rejoin_original_driver(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver)
            position = await coordinator.start(self.identity, "start", initial(self.identity))
            original_write = saver._write

            async def delayed(thread_id, operation):
                async def held():
                    entered.set()
                    await release.wait()
                    return await operation()
                return await original_write(thread_id, held)

            with patch.object(saver, "_write", side_effect=delayed):
                operation = asyncio.create_task(coordinator.advance(position, "operation"))
                drainers = []
                try:
                    await asyncio.wait_for(entered.wait(), 3)
                    original_driver = drivers[-1]
                    coordinator.signal_stop(self.identity)
                    self.assertFalse(await coordinator.drain_run(self.identity, timeout=0.02))
                    self.assertFalse(operation.done())
                    self.assertGreater(saver.pending(self.identity.graph_thread_id), 0)
                    with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                        self.facts(coordinator)
                    for _ in range(2):
                        drainer = asyncio.create_task(coordinator.drain_run(self.identity, timeout=3))
                        drainers.append(drainer)
                        await asyncio.sleep(0.01)
                        drainer.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await drainer
                        self.assertFalse(operation.done())
                    self.assertTrue(any(item.driver is original_driver
                                        for item in coordinator._runs[self.identity].drivers.values()))
                    release.set()
                    completed = await asyncio.wait_for(operation, 3)
                    self.assertEqual(completed.next_nodes, ("input_sync",))
                    self.assertTrue(await coordinator.drain_run(self.identity, timeout=3))
                    self.assertEqual(len(drivers), 2)
                    self.assertEqual(saver.pending(self.identity.graph_thread_id), 0)
                    self.assertEqual(saver.failures(self.identity.graph_thread_id), 0)
                    self.assertEqual(len(self.facts(coordinator)["segments"]), 2)
                    before = await checkpoint_counts(saver)
                    await asyncio.sleep(0.02)
                    self.assertEqual(await checkpoint_counts(saver), before)
                finally:
                    release.set()
                    await asyncio.gather(operation, *drainers, return_exceptions=True)
                    await coordinator.drain_cleanup()

    async def test_stop_and_drain_are_isolated_to_exact_run(self):
        other = self.scheduler.schedule(self.new_run("third")["id"])
        self.scheduler.capacity = 2
        entered = {item.run_id: asyncio.Event() for item in (self.identity, other)}
        release = {item.run_id: asyncio.Event() for item in (self.identity, other)}

        async def execute(state):
            run_id = state["identity"]["run_id"]
            entered[run_id].set()
            await release[run_id].wait()
            return {"count": state.get("count", 0) + 1}

        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver, execute)
            first = await coordinator.start(self.identity, "start-one", initial(self.identity))
            second = await coordinator.start(other, "start-two", initial(other))
            one = asyncio.create_task(coordinator.advance(first, "operate-one"))
            two = asyncio.create_task(coordinator.advance(second, "operate-two"))
            try:
                await asyncio.wait_for(asyncio.gather(*(event.wait() for event in entered.values())), 3)
                coordinator.signal_stop(self.identity)
                release[self.identity.run_id].set()
                self.assertTrue(await coordinator.drain_run(self.identity, timeout=3))
                await one
                self.assertFalse(two.done())
                self.assertTrue(saver.driver_active(other.graph_thread_id))
                self.assertFalse(await coordinator.drain_run(other))
                self.assertEqual(len(self.facts(coordinator)["segments"]), 2)
                release[other.run_id].set()
                self.assertEqual((await two).next_nodes, ("input_sync",))
                coordinator.signal_stop(other)
                self.assertTrue(await coordinator.drain_run(other))
                self.assertEqual(len(self.facts(coordinator, other)["segments"]), 2)
                self.assertEqual(len(drivers), 4)
            finally:
                for event in release.values():
                    event.set()
                await asyncio.gather(one, two, return_exceptions=True)
                await coordinator.drain_cleanup()

    async def test_unknown_operation_remains_unretired_after_original_driver_stops(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def execute(state):
            entered.set()
            await release.wait()
            return {"count": 1}

        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver, execute)
            coordinator._timeout = 0.02
            position = await coordinator.start(self.identity, "start", initial(self.identity))
            operation = asyncio.create_task(coordinator.advance(position, "unknown"))
            try:
                await asyncio.wait_for(entered.wait(), 3)
                operation.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await operation
                coordinator.signal_stop(self.identity)
                self.assertFalse(await coordinator.drain_run(self.identity, timeout=0.02))
                release.set()
                self.assertFalse(await coordinator.drain_run(self.identity, timeout=3))
                self.assertFalse(saver.driver_active(self.identity.graph_thread_id))
                self.assertEqual(saver.pending(self.identity.graph_thread_id), 0)
                with self.db.snapshot() as connection:
                    self.assertEqual(connection.execute("SELECT status FROM graph_segments WHERE id='unknown'").fetchone()[0], "unknown")
                    self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                    self.facts(coordinator)
                self.assertEqual(len(drivers), 2)
            finally:
                release.set()
                await asyncio.gather(operation, return_exceptions=True)
                await coordinator.drain_run(self.identity, timeout=3)
                await coordinator.drain_cleanup()

    async def test_fresh_coordinator_stale_epoch_and_foreign_segments_cannot_retire(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver)
            position = await coordinator.start(self.identity, "start", initial(self.identity))
            coordinator.signal_stop(self.identity)
            self.assertTrue(await coordinator.drain_run(self.identity))
            fresh, _ = self.coordinator(saver)
            fresh.signal_stop(self.identity)
            self.assertFalse(await fresh.drain_run(self.identity))
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                self.facts(fresh)
            # A second actual coordinator can create a newer segment; old local
            # stopped facts must not certify this foreign ownership.
            outsider, _ = self.coordinator(saver)
            await outsider.advance(position, "outsider")
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                self.facts(coordinator)
            outsider.signal_stop(self.identity)
            self.assertFalse(await outsider.drain_run(self.identity))
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                self.facts(outsider)
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET execution_epoch=execution_epoch+1 WHERE id=?", (self.identity.run_id,))
                tx.commit()
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_EPOCH_CONFLICT"):
                self.facts(coordinator)
            newer_identity = replace(self.identity, execution_epoch=self.identity.execution_epoch + 1)
            coordinator.signal_stop(newer_identity)
            self.assertFalse(await coordinator.drain_run(newer_identity))
            self.assertEqual(len(drivers), 1)


class HumanGraphRetirementTests(HumanFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_human()
        self.path = self.root / "checkpoints.sqlite3"

    def coordinator(self, saver):
        drivers = []
        graph = compile_root(saver, self.human)

        def factory(identity):
            driver = DurableGraphAdapter(graph, saver, identity)
            drivers.append(driver)
            return driver

        return GraphCoordinator(self.scheduler, factory, human=self.human), drivers

    async def prepared(self, coordinator):
        state = {**initial(self.identity), "wait_request": asdict(self.request)}
        started = await coordinator.start(self.identity, "start", state)
        return await coordinator.advance(started, "prepare")

    async def test_paused_human_interrupt_stays_at_original_position_without_resume(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver)
            prepared = await self.prepared(coordinator)
            waiting = await coordinator.advance(prepared, "enter")
            self.assertEqual(waiting.kind, "human_wait")
            self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "pause", "pause"))
            before = await checkpoint_counts(saver)
            coordinator.signal_stop(self.identity)
            self.assertTrue(await coordinator.drain_run(self.identity))
            with self.db.transaction() as tx:
                self.assertEqual(len(coordinator.retirement_check(tx, self.identity)["segments"]), 3)
            self.assertEqual(self.service.get(self.identity.run_id)["status"], "waiting_approval")
            self.assertEqual(self.service.get(self.identity.run_id)["blocking_approval_id"], waiting.waits[0].binding.wait_id)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE operation='resume'").fetchone()[0], 0)
            self.assertEqual(await checkpoint_counts(saver), before)
            self.assertEqual(len(drivers), 3)

    async def test_passive_wait_reconciliation_is_owned_until_business_confirmation(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.path) as saver:
            coordinator, drivers = self.coordinator(saver)
            prepared = await self.prepared(coordinator)
            with patch.object(self.human, "confirm_wait", side_effect=AdmissionDenied("CONFIRM_INJECTED")):
                with self.assertRaisesRegex(AdmissionDenied, "CONFIRM_INJECTED"):
                    await coordinator.advance(prepared, "enter")
            original_inspect = DurableGraphAdapter.inspect

            async def delayed_inspect(driver):
                entered.set()
                await release.wait()
                return await original_inspect(driver)

            before = await checkpoint_counts(saver)
            with patch.object(DurableGraphAdapter, "inspect", delayed_inspect):
                operation = asyncio.create_task(coordinator.advance(prepared, "enter"))
                try:
                    await asyncio.wait_for(entered.wait(), 3)
                    original_driver = drivers[-1]
                    coordinator.signal_stop(self.identity)
                    self.assertFalse(await coordinator.drain_run(self.identity, timeout=0.02))
                    self.assertFalse(operation.done())
                    self.assertTrue(any(item.driver is original_driver
                                        for item in coordinator._runs[self.identity].drivers.values()))
                    release.set()
                    waiting = await asyncio.wait_for(operation, 3)
                    self.assertEqual(waiting.kind, "human_wait")
                    self.assertTrue(await coordinator.drain_run(self.identity))
                    with self.db.transaction() as tx:
                        self.assertEqual(coordinator.retirement_check(tx, self.identity)["stopped_drivers"], 4)
                    self.assertEqual(self.service.get(self.identity.run_id)["status"], "waiting_approval")
                    self.assertEqual(await checkpoint_counts(saver), before)
                    self.assertEqual(len(drivers), 4)
                finally:
                    release.set()
                    await asyncio.gather(operation, return_exceptions=True)
                    await coordinator.drain_cleanup()


if __name__ == "__main__":
    unittest.main()
