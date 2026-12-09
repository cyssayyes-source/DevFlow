"""Actual state12 saver ancestry; fixture decisions are not A's runtime authority."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import json
import unittest

from devflow.agent.adopted_successor_run import compile_compaction_adopted_run_graph
from devflow.agent.compaction_boundary import verify_compaction_result_snapshot
from devflow.agent.fallback_run import compile_compaction_fallback_run_graph, document
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.logical_model import preparation
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome, PreparedModelStep, RunGraphError
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_PROTOCOL, FALLBACK_STATE_VERSION, CompactionFallback, PreparedCompactionFallback,
)
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution
from tests.agent import test_compaction_adopted_run as adopted_support
from tests.agent import test_compaction_run as compaction_support
from tests.agent.test_run_graph import AgentRuntimeFixture


class FallbackFixture(adopted_support.AdoptedFixture):
    def __init__(self, path):
        super().__init__(path)
        self.fallback = None
        self.prepared_fallback = None
        self.route_mode = "fallback"
        self.fallback_attempts = []
        self.fallback_retry = False
        self.fallback_probe = None
        self.prepare_probe = None

    async def load_compaction_continuation(self, identity, request):
        origin = await self.driver.verify_compaction_continuation(identity, request)
        if self.route_mode == "missing":
            return None
        if self.route_mode == "refused":
            raise ModelGraphError("Fixture continuation refused")
        if self.route_mode == "successor":
            return await self.load_compaction_successor(identity, request)
        current = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
        proof = await verify_compaction_result_snapshot(self.driver, current)
        if proof != self.fallback.result or proof.position != origin:
            raise ModelGraphError("Fixture fallback registration changed")
        return self.fallback

    async def prepare_fallback_step(self, identity, fallback):
        if self.prepare_probe is not None:
            await self.prepare_probe(identity, fallback)
        await self.driver.verify_fallback_preparation(identity, fallback)
        request = fallback.result.request.original_request
        key = "logical:" + request.request_id
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row:
            return preparation(json.loads(row[0]))
        count = self.db.execute("SELECT count(*) FROM receipts WHERE key LIKE 'logical:%'").fetchone()[0]
        if count >= self.maximum:
            result = ModelLoopLimit(identity, request, "fallback-limit", "c" * 64, self.maximum, self.maximum)
        else:
            reference = fallback.original_input_ref
            step = PreparedModelStep(request.request_id, request.request_id, request.role,
                                     "foreign-input" if self.bad_input else reference.artifact_id, reference.sha256)
            result = PreparedLogicalModel(identity, request, step, "fallback-prepared", "c" * 64, count + 1, self.maximum)
        self.put(key, asdict(result))
        self.preparations.append(result)
        if isinstance(result, PreparedLogicalModel):
            self.prepared_fallback = PreparedCompactionFallback(fallback, result)
        return result

    async def request_model_once(self, identity, step):
        if self.prepared_fallback is None or step != self.prepared_fallback.preparation.step:
            return await super().request_model_once(identity, step)
        if self.fallback_probe is not None:
            await self.fallback_probe(identity, self.prepared_fallback)
        await self.driver.verify_fallback_step(identity, self.prepared_fallback)
        try:
            await self.driver.verify_prepared_step(identity, step)
        except GraphConflict:
            pass
        else:
            raise AssertionError("Ordinary verifier accepted a fallback")
        self.fallback_attempts.append(step)
        if self.fallback_retry:
            return ModelOutcome(step.model_step_id, "retry_wait", "fallback-attempt-" + str(len(self.fallback_attempts)),
                                retry_ref="fallback-retry", error_code="MODEL_RATE_LIMITED")
        return await AgentRuntimeFixture.request_model_once(self, identity, step)

    async def resolve_model_retry(self, identity, step, outcome):
        if self.prepared_fallback is None or step != self.prepared_fallback.preparation.step:
            return await super().resolve_model_retry(identity, step, outcome)
        await self.driver.verify_fallback_step(identity, self.prepared_fallback, outcome=outcome)
        for changed in (replace(outcome, attempt_id="foreign"), replace(outcome, retry_ref="foreign")):
            try:
                await self.driver.verify_fallback_step(identity, self.prepared_fallback, outcome=changed)
            except GraphConflict:
                pass
            else:
                raise AssertionError("Foreign retry outcome accepted")
        return ModelRetryResolution(identity, step, outcome, self.retry_disposition,
                                    "fallback-resolution-" + self.retry_disposition)


class FallbackRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = compaction_support.CompactionRunTests()
        self.base.addCleanup = self.addCleanup
        self.base.setUp()
        self.f = self.base.f
        self.f.runtime = FallbackFixture(self.f.root / "fallback.sqlite3")
        self.addCleanup(self.f.runtime.close)
        self.f.identity = GraphIdentity("run-1", "thread-1", 1, FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)
        self.f.driver = self.driver

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def graph(self, saver):
        r = self.f.runtime
        return compile_compaction_fallback_run_graph(r, saver, logical_runtime=r, retry_resolver=r,
            compaction_runtime=r, successor_runtime=r, adoption_runtime=r, fallback_runtime=r, max_tool_calls=4)

    def driver(self, saver):
        driver = DurableGraphAdapter(self.graph(saver), saver, self.f.identity)
        self.f.runtime.driver = driver
        return driver

    async def result(self, saver):
        position = await self.base.result(saver)
        proof = await self.f.runtime.driver.inspect_compaction_result(position)
        self.f.runtime.fallback = CompactionFallback(proof, ArtifactRef("original-input", "a" * 64, 100, "restricted_raw"),
                                                     "compaction_fallback_" + "d" * 64)
        return position

    async def send_boundary(self, saver):
        return await self.f.until(saver, await self.result(saver),
                                 lambda item: item.next_nodes == ("fallback",) and item.tasks[-1].node == "request_once")

    async def test_original_input_and_summary_survive_reopen_and_return_to_ordinary_dispatch(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.send_boundary(saver)
            prepared = f.runtime.prepared_fallback
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts), f.runtime.fallback_attempts), (2, 1, []))
            rows = await f.rows(saver)
        async with open_checkpoint_store(f.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            self.assertEqual(await f.rows(saver), rows)
            with self.assertRaises(GraphConflict):
                await driver.verify_fallback_step(f.identity, prepared)
            position = await f.until(saver, position, lambda item: item.next_nodes == ("dispatch_decision",))
            self.assertEqual((await f.runtime.driver.inspect_stopped_boundary(position)).position, position)
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertEqual(values["model_request"], asdict(prepared.fallback.result.request.original_request))
            self.assertEqual(values["model_step"], asdict(prepared.preparation.step))
            self.assertEqual(values["compaction_outcome"], asdict(prepared.fallback.result.outcome))
            self.assertEqual(values["prepared_fallback"], document(prepared))
            self.assertEqual(values["compaction_fallback_protocol"], FALLBACK_PROTOCOL)
            self.assertEqual((prepared.preparation.ordinal, len(f.runtime.fallback_attempts), f.runtime.adoption_calls), (2, 1, 0))
            self.assertIsNone(values["compaction_successor"])
            position = await f.advance(saver, position)
            self.assertEqual(position.next_nodes, ("input_sync",))
            self.assertIsNotNone(f.runtime.db.execute("SELECT value FROM receipts WHERE key='plan'").fetchone())

    async def test_wait_ready_and_superseded_reopen_never_recount_original_step(self):
        f = self.f
        f.runtime.fallback_retry = True
        async with open_checkpoint_store(f.path) as saver:
            position = await f.advance(saver, await self.send_boundary(saver))
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            for _ in range(2):
                position = await f.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "retry_gate")
            facts = await f.runtime.driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.model_retry.step, f.runtime.prepared_fallback.preparation.step)
            self.assertEqual(len(f.runtime.fallback_attempts), 1)
        async with open_checkpoint_store(f.path) as saver:
            f.runtime.retry_disposition = "ready"
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "request_once")
            position = await f.advance(saver, position)
            f.runtime.retry_disposition = "superseded"
            position = await f.until(saver, await f.advance(saver, position), lambda item: item.next_nodes == ("dispatch_decision",))
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertEqual(values["model_outcome"]["kind"], "stale")
            self.assertEqual(values["model_retry_resolution"]["original_outcome"]["attempt_id"], "fallback-attempt-2")
            self.assertEqual(values["compaction_outcome"]["kind"], "accepted")
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts), len(f.runtime.fallback_attempts)), (2, 1, 2))
            self.assertEqual(len(set(f.runtime.fallback_attempts)), 1)

    async def test_last_slot_limit_preserves_summary_and_has_no_ordinary_send(self):
        f = self.f
        f.runtime.maximum = 1
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await self.result(saver), lambda item: item.next_nodes == ("fallback_limit",))
            proof = await StoppedModelLoopReader(f.runtime.driver).inspect_model_loop_limit(position)
            self.assertEqual(proof.limit.request, f.runtime.binding.original_request)
            for _ in range(2):
                position = await f.advance(saver, position)
                self.assertEqual((await StoppedModelLoopReader(f.runtime.driver).inspect_model_loop_limit(position)).limit, proof.limit)
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertIsNone(values["prepared_fallback"])
            self.assertIsNone(values["model_step"])
            self.assertEqual(values["compaction_outcome"]["kind"], "accepted")
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts), f.runtime.fallback_attempts), (2, 1, []))

    async def test_explicit_successor_route_keeps_adoption_and_original_live_proofs(self):
        f = self.f
        f.runtime.route_mode = "successor"
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await self.result(saver), lambda item: item.tasks[-1].node == "successor_adoption_gate")
            link = (await f.runtime.driver.inspect_compaction_link(position)).link
            position = await f.until(saver, position, lambda item: item.next_nodes == ("dispatch_decision",))
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertEqual(values["model_step"], asdict(link.preparation.step))
            self.assertEqual(values["compaction_continuation_kind"], "successor")
            self.assertIsNone(values["compaction_fallback"])
            self.assertEqual((f.runtime.adoption_calls, len(f.runtime.successor_attempts), f.runtime.fallback_attempts), (1, 1, []))

    async def test_missing_route_cannot_select_fallback(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.result(saver)
            f.runtime.route_mode = "missing"
            with self.assertRaises(RunGraphError):
                await f.advance(saver, position)
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 1))
            self.assertEqual(f.runtime.fallback_attempts, [])

    async def test_route_exception_cannot_select_fallback(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.result(saver)
            f.runtime.route_mode = "refused"
            with self.assertRaisesRegex(ModelGraphError, "Fixture continuation refused"):
                await f.advance(saver, position)
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 1))
            self.assertEqual(f.runtime.fallback_attempts, [])

    async def test_unselected_task_and_next_role_keep_no_fallback_state(self):
        f = self.f
        f.runtime.selected = False
        f.runtime.checkpoints = True
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await f.start(saver), lambda item: item.next_nodes == ("dispatch_decision",))
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 1))
            position = await f.until(saver, await f.advance(saver, position),
                                     lambda item: item.next_nodes == ("compaction_route",))
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            for key in ("compaction_continuation_kind", "compaction_fallback", "fallback_preparation",
                        "prepared_fallback", "fallback_result_kind"):
                self.assertIsNone(values[key])
            self.assertEqual(values["model_request"]["role"], "actor")
            self.assertEqual(f.runtime.fallback_attempts, [])

    async def test_active_proof_rejects_changed_binding_history_parent_and_writes(self):
        f = self.f
        checked = []
        async with open_checkpoint_store(f.path) as saver:
            position = await self.send_boundary(saver)

            async def probe(identity, prepared):
                driver = f.runtime.driver
                for changed in (
                    replace(prepared, fallback=replace(prepared.fallback, decision_ref="compaction_fallback_" + "e" * 64)),
                    replace(prepared, preparation=replace(prepared.preparation, decision_ref="foreign")),
                    replace(prepared, fallback=replace(prepared.fallback,
                        original_input_ref=replace(prepared.fallback.original_input_ref, size_bytes=101))),
                ):
                    with self.assertRaises(GraphConflict):
                        await driver.verify_fallback_step(identity, changed)
                    checked.append("binding")
                snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
                current = await saver.aget_tuple(snapshot.tasks[0].state.config)
                root = await saver.aget_tuple(snapshot.config)
                route = await saver.aget_tuple(root.parent_config)
                for record, field, value in (
                    (route, "compaction_outcome", {**asdict(prepared.fallback.result.outcome), "response_ref": "foreign"}),
                    (root, "compaction_continuation_kind", "successor"),
                    (current, "compaction_fallback_protocol", "foreign"),
                    (current, "model_retry_ready", True),
                    (current, "model_step", {**asdict(prepared.preparation.step), "input_ref": "foreign"}),
                ):
                    changed = deepcopy(record.checkpoint)
                    changed["channel_values"][field] = value
                    await saver.aput(record.parent_config, changed, record.metadata, {})
                    try:
                        with self.assertRaises(GraphConflict):
                            await driver.verify_fallback_step(identity, prepared)
                        checked.append(field)
                    finally:
                        await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
                await saver.aput(current.parent_config, current.checkpoint,
                                 {**current.metadata, "parents": {"": "foreign"}}, {})
                try:
                    with self.assertRaises(GraphConflict):
                        await driver.verify_fallback_step(identity, prepared)
                    checked.append("parent")
                finally:
                    await saver.aput(current.parent_config, current.checkpoint, current.metadata, {})
                config = current.config["configurable"]
                await saver.aput_writes(current.config, [("__resume__", "foreign")], "foreign-task")
                try:
                    with self.assertRaises(GraphConflict):
                        await driver.verify_fallback_step(identity, prepared)
                    checked.append("writes")
                finally:
                    await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? AND task_id=?",
                        (config["thread_id"], config["checkpoint_ns"], config["checkpoint_id"], "foreign-task"))
                    await saver.conn.commit()
                await driver.verify_fallback_step(identity, prepared)

            f.runtime.fallback_probe = probe
            await f.advance(saver, position)
            self.assertEqual(len(checked), 10)
            self.assertEqual(len(f.runtime.fallback_attempts), 1)

    async def test_changed_input_is_refused_before_checkpoint_or_send(self):
        f = self.f
        f.runtime.bad_input = True
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await self.result(saver), lambda item: item.tasks[-1].node == "prepare_fallback_step")
            with self.assertRaises(ValueError):
                await f.advance(saver, position)
            self.assertEqual(f.runtime.fallback_attempts, [])
            snapshot = await f.runtime.driver.graph.aget_state(f.runtime.driver.config, subgraphs=True)
            self.assertNotIn("prepared_fallback", snapshot.tasks[0].state.values)

    async def test_compiler_and_old_identity_cannot_be_mixed(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            r = f.runtime
            old = compile_compaction_adopted_run_graph(r, saver, logical_runtime=r, retry_resolver=r,
                compaction_runtime=r, successor_runtime=r, adoption_runtime=r, max_tool_calls=4)
            identity = replace(f.identity, graph_version=ADOPTED_GRAPH_VERSION, state_schema_version=ADOPTED_STATE_VERSION)
            for graph, claimed in ((old, f.identity), (self.graph(saver), identity),
                                   (self.graph(saver), replace(f.identity, state_schema_version=11))):
                with self.assertRaises(GraphConflict):
                    DurableGraphAdapter(graph, saver, claimed)

    async def test_cancelled_active_reader_keeps_original_work_and_prevents_send(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.send_boundary(saver)
            entered, release = asyncio.Event(), asyncio.Event()
            original = saver.aget_tuple
            async def blocked(config):
                entered.set()
                await release.wait()
                return await original(config)
            async def probe(identity, prepared):
                saver.aget_tuple = blocked
                try:
                    await f.runtime.driver.verify_fallback_step(identity, prepared)
                finally:
                    saver.aget_tuple = original
            f.runtime.fallback_probe = probe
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
            self.assertEqual(f.runtime.fallback_attempts, [])

    async def test_stopped_preparation_proof_does_not_count_or_send(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await self.result(saver),
                                     lambda item: item.tasks[-1].node == "prepare_fallback_step")
            entered, release = asyncio.Event(), asyncio.Event()
            original = saver.aget_tuple

            async def blocked(config):
                entered.set()
                await release.wait()
                return await original(config)

            async def probe(identity, fallback):
                saver.aget_tuple = blocked
                try:
                    await f.runtime.driver.verify_fallback_preparation(identity, fallback)
                finally:
                    saver.aget_tuple = original

            f.runtime.prepare_probe = probe
            driver = self.driver(saver)
            task = asyncio.create_task(driver.advance(position))
            try:
                await asyncio.wait_for(entered.wait(), 10)
                self.assertFalse((await driver.stop_and_drain(timeout=0)).driver_stopped)
                self.assertTrue(saver.driver_active(f.identity.graph_thread_id))
            finally:
                release.set()
                with self.assertRaises(GraphConflict):
                    await task
                await f.stop(driver)
                saver.aget_tuple = original
            self.assertEqual((len(f.runtime.preparations), f.runtime.prepared_fallback, f.runtime.fallback_attempts),
                             (1, None, []))


if __name__ == "__main__":
    unittest.main()
