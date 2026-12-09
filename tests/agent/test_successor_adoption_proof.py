"""Actual state11 adoption reads; fixture acceptance is not business authority."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import unittest

from devflow.agent.dispatch import graph_dispatch
from devflow.agent.graph_adapter import GraphConflict
from devflow.agent.successor_run import document
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from tests.agent import test_compaction_adopted_run as support
from tests.agent import test_compaction_successor_run as pending_support


class SuccessorAdoptionProofTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = support.AdoptedSuccessorTests()
        self.base.addCleanup = self.addCleanup
        self.base.setUp()
        self.f = self.base.f

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_reopened_active_gate_is_read_only_and_cannot_prove_send(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.gate(saver)
            link = (await f.runtime.driver.inspect_compaction_link(position)).link
            with self.assertRaises(GraphConflict):
                await f.runtime.driver.verify_successor_adoption(f.identity, link)
        original = f.runtime.require_successor_adopted
        proofs = []
        async with open_checkpoint_store(f.path) as saver:
            async def adopt(identity, loaded):
                driver = f.runtime.driver
                rows = await f.rows(saver)
                receipts = tuple(f.runtime.db.execute("SELECT * FROM receipts ORDER BY key"))
                for _ in range(2):
                    proofs.append(await driver.verify_successor_adoption(identity, loaded))
                self.assertEqual(await f.rows(saver), rows)
                self.assertEqual(tuple(f.runtime.db.execute("SELECT * FROM receipts ORDER BY key")), receipts)
                with self.assertRaises(GraphConflict):
                    await driver.verify_successor_step(identity, loaded)
                with self.assertRaises(GraphConflict):
                    await driver.inspect_compaction_link(position)
                await original(identity, loaded)

            f.runtime.require_successor_adopted = adopt
            sending = await f.advance(saver, position)
            self.assertEqual(proofs, [position, position])
            self.assertEqual(sending.tasks[-1].node, "request_once")
            self.assertEqual(f.runtime.successor_attempts, [])

            async def probe(identity, loaded):
                with self.assertRaises(GraphConflict):
                    await f.runtime.driver.verify_successor_adoption(identity, loaded)

            f.runtime.probe = probe
            await f.advance(saver, sending)
            self.assertEqual((f.runtime.adoption_calls, len(f.runtime.successor_attempts)), (1, 1))

    async def test_complete_link_identity_dispatch_and_real_lineage_must_match(self):
        f = self.f
        original = f.runtime.require_successor_adopted
        checked = []
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.gate(saver)

            async def adopt(identity, link):
                driver = f.runtime.driver
                invalid = deepcopy(link)
                object.__setattr__(invalid.preparation.identity, "execution_epoch", True)
                self.assertEqual(invalid, link)
                with self.assertRaises(GraphConflict):
                    await driver.verify_successor_adoption(identity, invalid)
                with self.assertRaises(GraphConflict):
                    await driver.verify_successor_adoption(invalid.preparation.identity, link)
                checked.append("invalid-equivalent-type")
                for changed in (
                    replace(link, successor=replace(link.successor, ready_ref="foreign")),
                    replace(link, successor=replace(link.successor, input_ref=replace(link.successor.input_ref, size_bytes=101))),
                    replace(link, preparation=replace(link.preparation, decision_ref="foreign")),
                ):
                    with self.assertRaises(GraphConflict):
                        await driver.verify_successor_adoption(identity, changed)
                    checked.append("binding")
                with self.assertRaises(GraphConflict):
                    await driver.verify_successor_adoption(replace(identity, execution_epoch=2), link)
                with graph_dispatch(replace(position, checkpoint_id="foreign")), self.assertRaises(GraphConflict):
                    await driver.verify_successor_adoption(identity, link)
                checked.extend(("identity", "dispatch"))
                snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
                child = await saver.aget_tuple(snapshot.tasks[0].state.config)
                previous = await saver.aget_tuple(child.parent_config)
                root = await saver.aget_tuple(snapshot.config)
                for record, field, value in (
                    (child, "compaction_link", document(replace(link, successor=replace(link.successor, ready_ref="foreign")))),
                    (previous, "compaction_successor", document(replace(link.successor, ready_ref="foreign"))),
                    (root, "compaction_outcome", {**snapshot.values["compaction_outcome"], "response_ref": "foreign"}),
                ):
                    changed = deepcopy(record.checkpoint)
                    changed["channel_values"][field] = value
                    await saver.aput(record.parent_config, changed, record.metadata, {})
                    try:
                        with self.assertRaises(GraphConflict):
                            await driver.verify_successor_adoption(identity, link)
                        checked.append(field)
                    finally:
                        await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
                await saver.aput(child.parent_config, child.checkpoint,
                                 {**child.metadata, "parents": {"": "foreign"}}, {})
                try:
                    with self.assertRaises(GraphConflict):
                        await driver.verify_successor_adoption(identity, link)
                    checked.append("parent")
                finally:
                    await saver.aput(child.parent_config, child.checkpoint, child.metadata, {})
                await saver.aput_writes(child.config, [("__resume__", "foreign")], "foreign-task")
                try:
                    with self.assertRaises(GraphConflict):
                        await driver.verify_successor_adoption(identity, link)
                    checked.append("writes")
                finally:
                    config = child.config["configurable"]
                    await saver.conn.execute(
                        "DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? AND task_id=?",
                        (config["thread_id"], config["checkpoint_ns"], config["checkpoint_id"], "foreign-task"))
                    await saver.conn.commit()
                self.assertEqual(await driver.verify_successor_adoption(identity, link), position)
                await original(identity, link)

            f.runtime.require_successor_adopted = adopt
            result = await f.advance(saver, position)
            self.assertEqual(result.tasks[-1].node, "request_once")
            self.assertEqual(len(checked), 11)
            self.assertEqual(f.runtime.successor_attempts, [])

    async def test_original_owner_stop_after_history_read_refuses_adoption(self):
        f = self.f
        checks = []
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.gate(saver)

            async def adopt(identity, link):
                driver = f.runtime.driver
                original = driver._expected
                async def stopped(expected):
                    snapshot = await original(expected)
                    checks.append(expected)
                    if len(checks) == 2:
                        self.assertFalse((await driver.stop_and_drain(timeout=0)).driver_stopped)
                    return snapshot
                driver._expected = stopped
                try:
                    await driver.verify_successor_adoption(identity, link)
                finally:
                    driver._expected = original

            f.runtime.require_successor_adopted = adopt
            with self.assertRaisesRegex(GraphConflict, "stopped during"):
                await f.advance(saver, position)
            self.assertEqual(checks, [position, position])
            self.assertEqual((f.runtime.adoption_calls, f.runtime.successor_attempts), (0, []))

    async def test_cancelled_waiter_keeps_original_read_owned_until_drain(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.gate(saver)
            entered, release = asyncio.Event(), asyncio.Event()
            original = saver.aget_tuple

            async def blocked(config):
                entered.set()
                await release.wait()
                return await original(config)

            async def adopt(identity, link):
                saver.aget_tuple = blocked
                try:
                    await f.runtime.driver.verify_successor_adoption(identity, link)
                finally:
                    saver.aget_tuple = original

            f.runtime.require_successor_adopted = adopt
            driver = self.base.driver(saver)
            task = asyncio.create_task(driver.advance(position))
            try:
                await asyncio.wait_for(entered.wait(), 10)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertFalse((await driver.stop_and_drain(timeout=0)).driver_stopped)
                self.assertTrue(saver.driver_active(f.identity.graph_thread_id))
            finally:
                release.set()
                await f.stop(driver)
                saver.aget_tuple = original
            self.assertFalse(saver.driver_active(f.identity.graph_thread_id))
            self.assertEqual((f.runtime.adoption_calls, f.runtime.successor_attempts), (0, []))
            snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
            self.assertNotIn("compaction_adopted_protocol", snapshot.tasks[0].state.values)

    async def test_pending_state10_never_supplies_active_adoption_proof(self):
        old = pending_support.SuccessorRunTests()
        old.addCleanup = self.addCleanup
        old.setUp()
        f = old.f
        async with open_checkpoint_store(f.path) as saver:
            position = await old.gate(saver)
            link = (await f.runtime.driver.inspect_compaction_link(position)).link
            driver = old.driver(saver)
            checked = []

            async def read():
                with graph_dispatch(position), self.assertRaisesRegex(GraphConflict, "state11"):
                    await driver.verify_successor_adoption(f.identity, link)
                checked.append(True)

            try:
                await driver._owned(read)
            finally:
                await f.stop(driver)
            self.assertEqual(checked, [True])
            self.assertEqual(len(f.runtime.attempts), 1)


if __name__ == "__main__":
    unittest.main()
