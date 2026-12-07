"""Read-only candidate consumption over the actual stopped resource graph."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import GraphConflict
from devflow.agent.resource_boundary import StoppedResourceReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from tests.agent import test_resource_graph as fixture


class ResourceBoundaryTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixture.ResourceGraphTests.setUp
    asyncSetUp = fixture.ResourceGraphTests.asyncSetUp
    tearDown = fixture.ResourceGraphTests.tearDown
    initial = fixture.ResourceGraphTests.initial
    driver = fixture.ResourceGraphTests.driver
    park = fixture.ResourceGraphTests.park
    reopen_runtime = fixture.ResourceGraphTests.reopen_runtime

    async def stop(self, driver):
        proof = await driver.stop_and_drain(timeout=5)
        self.assertTrue(proof.driver_stopped and proof.writers_stopped)
        self.assertEqual((proof.pending_writes, proof.write_failures), (0, 0))

    async def inspect(self, driver, position):
        await self.stop(driver)
        tables = await self.raw(driver.saver)
        decisions, physical = deepcopy(self.runtime.decisions), self.runtime.physical.copy()
        facts = await StoppedResourceReader(driver).inspect_resource_boundary(position)
        self.assertEqual(facts.position, position)
        self.assertEqual(facts.boundary, self.boundary)
        self.assertEqual(await self.raw(driver.saver), tables)
        self.assertEqual(self.runtime.decisions, decisions)
        self.assertEqual(self.runtime.physical, physical)
        return facts

    async def raw(self, saver):
        result = []
        for table in ("checkpoints", "writes"):
            async with saver.conn.execute("SELECT * FROM " + table + " ORDER BY rowid") as cursor:
                result.append(await cursor.fetchall())
        return result

    async def advance(self, saver, position):
        driver = self.driver(saver)
        try:
            current = await driver.advance(position)
        finally:
            await self.stop(driver)
        return driver, current

    async def test_reads_each_original_phase_after_stop_and_reopen_without_writes(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            initial = await self.inspect(driver, position)
            self.assertEqual(initial.phase, "inspect")
            self.assertEqual((initial.decision, initial.operation, initial.result), (None, None, None))
            driver, position = await self.advance(saver, position)
            waiting = await self.inspect(driver, position)
            self.assertEqual(waiting.decision.disposition, "wait")
            self.runtime.disposition = "query"
            driver, position = await self.advance(saver, position)
            execution = await self.inspect(driver, position)
            self.assertEqual(execution.phase, "execute")
            self.assertEqual(execution.operation, self.runtime.decisions[-1][2].operation)
            self.assertIsNone(execution.result)
        self.reopen_runtime()
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            self.assertEqual(await self.inspect(driver, position), execution)
            driver, position = await self.advance(saver, position)
            observed = await self.inspect(driver, position)
            self.assertEqual(observed.phase, "inspect")
            self.assertEqual(observed.result.operation, execution.operation)
            self.assertEqual(observed.result.status, "observed")
            with self.assertRaises(GraphConflict):
                await StoppedResourceReader(driver).inspect_resource_boundary(execution.position)
            expected_operation = deepcopy(observed.operation)
            observed.operation.invocation["arguments_hash"] = "0" * 64
            reread = await self.inspect(driver, position)
            self.assertEqual(reread.operation, expected_operation)
            driver, position = await self.advance(saver, position)
            waited = await self.inspect(driver, position)
            self.assertEqual((waited.phase, waited.decision.disposition, waited.operation), ("inspect", "wait", None))
            self.assertEqual(waited.result, reread.result)
            self.runtime.disposition = "settled"
            driver, position = await self.advance(saver, position)
            settled = await self.inspect(driver, position)
            self.assertEqual(settled.phase, "settle")
            self.assertIsNotNone(settled.decision.settlement_ref)
            self.assertEqual(settled.result, reread.result)
            driver, position = await self.advance(saver, position)
            self.assertEqual(position.next_nodes, ("input_sync",))
            with self.assertRaises(GraphConflict):
                await StoppedResourceReader(driver).inspect_resource_boundary(position)

    async def test_unknown_preserves_original_result_at_blocked_gate_after_reopen(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            await self.stop(driver)
            self.runtime.disposition, self.runtime.result_status = "query", "unknown"
            driver, position = await self.advance(saver, position)
            driver, position = await self.advance(saver, position)
            facts = await self.inspect(driver, position)
            self.assertEqual(facts.phase, "blocked")
            self.assertEqual(facts.result.status, "unknown")
        self.reopen_runtime()
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            self.assertEqual(await self.inspect(driver, position), facts)
            self.runtime.disposition = "settled"
            driver, position = await self.advance(saver, position)
            again = await self.inspect(driver, position)
            self.assertEqual((again.phase, again.decision, again.operation, again.result),
                             (facts.phase, facts.decision, facts.operation, facts.result))

    async def test_requires_stop_exact_position_and_original_store(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            reader = StoppedResourceReader(driver)
            with self.assertRaisesRegex(GraphConflict, "stopped original driver"):
                await reader.inspect_resource_boundary(position)
            await self.stop(driver)
            invalid = (
                replace(position, checkpoint_id="foreign"),
                replace(position, identity=replace(position.identity, execution_epoch=2)),
                replace(position, tasks=(position.tasks[0], replace(position.tasks[1], task_id="foreign"))),
                replace(position, tasks=(position.tasks[0], replace(position.tasks[1], checkpoint_namespace="foreign"))),
            )
            before = await self.raw(saver)
            for changed in invalid:
                with self.subTest(position=changed), self.assertRaises(GraphConflict):
                    await reader.inspect_resource_boundary(changed)
            async with open_checkpoint_store(self.root / "foreign.db") as foreign:
                driver.saver = foreign
                try:
                    with self.assertRaises(GraphConflict):
                        await reader.inspect_resource_boundary(position)
                finally:
                    driver.saver = saver
            saver.acquire_driver(self.identity.graph_thread_id)
            try:
                with self.assertRaises(GraphConflict):
                    await reader.inspect_resource_boundary(position)
            finally:
                saver.release_driver(self.identity.graph_thread_id)
            self.assertEqual(await self.raw(saver), before)
            await reader.inspect_resource_boundary(position)

    async def test_explicit_unknown_direct_settlement_and_operation_ceiling_have_distinct_facts(self):
        for disposition in ("unknown", "settled", "query"):
            with self.subTest(disposition=disposition):
                self.runtime.close()
                self.runtime = fixture.ResourceRuntime(self.root / (disposition + "-ledger.db"))
                async with open_checkpoint_store(self.root / (disposition + ".db")) as saver:
                    driver = self.driver(saver, maximum=1)
                    position = await self.park(driver)
                    self.runtime.disposition = disposition
                    position = await driver.advance(position)
                    if disposition == "query":
                        position = await driver.advance(position)
                        position = await driver.advance(position)
                    facts = await self.inspect(driver, position)
                    if disposition == "settled":
                        self.assertEqual(facts.phase, "settle")
                        self.assertIsNone(facts.result)
                        self.assertIsNone(facts.operation)
                        self.assertIsNotNone(facts.decision.settlement_ref)
                    elif disposition == "unknown":
                        self.assertEqual(facts.phase, "blocked")
                        self.assertIsNone(facts.result)
                        self.assertIsNone(facts.operation)
                        self.assertEqual(facts.decision.disposition, "unknown")
                    else:
                        self.assertEqual(facts.phase, "blocked")
                        self.assertEqual(facts.operation.sequence, 2)
                        self.assertEqual(facts.result.operation.sequence, 1)
                        self.assertEqual(facts.result.status, "observed")
                        self.assertEqual(self.runtime.physical, ["operation_1"])

    async def test_pending_writes_and_changed_child_facts_refuse_without_callbacks(self):
        for kind in ("pending", "marker", "boundary", "operation", "parent", "parent_type", "branch"):
            with self.subTest(kind=kind):
                self.runtime.close()
                self.runtime = fixture.ResourceRuntime(self.root / (kind + "-ledger.db"))
                async with open_checkpoint_store(self.root / (kind + ".db")) as saver:
                    driver = self.driver(saver)
                    position = await self.park(driver)
                    self.runtime.disposition = "query"
                    position = await driver.advance(position)
                    await self.stop(driver)
                    root = await driver.graph.aget_state(driver.config, subgraphs=True)
                    config = root.tasks[0].state.config
                    record = await saver.aget_tuple(config)
                    if kind == "pending":
                        await saver.aput_writes(config, [("resource_route", "settled")], position.tasks[-1].task_id)
                    else:
                        checkpoint, metadata = deepcopy(record.checkpoint), deepcopy(record.metadata)
                        values = checkpoint["channel_values"]
                        if kind == "marker":
                            values["resource_protocol"] = "foreign"
                        elif kind == "boundary":
                            values["resource_boundary"]["launch_result_ref"]["sha256"] = "0" * 64
                        elif kind == "operation":
                            values["resource_operation"]["invocation"]["call_id"] = "foreign_call"
                        elif kind == "parent":
                            metadata["parents"][""] = "foreign"
                        elif kind == "parent_type":
                            metadata["parents"] = None
                        else:
                            values["branch:to:inspect_resource"] = None
                        await saver.aput(config, checkpoint, metadata, {})
                    await saver.drain(self.identity.graph_thread_id)
                    before = await self.raw(saver)
                    decisions = deepcopy(self.runtime.decisions)
                    with self.assertRaises(GraphConflict):
                        await StoppedResourceReader(driver).inspect_resource_boundary(position)
                    self.assertEqual(await self.raw(saver), before)
                    self.assertEqual(self.runtime.decisions, decisions)
                    self.assertEqual(self.runtime.physical, [])

    async def test_cancelled_reader_retains_original_read_until_actual_completion(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            await self.stop(driver)
            before = await self.raw(saver)
            entered, release = asyncio.Event(), asyncio.Event()
            original = saver.aget_tuple

            async def delayed(config):
                entered.set()
                await release.wait()
                return await original(config)

            with patch.object(saver, "aget_tuple", delayed):
                task = asyncio.create_task(StoppedResourceReader(driver).inspect_resource_boundary(position))
                try:
                    await asyncio.wait_for(entered.wait(), 10)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    self.assertTrue(saver.driver_active(self.identity.graph_thread_id))
                    proof = await driver.stop_and_drain(timeout=0)
                    self.assertFalse(proof.driver_stopped)
                    with self.assertRaises(RuntimeError):
                        saver.acquire_driver(self.identity.graph_thread_id)
                finally:
                    release.set()
                    await self.stop(driver)
            self.assertEqual(await self.raw(saver), before)
            await StoppedResourceReader(driver).inspect_resource_boundary(position)


if __name__ == "__main__":
    unittest.main()
