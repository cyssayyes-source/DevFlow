"""Normal question returns require the original completed wait lineage."""

import asyncio
from copy import deepcopy
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from tests.agent import test_human_control_boundary as fixtures
from tests.agent.test_run_graph import AgentRuntimeFixture


class QuestionReturnBoundaryTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.HumanControlBoundaryTests.setUp
    runtime = fixtures.HumanControlBoundaryTests.runtime
    initial = fixtures.HumanControlBoundaryTests.initial
    driver = fixtures.HumanControlBoundaryTests.driver
    control = fixtures.HumanControlBoundaryTests.control
    rows = fixtures.HumanControlBoundaryTests.rows
    rewrite_writes = fixtures.HumanControlBoundaryTests.rewrite_writes
    refused = fixtures.HumanControlBoundaryTests.refused

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def lineage(self, driver):
        root = await driver.saver.aget_tuple(driver.config)
        source = await driver.saver.aget_tuple(root.parent_config)
        snapshot = await driver.graph.aget_state(source.config, subgraphs=True)
        child = await driver.saver.aget_tuple(snapshot.tasks[0].state.config)
        post = await driver.saver.aget_tuple(child.parent_config)
        awaiting = await driver.saver.aget_tuple(post.parent_config)
        return root, source, child, post, awaiting

    async def test_normal_return_requires_original_resume_write(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "normal.sqlite3") as saver:
            driver, position = await self.control(runtime, saver, route="proceed")
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "not_control")
            awaiting = (await self.lineage(driver))[-1]
            self.assertIn("__resume__", [channel for _, channel, _ in awaiting.pending_writes])
            await self.rewrite_writes(saver, awaiting,
                [write for write in awaiting.pending_writes if write[1] != "__resume__"])
            await self.refused(driver, position)
            await self.rewrite_writes(saver, awaiting, awaiting.pending_writes)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)

    async def test_both_routes_and_wait_outcomes_are_read_only_and_survive_reopen(self):
        for route in ("proceed", "input_sync"):
            for withdrawn in (False, True):
                with self.subTest(route=route, withdrawn=withdrawn):
                    runtime = AgentRuntimeFixture(self.root / f"{route}-{withdrawn}-ledger.sqlite3")
                    self.addCleanup(runtime.close)
                    path = self.root / f"{route}-{withdrawn}.sqlite3"
                    async with open_checkpoint_store(path) as saver:
                        driver, position = await self.control(runtime, saver, route=route, withdrawn=withdrawn)
                        before = await self.rows(saver)
                        requests = tuple(runtime.model_requests)
                        facts = await driver.inspect_stopped_boundary(position)
                        self.assertEqual((facts.control_status, facts.control_reason, facts.control_task),
                                         ("not_control", None, None))
                        self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
                        self.assertEqual(await self.rows(saver), before)
                        self.assertEqual(tuple(runtime.model_requests), requests)
                        self.assertEqual(runtime.after_calls, 1)
                        receipt = runtime.db.execute("SELECT value FROM receipts WHERE key='consumed'").fetchone()
                        self.assertEqual(receipt is None, withdrawn)
                    async with open_checkpoint_store(path) as saver:
                        driver = self.driver(runtime, saver)
                        await driver.stop_and_drain(timeout=5)
                        self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
                        self.assertEqual(await self.rows(saver), before)
                        driver = self.driver(runtime, saver)
                        continued = await driver.advance(position)
                        await driver.stop_and_drain(timeout=5)
                        self.assertEqual(continued.next_nodes, ("prepare_role",))
                        self.assertEqual(tuple(runtime.model_requests), requests)
                        self.assertEqual(runtime.after_calls, 1)
                        self.assertEqual(runtime.db.execute(
                            "SELECT value FROM receipts WHERE key='consumed'").fetchone(), receipt)

    async def test_normal_return_requires_exact_child_ancestry_writes_and_scheduling(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "corrupt-normal.sqlite3") as saver:
            driver, position = await self.control(runtime, saver, route="proceed")
            facts = await driver.inspect_stopped_boundary(position)
            records = await self.lineage(driver)
            root, source, child, post, awaiting = records
            original = await self.rows(saver)
            for record in (source, post, awaiting):
                for index in range(len(record.pending_writes)):
                    with self.subTest(record=record.checkpoint["id"], missing_write=index):
                        await self.rewrite_writes(saver, record,
                            record.pending_writes[:index] + record.pending_writes[index + 1:])
                        await self.refused(driver, position)
                        await self.rewrite_writes(saver, record, record.pending_writes)
            for record in records:
                for mutate in (
                    lambda cp: cp["channel_versions"].update(identity="invalid"),
                    lambda cp: cp["versions_seen"].update(unrelated={}),
                    lambda cp: cp.update(v=True),
                ):
                    changed = deepcopy(record.checkpoint)
                    mutate(changed)
                    await saver.aput(record.parent_config, changed, record.metadata, {})
                    await self.refused(driver, position)
                    await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
                for metadata in (
                    {**record.metadata, "step": record.metadata["step"] + 2},
                    {**record.metadata, "source": "update"},
                    {**record.metadata, "parents": {"": "foreign"}},
                ):
                    await saver.aput(record.parent_config, record.checkpoint, metadata, {})
                    await self.refused(driver, position)
                    await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            for record, mutate in (
                (root, lambda values: values.update(wait_route="paused")),
                (source, lambda values: values["wait_request"].update(proposal_ref="foreign")),
                (child, lambda values: values["wait_consumption"].update(intent_id="foreign")),
                (post, lambda values: values.update(wait_protocol_marker="human-wait.v1")),
                (awaiting, lambda values: values["wait_binding"].update(revision=True)),
            ):
                changed = deepcopy(record.checkpoint)
                mutate(changed["channel_values"])
                await saver.aput(record.parent_config, changed, record.metadata, {})
                await self.refused(driver, position)
                await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            foreign_parent = {"configurable": {**child.parent_config["configurable"], "checkpoint_id": "foreign"}}
            await saver.aput(foreign_parent, child.checkpoint, child.metadata, {})
            await self.refused(driver, position)
            await saver.aput(child.parent_config, child.checkpoint, child.metadata, {})
            with patch("devflow.agent.nodes.human_control.version", return_value="unknown"):
                await self.refused(driver, position)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(tuple(sorted(part) for part in await self.rows(saver)),
                             tuple(sorted(part) for part in original))

    async def test_unentered_normal_return_requires_original_settlement(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "unentered-normal.sqlite3") as saver:
            driver, position = await self.control(runtime, saver, route="input_sync", withdrawn=True)
            facts = await driver.inspect_stopped_boundary(position)
            _, _, child, post, settlement = await self.lineage(driver)
            await self.rewrite_writes(saver, settlement, [])
            await self.refused(driver, position)
            await self.rewrite_writes(saver, settlement, settlement.pending_writes)
            for record in (child, post):
                changed = deepcopy(record.checkpoint)
                changed["channel_values"]["wait_entry"]["dispatch_id"] = "foreign"
                await saver.aput(record.parent_config, changed, record.metadata, {})
                await self.refused(driver, position)
                await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertIsNone(runtime.db.execute("SELECT value FROM receipts WHERE key='consumed'").fetchone())

    async def test_original_history_storage_error_propagates_without_writes(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "source-error.sqlite3") as saver:
            driver, position = await self.control(runtime, saver, route="proceed")
            awaiting = (await self.lineage(driver))[-1]
            before = await self.rows(saver)
            original = saver.aget_tuple

            async def broken(config):
                if config.get("configurable", {}).get("checkpoint_id") == awaiting.checkpoint["id"]:
                    await saver.conn.execute("SELECT * FROM missing_question_history_table")
                return await original(config)

            with patch.object(saver, "aget_tuple", side_effect=broken):
                with self.assertRaisesRegex(sqlite3.OperationalError, "missing_question_history_table"):
                    await driver.inspect_stopped_boundary(position)
            self.assertEqual(await self.rows(saver), before)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).control_status, "not_control")
