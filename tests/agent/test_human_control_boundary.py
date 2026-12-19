"""Original question return facts, separate from current business admission."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.run_graph import compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import ResumeIntent, WaitBinding
from tests.agent import test_stopped_boundary as fixtures


class HumanControlBoundaryTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.StoppedBoundaryTests.setUp
    runtime = fixtures.StoppedBoundaryTests.runtime
    initial = fixtures.StoppedBoundaryTests.initial

    def driver(self, runtime, saver):
        return DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, self.identity)

    async def control(self, runtime, saver, *, withdrawn=False, route="paused"):
        runtime.actor_decision = "question"
        runtime.binding = WaitBinding("question", "question-one", 1)
        runtime.withdrawn, runtime.route = withdrawn, route
        driver = self.driver(runtime, saver)
        position = await driver.start(self.initial())
        for _ in range(40):
            if position.waits:
                position = await driver.resume(position, ResumeIntent(
                    "answer-one", position.waits[0], "answer", "answer-ref"))
                runtime.confirm(await driver.inspect_wait(runtime.binding))
            else:
                position = await driver.advance(position)
            values = (await driver.graph.aget_state(driver.config)).values
            if position.next_nodes == ("input_sync",) and values.get("wait_route") == route:
                await driver.stop_and_drain(timeout=5)
                self.assertEqual(values["control_reason"], "ready")
                return driver, position
        self.fail("Question did not return through its original control boundary")

    async def rows(self, saver):
        result = []
        for table in ("checkpoints", "writes"):
            result.append(tuple(await saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")))
        return tuple(result)

    async def rewrite_writes(self, saver, record, writes):
        config = record.config["configurable"]
        key = tuple(config[field] for field in ("thread_id", "checkpoint_ns", "checkpoint_id"))
        if not hasattr(self, "write_paths"):
            self.write_paths = {}
            self.original_writes = {}
        if key not in self.write_paths:
            self.write_paths[key] = dict(await saver.conn.execute_fetchall(
                "SELECT task_id,task_path FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?", key))
            self.original_writes[key] = await saver.conn.execute_fetchall(
                "SELECT * FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?", key)
        await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?", key)
        if writes == record.pending_writes:
            await saver.conn.executemany("INSERT INTO writes VALUES(?,?,?,?,?,?,?,?,?)", self.original_writes[key])
            await saver.conn.commit()
            return
        await saver.conn.commit()
        grouped = {}
        for task_id, channel, value in writes:
            grouped.setdefault(task_id, []).append((channel, value))
        for task_id, values in grouped.items():
            await saver.aput_writes(record.config, values, task_id, task_path=self.write_paths[key][task_id])

    async def test_consumed_pause_reason_survives_reopen_without_reusing_raw_reason(self):
        runtime = self.runtime()
        path = self.root / "consumed.sqlite3"
        async with open_checkpoint_store(path) as saver:
            driver, position = await self.control(runtime, saver)
            before = await self.rows(saver)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual((facts.control_status, facts.control_reason), ("verified", "paused"))
            self.assertEqual(facts.control_task.node, "control_boundary")
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(await self.rows(saver), before)
            self.assertEqual(runtime.after_calls, 1)
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(runtime, saver)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            driver = self.driver(runtime, saver)
            continued = await driver.advance(position)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(continued.next_nodes, ("prepare_role",))
            self.assertEqual(runtime.after_calls, 1)

    async def test_unentered_question_pause_has_its_own_settlement_lineage(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "unentered.sqlite3") as saver:
            driver, position = await self.control(runtime, saver, withdrawn=True)
            before = await self.rows(saver)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual((facts.control_status, facts.control_reason), ("verified", "paused"))
            self.assertIsNone(runtime.db.execute("SELECT value FROM receipts WHERE key='consumed'").fetchone())
            self.assertIsNotNone(runtime.db.execute("SELECT value FROM receipts WHERE key='unentered'").fetchone())
            self.assertEqual(await self.rows(saver), before)

    async def lineage(self, driver):
        root = await driver.saver.aget_tuple(driver.config)
        boundary = await driver.saver.aget_tuple(root.parent_config)
        source = await driver.saver.aget_tuple(boundary.parent_config)
        snapshot = await driver.graph.aget_state(source.config, subgraphs=True)
        child = await driver.saver.aget_tuple(snapshot.tasks[0].state.config)
        post = await driver.saver.aget_tuple(child.parent_config)
        previous = await driver.saver.aget_tuple(post.parent_config)
        return root, boundary, source, child, post, previous

    async def refused(self, driver, position):
        try:
            facts = await driver.inspect_stopped_boundary(position)
        except GraphConflict:
            return
        self.assertEqual((facts.control_status, facts.control_reason, facts.control_task),
                         ("unverified", None, None))

    async def test_consumed_control_requires_original_resume_child_and_root_writes(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "corrupt-consumed.sqlite3") as saver:
            driver, position = await self.control(runtime, saver)
            records = await self.lineage(driver)
            root, boundary, source, child, post, awaiting = records
            original = await self.rows(saver)
            for record in (boundary, source, post, awaiting):
                for index in range(len(record.pending_writes)):
                    with self.subTest(checkpoint=record.checkpoint["id"], index=index):
                        await self.rewrite_writes(saver, record, record.pending_writes[:index] + record.pending_writes[index + 1:])
                        await self.refused(driver, position)
                        await self.rewrite_writes(saver, record, record.pending_writes)
            for record in records:
                changed = deepcopy(record.checkpoint)
                changed["channel_versions"]["identity"] = "invalid"
                await saver.aput(record.parent_config, changed, record.metadata, {})
                await self.refused(driver, position)
                await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            for record, mutate in (
                (root, lambda values: values.update(wait_route="stopping")),
                (boundary, lambda values: values.update(control_reason="stopping")),
                (source, lambda values: values["wait_request"].update(proposal_ref="other-question")),
                (child, lambda values: values["wait_consumption"].update(intent_id="other-intent")),
                (post, lambda values: values.update(wait_protocol_marker="old-marker")),
                (awaiting, lambda values: values["wait_binding"].update(revision=True)),
            ):
                changed = deepcopy(record.checkpoint)
                mutate(changed["channel_values"])
                await saver.aput(record.parent_config, changed, record.metadata, {})
                await self.refused(driver, position)
                await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            await saver.aput(child.parent_config, child.checkpoint, {**child.metadata, "parents": {"": "other"}}, {})
            await self.refused(driver, position)
            await saver.aput(child.parent_config, child.checkpoint, child.metadata, {})
            with patch("devflow.agent.nodes.human_control.version", return_value="unknown"):
                await self.refused(driver, position)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).control_reason, "paused")
            # Mutation probes replace rows, so compare the authoritative keyed contents.
            self.assertEqual(tuple(sorted(part) for part in await self.rows(saver)),
                             tuple(sorted(part) for part in original))

    async def test_unentered_control_rejects_missing_settlement_and_forged_receipt(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "corrupt-unentered.sqlite3") as saver:
            driver, position = await self.control(runtime, saver, withdrawn=True)
            _, _, _, child, post, settlement = await self.lineage(driver)
            await self.rewrite_writes(saver, settlement, [])
            await self.refused(driver, position)
            await self.rewrite_writes(saver, settlement, settlement.pending_writes)
            for record in (child, post):
                changed = deepcopy(record.checkpoint)
                changed["channel_values"]["wait_entry"]["dispatch_id"] = "foreign-dispatch"
                await saver.aput(record.parent_config, changed, record.metadata, {})
                await self.refused(driver, position)
                await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            self.assertEqual((await driver.inspect_stopped_boundary(position)).control_reason, "paused")

    async def test_stopping_and_recovery_routes_are_facts_without_model_or_tool_execution(self):
        for route in ("stopping", "recovery_required"):
            with self.subTest(route=route):
                runtime = self.runtime()
                async with open_checkpoint_store(self.root / (route + ".sqlite3")) as saver:
                    driver, position = await self.control(runtime, saver, route=route)
                    requests = tuple(runtime.model_requests)
                    before = await self.rows(saver)
                    facts = await driver.inspect_stopped_boundary(position)
                    self.assertEqual((facts.control_status, facts.control_reason), ("verified", route))
                    self.assertEqual(tuple(runtime.model_requests), requests)
                    self.assertEqual(runtime.executed, [])
                    self.assertEqual(await self.rows(saver), before)
