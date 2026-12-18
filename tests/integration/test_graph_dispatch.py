import asyncio
from dataclasses import asdict
import unittest
from typing import Any, TypedDict

from langgraph.graph import START, StateGraph

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import DrainEvidence
from tests.runtime.support import RuntimeFixture


class State(TypedDict, total=False):
    identity: dict[str, Any]
    input_cursor: dict[str, int]
    count: int


class GraphDispatchTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_runtime()

    async def test_real_dual_database_dispatch_drains_and_reuses_completed_segment(self):
        identity = self.scheduler.schedule(self.new_run()["id"])
        visits = []
        async with open_checkpoint_store(self.root / "checkpoints.sqlite3") as saver:
            builder = StateGraph(State)
            builder.add_node("initialize", lambda state: {})

            def operation(state):
                # This committed read during execution also proves no write UoW
                # spans the graph call; another control transaction can commit.
                visits.append(state.get("count", 0))
                self.scheduler.set_pause(PauseCommand(identity.run_id, 0, "pause-during-operation", "pause"))
                return {"count": state.get("count", 0) + 1}

            builder.add_node("operation", operation)
            builder.add_node("input_sync", lambda state: {})
            builder.add_edge(START, "initialize")
            builder.add_edge("initialize", "operation")
            builder.add_edge("operation", "input_sync")
            builder.add_edge("input_sync", "operation")
            graph = builder.compile(checkpointer=saver, interrupt_before=["operation", "input_sync"])
            drivers = []

            def factory(bound):
                driver = DurableGraphAdapter(graph, saver, bound)
                drivers.append(driver)
                return driver

            coordinator = GraphCoordinator(self.scheduler, factory)
            initial = {"identity": asdict(identity), "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
            first = await coordinator.start(identity, "initialize", initial)
            self.assertEqual(first.next_nodes, ("operation",))
            self.assertEqual(await coordinator.start(identity, "initialize", initial), first)
            self.assertEqual(len(drivers), 1)
            second = await coordinator.advance(first, "operation")
            self.assertEqual(second.next_nodes, ("input_sync",))
            self.assertEqual(visits, [0])
            self.assertEqual(await coordinator.advance(first, "operation"), second)
            self.assertEqual(len(drivers), 2)
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await coordinator.advance(second, "next")
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status='settled'").fetchone()[0], 2)
                self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(self.service.get(identity.run_id)["pause_status"], "requested")

    async def test_factory_failure_retains_unknown_reservation_and_claim(self):
        identity = self.scheduler.schedule(self.new_run()["id"])

        def fail(_):
            raise RuntimeError("Injected factory failure")

        coordinator = GraphCoordinator(self.scheduler, fail)
        with self.assertRaisesRegex(RuntimeError, "Injected"):
            await coordinator.start(identity, "start", {"identity": asdict(identity)})
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM graph_segments").fetchone()[0], "unknown")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_SEGMENT_UNSETTLED"):
            await coordinator.start(identity, "start", {"identity": asdict(identity)})

    async def test_repeated_cancellation_retains_cleanup_and_unknown_reservation(self):
        identity = self.scheduler.schedule(self.new_run()["id"])
        started, cleanup_started, release_cleanup = asyncio.Event(), asyncio.Event(), asyncio.Event()
        cleaned = []

        class Driver:
            async def start(self, initial):
                started.set()
                await asyncio.Event().wait()

            async def stop_and_drain(self, *, timeout):
                cleanup_started.set()
                await release_cleanup.wait()
                cleaned.append(True)
                return DrainEvidence(identity, True, True, 0, 0, None)

        coordinator = GraphCoordinator(self.scheduler, lambda _: Driver())
        operation = asyncio.create_task(coordinator.start(identity, "start", {"identity": asdict(identity)}))
        try:
            await asyncio.wait_for(started.wait(), 3)
            operation.cancel()
            await asyncio.wait_for(cleanup_started.wait(), 3)
            operation.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(operation, 3)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT status FROM graph_segments").fetchone()[0], "unknown")
                self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            shutdown = asyncio.create_task(coordinator.drain_cleanup())
            await asyncio.sleep(0)
            self.assertFalse(shutdown.done())
            release_cleanup.set()
            self.assertTrue(await asyncio.wait_for(shutdown, 3))
            self.assertEqual(cleaned, [True])
            self.assertEqual(self.service.get(identity.run_id)["status"], "recovering")
        finally:
            release_cleanup.set()
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
            await coordinator.drain_cleanup()


if __name__ == "__main__":
    unittest.main()
