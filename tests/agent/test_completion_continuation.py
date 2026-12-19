"""Actual completion update/gate ancestry, with no business continuation grant."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.run_graph import compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import GraphIdentity
from tests.agent.test_run_graph import AgentRuntimeFixture


class CompletionContinuationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "checkpoints.sqlite3"
        self.runtime = AgentRuntimeFixture(self.root / "ledger.sqlite3")
        self.addCleanup(self.runtime.close)
        self.identity = GraphIdentity("run-1", "thread-1", 1, "completion-proof.v1", 1)

    def driver(self, saver):
        return DurableGraphAdapter(compile_run_graph(self.runtime, saver, max_tool_calls=4), saver, self.identity)

    async def complete(self, driver):
        position = await driver.start({"identity": asdict(self.identity), "trigger_ref": "initial-snapshot",
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        for _ in range(60):
            if position.kind == "completion_candidate":
                return position
            position = await driver.advance(position)
        self.fail("Actual RunGraph did not reach completion")

    async def inspect_proof(self, driver, origin, **kwargs):
        return await driver.inspect_completion_continuation(origin,
            candidate_ref=kwargs.get("candidate_ref", "completion-one"),
            continuation_id=kwargs.get("continuation_id", "continue-one"))

    async def saved_update(self, driver, origin):
        original = driver.graph.aupdate_state

        async def lose_reply(*args, **kwargs):
            await original(*args, **kwargs)
            raise OSError("Continuation update committed before response loss")

        with patch.object(driver.graph, "aupdate_state", side_effect=lose_reply):
            with self.assertRaisesRegex(OSError, "committed before"):
                await driver.advance(origin, continuation_id="continue-one")
        await driver.stop_and_drain(timeout=5)
        return await self.inspect_proof(driver, origin)

    def effects(self):
        return (tuple(self.runtime.model_requests), tuple(self.runtime.executed), self.runtime.acceptances, self.runtime.staged)

    async def test_prepared_update_reopens_and_original_gate_returns_to_input_sync(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            origin = await self.complete(driver)
            before = self.effects()
            proof = await self.saved_update(driver, origin)
            self.assertEqual(proof.phase, "prepared")
            self.assertEqual(proof.prepared, proof.current)
            self.assertEqual(proof.origin, origin)
            self.assertEqual(proof.current.next_nodes, ("completion_gate",))
            self.assertEqual(await self.inspect_proof(driver, origin), proof)
            self.assertEqual(self.effects(), before)

        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), proof.current)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(await self.inspect_proof(driver, origin), proof)
            driver = self.driver(saver)
            position = await driver.advance(proof.current)
            with self.assertRaises(GraphConflict):
                await self.inspect_proof(driver, origin)
            await driver.stop_and_drain(timeout=5)
            applied = await self.inspect_proof(driver, origin)
            self.assertEqual(applied.phase, "applied")
            self.assertEqual(applied.prepared, proof.prepared)
            self.assertEqual(applied.current, position)
            self.assertEqual(position.next_nodes, ("input_sync",))
            self.assertEqual(self.effects(), before)
            values = (await driver.graph.aget_state(driver.config)).values
            self.assertIsNone(values["completion"])
            self.assertEqual(values["trigger_ref"], "continue-one")
            with self.assertRaises(GraphConflict):
                await driver.verify_completion_candidate(origin, "completion-one")

    async def test_only_exact_original_candidate_and_two_checkpoint_window_are_accepted(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            origin = await self.complete(driver)
            position = await driver.advance(origin, continuation_id="continue-one")
            await driver.stop_and_drain(timeout=5)
            proof = await self.inspect_proof(driver, origin)
            for supplied, fields in (
                (origin, {"candidate_ref": "other-candidate"}),
                (origin, {"continuation_id": "other-continuation"}),
                (replace(origin, identity=replace(self.identity, execution_epoch=2)), {}),
                (replace(origin, tasks=(replace(origin.tasks[0], task_id="other-task"),)), {}),
                (origin, {"continuation_id": " "}),
            ):
                with self.subTest(supplied=supplied, fields=fields), self.assertRaises(GraphConflict):
                    await self.inspect_proof(driver, supplied, **fields)
            with patch("devflow.agent.completion_continuation.version", return_value="1.2.26"):
                with self.assertRaises(GraphConflict):
                    await self.inspect_proof(driver, origin)
            self.assertEqual(await self.inspect_proof(driver, origin), proof)
            driver = self.driver(saver)
            await driver.advance(position)
            await driver.stop_and_drain(timeout=5)
            with self.assertRaises(GraphConflict):
                await self.inspect_proof(driver, origin)

    async def replace_checkpoint(self, saver, record, mutate):
        changed = deepcopy(record.checkpoint)
        mutate(changed["channel_values"])
        await saver.aput(record.parent_config or record.config, changed, record.metadata, {})

    async def test_state_changes_false_parent_and_missing_update_receipts_are_rejected(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            origin = await self.complete(driver)
            proof = await self.saved_update(driver, origin)
            staged = await saver.aget_tuple(driver.config)
            for field, mutate in (
                ("context_revision", lambda values: values["input_cursor"].update(context_revision=1)),
                ("trigger_ref", lambda values: values.update(trigger_ref="other-source")),
                ("execution_epoch", lambda values: values["identity"].update(execution_epoch=True)),
                ("completion", lambda values: values.update(completion="old-candidate")),
                ("extra_channel", lambda values: values.update(extra_channel="injected")),
            ):
                with self.subTest(field=field):
                    await self.replace_checkpoint(saver, staged, mutate)
                    with self.assertRaises(GraphConflict):
                        await self.inspect_proof(driver, origin)
                    await saver.aput(staged.parent_config, staged.checkpoint, staged.metadata, {})
            self.assertEqual(await self.inspect_proof(driver, origin), proof)
            wrong_parent = {"configurable": {**staged.parent_config["configurable"], "checkpoint_id": staged.checkpoint["id"]}}
            await saver.aput(wrong_parent, staged.checkpoint, staged.metadata, {})
            with self.assertRaises(GraphConflict):
                await self.inspect_proof(driver, origin)
            await saver.aput(staged.parent_config, staged.checkpoint, staged.metadata, {})
            await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_id=? AND channel='completion'",
                (self.identity.graph_thread_id, origin.checkpoint_id))
            await saver.conn.commit()
            with self.assertRaises(GraphConflict):
                await self.inspect_proof(driver, origin)

    async def test_pending_gate_writes_and_applied_payload_corruption_are_rejected(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            origin = await self.complete(driver)
            proof = await self.saved_update(driver, origin)
            staged = await saver.aget_tuple(driver.config)
            await saver.aput_writes(staged.config, [("trigger_ref", "continue-one")], proof.prepared.tasks[0].task_id)
            with self.assertRaises(GraphConflict):
                await self.inspect_proof(driver, origin)
            await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_id=?",
                (self.identity.graph_thread_id, proof.prepared.checkpoint_id))
            await saver.conn.commit()
            driver = self.driver(saver)
            await driver.advance(proof.current)
            await driver.stop_and_drain(timeout=5)
            applied = await self.inspect_proof(driver, origin)
            latest = await saver.aget_tuple(driver.config)
            for mutate in (lambda values: values.update(trigger_ref="inherited-trigger"),
                           lambda values: values["input_cursor"].update(applied_input_seq=9)):
                await self.replace_checkpoint(saver, latest, mutate)
                with self.assertRaises(GraphConflict):
                    await self.inspect_proof(driver, origin)
                await saver.aput(latest.parent_config, latest.checkpoint, latest.metadata, {})
            self.assertEqual(await self.inspect_proof(driver, origin), applied)
            await saver.aput_writes(latest.config, [("__error__", "uncertain")], applied.current.tasks[0].task_id)
            with self.assertRaises(GraphConflict):
                await self.inspect_proof(driver, origin)

    async def test_cancelled_reader_remains_owned_until_actual_read_finishes(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            origin = await self.complete(driver)
            proof = await self.saved_update(driver, origin)
            original = saver.aget_tuple

            async def delayed(config):
                entered.set()
                await release.wait()
                return await original(config)

            with patch.object(saver, "aget_tuple", side_effect=delayed):
                caller = asyncio.create_task(self.inspect_proof(driver, origin))
                try:
                    await asyncio.wait_for(entered.wait(), 5)
                    caller.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await caller
                    self.assertTrue(saver.driver_active(self.identity.graph_thread_id))
                    with self.assertRaises(RuntimeError):
                        await self.driver(saver).inspect()
                    self.assertFalse((await driver.stop_and_drain(timeout=0)).writers_stopped)
                finally:
                    release.set()
                    self.assertTrue((await driver.stop_and_drain(timeout=5)).writers_stopped)
            self.assertEqual(await self.inspect_proof(driver, origin), proof)

    async def test_internal_versions_and_scheduling_must_follow_both_original_transitions(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            origin = await self.complete(driver)
            proof = await self.saved_update(driver, origin)
            for applied in (False, True):
                if applied:
                    driver = self.driver(saver)
                    await driver.advance(proof.current)
                    await driver.stop_and_drain(timeout=5)
                    proof = await self.inspect_proof(driver, origin)
                record = await saver.aget_tuple(driver.config)
                mutations = (
                    ("invalid version", lambda checkpoint: checkpoint["channel_versions"].update(input_cursor="broken-version")),
                    ("reused version", lambda checkpoint: checkpoint["channel_versions"].update(
                        input_cursor=checkpoint["channel_versions"]["boundary_kind"])),
                    ("versions_seen", lambda checkpoint: checkpoint["versions_seen"].update(other_node={})),
                    ("updated_channels", lambda checkpoint: checkpoint.update(updated_channels=["boundary_kind"])),
                    ("v", lambda checkpoint: checkpoint.update(v=True)),
                    ("extra_state", lambda checkpoint: checkpoint.update(extra_state="untrusted")),
                )
                for case, mutate in mutations:
                    with self.subTest(applied=applied, case=case):
                        changed = deepcopy(record.checkpoint)
                        mutate(changed)
                        await saver.aput(record.parent_config, changed, record.metadata, {})
                        with self.assertRaises(GraphConflict):
                            await self.inspect_proof(driver, origin)
                        await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
                self.assertEqual(await self.inspect_proof(driver, origin), proof)


if __name__ == "__main__":
    unittest.main()
