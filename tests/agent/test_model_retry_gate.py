"""Retry proof binds the live nested gate, complete step and original outcome."""

from dataclasses import replace
import unittest

from devflow.agent.dispatch import graph_dispatch
from devflow.agent.graph_adapter import GraphConflict
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from tests.agent import test_controlled_run_graph as support


class CheckedRetryRuntime(support.ControlledRuntime):
    before_check = None
    checks = 0

    async def resolve_model_retry(self, identity, step, outcome):
        if self.before_check is not None:
            await self.before_check(identity, step, outcome)
        await self.driver.verify_model_retry(identity, step, outcome)
        self.checks += 1
        return await super().resolve_model_retry(identity, step, outcome)


class RetryGateTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.ControlledRunGraphTests.setUp
    asyncSetUp = support.ControlledRunGraphTests.asyncSetUp
    initial = support.ControlledRunGraphTests.initial
    stop = support.ControlledRunGraphTests.stop
    start = support.ControlledRunGraphTests.start
    advance = support.ControlledRunGraphTests.advance
    until = support.ControlledRunGraphTests.until

    def driver(self, saver, runtime=None):
        driver = support.ControlledRunGraphTests.driver(self, saver, runtime)
        (runtime or self.runtime).driver = driver
        return driver

    async def ready(self, saver):
        self.runtime = CheckedRetryRuntime(self.root / "checked-receipts.sqlite3")
        self.addCleanup(self.runtime.close)
        return await self.until(saver, await self.start(saver),
            lambda position: position.tasks[-1].node == "retry_gate")

    async def test_actual_gate_checks_full_binding_and_stopped_history(self):
        async with open_checkpoint_store(self.path) as saver:
            position = await self.ready(saver)
            facts = await self.runtime.driver.inspect_stopped_boundary(position)
            retry = facts.model_retry
            with graph_dispatch(position), self.assertRaises(GraphConflict):
                await self.runtime.driver.verify_model_retry(self.identity, retry.step, retry.outcome)

            async def reject_changes(identity, step, outcome):
                driver = self.runtime.driver
                for other_identity, other_step, other_outcome in (
                    (replace(identity, execution_epoch=2), step, outcome),
                    (identity, replace(step, input_sha256="b" * 64), outcome),
                    (identity, replace(step, request_id="foreign_request"), outcome),
                    (identity, step, replace(outcome, attempt_id="foreign_attempt")),
                    (identity, step, replace(outcome, retry_ref="foreign_retry")),
                ):
                    with self.subTest(step=other_step, outcome=other_outcome), self.assertRaises(GraphConflict):
                        await driver.verify_model_retry(other_identity, other_step, other_outcome)
                with self.assertRaises(GraphConflict):
                    await driver.verify_prepared_step(identity, step)

            self.runtime.before_check = reject_changes
            later = await self.advance(saver, position)
            self.assertEqual(self.runtime.checks, 1)
            with graph_dispatch(position), self.assertRaises(GraphConflict):
                await self.runtime.driver.verify_model_retry(self.identity, retry.step, retry.outcome)
            self.assertNotEqual(position, later)

    async def test_pending_retry_write_prevents_resolution(self):
        async with open_checkpoint_store(self.path) as saver:
            position = await self.ready(saver)

            async def pending_write(identity, step, outcome):
                driver = self.runtime.driver
                current = await driver.graph.aget_state(driver.config, subgraphs=True)
                while current.tasks[0].state is not None:
                    current = current.tasks[0].state
                await saver.aput_writes(current.config, [("model_retry_resolution", None)], current.tasks[0].id)

            self.runtime.before_check = pending_write
            with self.assertRaises(GraphConflict):
                await self.advance(saver, position)
            self.assertEqual(self.runtime.checks, 0)
            self.assertEqual(self.runtime.resolutions, [])

    async def test_stop_during_final_snapshot_prevents_resolution(self):
        async with open_checkpoint_store(self.path) as saver:
            position = await self.ready(saver)

            async def stop_on_read(identity, step, outcome):
                driver = self.runtime.driver
                original = driver._snapshot
                reads = 0

                async def snapshot():
                    nonlocal reads
                    value = await original()
                    reads += 1
                    if reads == 2:
                        await driver.stop_and_drain(timeout=0)
                    return value

                driver._snapshot = snapshot

            self.runtime.before_check = stop_on_read
            with self.assertRaises(GraphConflict):
                await self.advance(saver, position)
            self.assertEqual(self.runtime.checks, 0)
            self.assertEqual(self.runtime.resolutions, [])
