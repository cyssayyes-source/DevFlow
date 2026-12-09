"""Actual state11 checkpoints with fixture receipts, not business adoption."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import unittest

from devflow.agent.adopted_successor_run import compile_compaction_adopted_run_graph
from devflow.agent.decisions import DecisionSource, PlanProposal
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.agent.successor_run import compile_compaction_successor_run_graph, document
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_PROTOCOL, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_link import PreparedCompactionLink, SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution
from tests.agent import test_compaction_successor_run as support
from tests.agent import test_logical_run as logical_support


class AdoptedFixture(support.SuccessorFixture):
    def __init__(self, path):
        super().__init__(path)
        self.adopted = True
        self.link = None
        self.adoption_calls = 0
        self.successor_attempts = []
        self.successor_retry = False
        self.probe = None
        self.validated = 0

    async def require_successor_adopted(self, identity, link):
        self.adoption_calls += 1
        if not self.adopted:
            raise ModelGraphError("Fixture adoption refused")
        if identity != link.preparation.identity or link.successor != self.successor:
            raise AssertionError("Fixture adoption changed original binding")
        self.link = link

    async def request_model_once(self, identity, step):
        if step.role == "compactor":
            return await super().request_model_once(identity, step)
        if self.successor is None:
            return await logical_support.LogicalRuntime.request_model_once(self, identity, step)
        if not self.adopted or self.link is None or self.link.preparation.step != step:
            raise ModelGraphError("Fixture current adoption refused")
        if self.probe is not None:
            await self.probe(identity, self.link)
        await self.driver.verify_successor_step(identity, self.link)
        try:
            await self.driver.verify_prepared_step(identity, step)
        except GraphConflict:
            pass
        else:
            raise AssertionError("Ordinary verifier accepted the successor")
        self.successor_attempts.append(step)
        if self.successor_retry:
            return ModelOutcome(step.model_step_id, "retry_wait", "successor_attempt_" + str(len(self.successor_attempts)),
                                retry_ref="successor_retry", error_code="MODEL_RATE_LIMITED")
        return ModelOutcome(step.model_step_id, "accepted", "successor_attempt", "successor_response")

    async def resolve_model_retry(self, identity, step, outcome):
        if step.role == "compactor":
            return await super().resolve_model_retry(identity, step, outcome)
        await self.driver.verify_successor_step(identity, self.link, outcome=outcome)
        for changed in (replace(outcome, retry_ref="foreign"), replace(outcome, attempt_id="foreign")):
            try:
                await self.driver.verify_successor_step(identity, self.link, outcome=changed)
            except GraphConflict:
                pass
            else:
                raise AssertionError("Changed retry outcome accepted")
        return ModelRetryResolution(identity, step, outcome, self.retry_disposition,
                                    "successor_resolution_" + self.retry_disposition)

    async def current_decision_basis(self, identity, step):
        if step.model_step_id == "successor_step":
            return self.current_basis()
        return await super().current_decision_basis(identity, step)

    async def load_role_decision(self, identity, outcome):
        if outcome.model_step_id == "successor_step":
            self.validated += 1
            return PlanProposal(DecisionSource(self.current_basis(), outcome.model_step_id,
                                outcome.attempt_id, outcome.response_ref), "proposal-one")
        return await super().load_role_decision(identity, outcome)


class AdoptedSuccessorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = support.SuccessorRunTests()
        self.base.addCleanup = self.addCleanup
        self.base.setUp()
        self.f = self.base.f
        self.f.runtime = AdoptedFixture(self.f.root / "adopted.sqlite3")
        self.addCleanup(self.f.runtime.close)
        self.f.identity = GraphIdentity("run-1", "thread-1", 1, ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION)
        self.f.driver = self.driver

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def graph(self, saver):
        r = self.f.runtime
        return compile_compaction_adopted_run_graph(r, saver, logical_runtime=r, retry_resolver=r,
            compaction_runtime=r, successor_runtime=r, adoption_runtime=r, max_tool_calls=4)

    def driver(self, saver):
        driver = DurableGraphAdapter(self.graph(saver), saver, self.f.identity)
        self.f.runtime.driver = driver
        return driver

    async def gate(self, saver):
        return await self.base.gate(saver)

    async def send_boundary(self, saver):
        position = await self.gate(saver)
        self.f.runtime.link = (await self.f.runtime.driver.inspect_compaction_link(position)).link
        position = await self.f.advance(saver, position)
        self.assertEqual(position.tasks[-1].node, "request_once")
        self.assertEqual(self.f.runtime.successor_attempts, [])
        return position

    async def test_adoption_and_send_are_separate_stops_and_result_keeps_root_request(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.gate(saver)
            proof = await f.runtime.driver.inspect_compaction_link(position)
            self.assertEqual((f.runtime.adoption_calls, f.runtime.successor_attempts), (0, []))
            self.assertEqual(proof.link.preparation.ordinal, 2)
        async with open_checkpoint_store(f.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            self.assertEqual(await driver.inspect_compaction_link(position), proof)
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "request_once")
            self.assertEqual((f.runtime.adoption_calls, len(f.runtime.successor_attempts)), (1, 0))
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, position, lambda item: item.next_nodes == ("dispatch_decision",))
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertEqual(values["model_request"], asdict(f.runtime.binding.original_request))
            self.assertEqual(values["model_step"], asdict(proof.link.preparation.step))
            self.assertEqual(values["compaction_link"], document(proof.link))
            self.assertEqual(values["compaction_adopted_protocol"], ADOPTED_PROTOCOL)
            self.assertEqual(values["model_outcome"]["kind"], "accepted")
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts), len(f.runtime.successor_attempts)), (2, 1, 1))
            self.assertEqual(f.runtime.validated, 1)
            position = await f.advance(saver, position)
            self.assertEqual(position.next_nodes, ("input_sync",))
            self.assertIsNotNone(f.runtime.db.execute("SELECT value FROM receipts WHERE key='plan'").fetchone())

    async def test_refused_adoption_never_reaches_send(self):
        f = self.f
        f.runtime.adopted = False
        async with open_checkpoint_store(f.path) as saver:
            position = await self.gate(saver)
            with self.assertRaisesRegex(ModelGraphError, "adoption refused"):
                await f.advance(saver, position)
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.successor_attempts)), (2, 0))

    async def test_wait_ready_reopen_and_superseded_preserve_original_step(self):
        f = self.f
        f.runtime.successor_retry = True
        async with open_checkpoint_store(f.path) as saver:
            position = await self.send_boundary(saver)
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            for _ in range(2):
                position = await f.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "retry_gate")
            self.assertEqual(len(f.runtime.successor_attempts), 1)
        async with open_checkpoint_store(f.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            f.runtime.retry_disposition = "ready"
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "request_once")
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            f.runtime.retry_disposition = "superseded"
            position = await f.until(saver, await f.advance(saver, position),
                                     lambda item: item.next_nodes == ("dispatch_decision",))
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertEqual(values["model_outcome"]["kind"], "stale")
            self.assertEqual(values["model_retry_resolution"]["original_outcome"]["attempt_id"], "successor_attempt_2")
            self.assertEqual(values["compaction_link"], document(f.runtime.link))
            self.assertEqual((len(f.runtime.preparations), f.runtime.adoption_calls), (2, 1))
            self.assertEqual(len(set(f.runtime.successor_attempts)), 1)

    async def test_final_slot_limit_has_no_adoption_or_execution(self):
        f = self.f
        f.runtime.maximum = 1
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.base.result(saver)
            position = await f.until(saver, position, lambda item: item.next_nodes == ("successor_limit",))
            proof = await StoppedModelLoopReader(f.runtime.driver).inspect_model_loop_limit(position)
            self.assertEqual(proof.limit.request, f.runtime.successor.request)
            self.assertEqual((f.runtime.adoption_calls, f.runtime.successor_attempts), (0, []))
            self.assertEqual(len(f.runtime.preparations), 2)
            position = await f.advance(saver, position)
            self.assertEqual((await StoppedModelLoopReader(f.runtime.driver).inspect_model_loop_limit(position)).limit, proof.limit)

    async def test_state10_and_state11_compilers_reject_each_others_identity(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            r = f.runtime
            old = compile_compaction_successor_run_graph(r, saver, logical_runtime=r, retry_resolver=r,
                compaction_runtime=r, successor_runtime=r, max_tool_calls=4)
            identity = replace(f.identity, graph_version=SUCCESSOR_GRAPH_VERSION, state_schema_version=SUCCESSOR_STATE_VERSION)
            for graph, claimed in ((old, f.identity), (self.graph(saver), identity),
                                   (self.graph(saver), replace(f.identity, state_schema_version=10))):
                with self.assertRaises(GraphConflict):
                    DurableGraphAdapter(graph, saver, claimed)

    async def test_unselected_compaction_keeps_ordinary_model_preparation_and_proof(self):
        f = self.f
        f.runtime.selected = False
        f.runtime.checkpoints = True
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await f.start(saver),
                                     lambda item: item.next_nodes == ("dispatch_decision",))
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertEqual(values["model_outcome"]["kind"], "accepted")
            self.assertIsNone(values["compaction_link"])
            self.assertEqual((f.runtime.adoption_calls, f.runtime.successor_attempts), (0, []))
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 1))

    async def test_active_proof_rejects_changed_link_adoption_history_parent_and_writes(self):
        f = self.f
        checked = []
        async with open_checkpoint_store(f.path) as saver:
            position = await self.send_boundary(saver)

            async def probe(identity, link):
                driver = f.runtime.driver
                for changed in (
                    replace(link, successor=replace(link.successor, ready_ref="foreign")),
                    replace(link, preparation=replace(link.preparation, decision_ref="foreign")),
                ):
                    with self.assertRaises(GraphConflict):
                        await driver.verify_successor_step(identity, changed)
                    checked.append("binding")
                snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
                current = await saver.aget_tuple(snapshot.tasks[0].state.config)
                gate = await saver.aget_tuple(current.parent_config)
                for record, field, value in (
                    (gate, "compaction_link", document(replace(link, successor=replace(link.successor, ready_ref="foreign")))),
                    (current, "compaction_adopted_protocol", "foreign"),
                    (current, "model_retry_ready", True),
                    (current, "model_step", {**asdict(link.preparation.step), "input_ref": "foreign"}),
                ):
                    changed = deepcopy(record.checkpoint)
                    changed["channel_values"][field] = value
                    await saver.aput(record.parent_config, changed, record.metadata, {})
                    try:
                        with self.assertRaises(GraphConflict):
                            await driver.verify_successor_step(identity, link)
                        checked.append(field)
                    finally:
                        await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
                await saver.aput(current.parent_config, current.checkpoint,
                                 {**current.metadata, "parents": {"": "foreign"}}, {})
                try:
                    with self.assertRaises(GraphConflict):
                        await driver.verify_successor_step(identity, link)
                    checked.append("parent")
                finally:
                    await saver.aput(current.parent_config, current.checkpoint, current.metadata, {})
                config = gate.config["configurable"]
                await saver.aput_writes(gate.config, [("__resume__", "foreign")], "foreign-task")
                try:
                    with self.assertRaises(GraphConflict):
                        await driver.verify_successor_step(identity, link)
                    checked.append("writes")
                finally:
                    await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? AND task_id=?",
                        (config["thread_id"], config["checkpoint_ns"], config["checkpoint_id"], "foreign-task"))
                    await saver.conn.commit()
                await driver.verify_successor_step(identity, link)

            f.runtime.probe = probe
            await f.advance(saver, position)
            self.assertEqual(len(checked), 8)
            self.assertEqual(len(f.runtime.successor_attempts), 1)

    async def test_cancelled_active_proof_keeps_actual_reader_until_drain_and_never_sends(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.send_boundary(saver)
            entered, release = asyncio.Event(), asyncio.Event()
            original = saver.aget_tuple

            async def blocked(config):
                entered.set()
                await release.wait()
                return await original(config)

            async def probe(identity, link):
                saver.aget_tuple = blocked
                try:
                    await f.runtime.driver.verify_successor_step(identity, link)
                finally:
                    saver.aget_tuple = original

            f.runtime.probe = probe
            driver = self.driver(saver)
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
            self.assertEqual(f.runtime.successor_attempts, [])
            self.assertEqual(len(f.runtime.preparations), 2)


if __name__ == "__main__":
    unittest.main()
