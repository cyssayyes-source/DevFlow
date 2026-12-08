"""Real saver candidate; deterministic receipts are not A's compactor ledger."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import json
import unittest

from devflow.agent.compaction_documents import compaction_request
from devflow.agent.compaction_run import compile_compaction_run_graph
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.logical_model import preparation
from devflow.agent.role_preparation import compile_role_preparation_run_graph, StoppedRolePreparationReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution
from devflow.runtime.ports.role_preparation import ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION
from tests.agent import test_logical_run as support


class CompactionFixture(support.LogicalRuntime):
    def __init__(self, path):
        super().__init__(path)
        self.selected = True
        self.summary_outcome = "accepted"
        self.binding = None
        self.bad_preparation = False
        self.binding_checks = []

    async def load_compaction_request(self, identity, original_request):
        await self.driver.verify_compaction_route(identity, original_request)
        if not self.selected:
            return None
        key = "selection:" + original_request.request_id
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row:
            self.binding = compaction_request(json.loads(row[0]))
        else:
            self.binding = CompactionRequest(identity, original_request,
                ModelRoleRequest("summary_" + original_request.request_id, "compactor", "selection_one"),
                ArtifactRef("summary_input", "a" * 64, 300, "restricted_raw"), "b" * 64, "request_receipt")
            self.put(key, asdict(self.binding))
        return self.binding

    async def prepare_compaction_step(self, identity, request):
        await self.driver.verify_compaction_preparation(identity, request)
        if request != self.binding or identity != request.identity:
            raise AssertionError("Compactor preparation changed the fixture registration")
        key = "logical:" + request.summary_request.request_id
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row:
            return preparation(json.loads(row[0]))
        count = self.db.execute("SELECT count(*) FROM receipts WHERE key LIKE 'logical:%'").fetchone()[0]
        if count >= self.maximum:
            result = ModelLoopLimit(identity, request.summary_request, "limit_summary", "c" * 64, self.maximum, self.maximum)
        else:
            step = PreparedModelStep(request.summary_request.request_id, "summary_step", "compactor",
                "foreign_input" if self.bad_preparation else request.context_ref.artifact_id, request.context_ref.sha256)
            result = PreparedLogicalModel(identity, request.summary_request, step, "prepared_summary", "c" * 64,
                                          count + 1, self.maximum)
        self.put(key, asdict(result))
        self.preparations.append(result)
        return result

    async def request_model_once(self, identity, step):
        if step.role != "compactor":
            return await super().request_model_once(identity, step)
        for invalid in (replace(self.binding, decision_ref="different"),
                        replace(self.binding, context_ref=replace(self.binding.context_ref, size_bytes=301))):
            try:
                await self.driver.verify_compaction_step(identity, invalid, step)
            except GraphConflict:
                self.binding_checks.append(invalid)
            else:
                raise AssertionError("Changed complete binding authorized a request")
        try:
            await self.driver.verify_prepared_step(identity, step)
        except GraphConflict:
            pass
        else:
            raise AssertionError("Ordinary verifier accepted a compactor")
        await self.driver.verify_compaction_step(identity, self.binding, step)
        self.attempts.append(step)
        if self.retry:
            return ModelOutcome(step.model_step_id, "retry_wait", "summary_attempt_" + str(len(self.attempts)),
                                retry_ref="summary_retry", error_code="MODEL_RATE_LIMITED")
        if self.summary_outcome != "accepted":
            return ModelOutcome(step.model_step_id, self.summary_outcome, "summary_attempt",
                                error_code="MODEL_RESULT_REFUSED")
        return ModelOutcome(step.model_step_id, "accepted", "summary_attempt", "summary_response")

    async def resolve_model_retry(self, identity, step, outcome):
        if step.role != "compactor":
            return await super().resolve_model_retry(identity, step, outcome)
        await self.driver.verify_compaction_step(identity, self.binding, step, outcome=outcome)
        return ModelRetryResolution(identity, step, outcome, self.retry_disposition,
                                    "summary_resolution_" + self.retry_disposition)

    async def load_role_decision(self, identity, outcome):
        if outcome.model_step_id == "summary_step":
            raise AssertionError("Compactor entered ordinary role validation")
        return await super().load_role_decision(identity, outcome)


class CompactionRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = support.LogicalRunTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.f.runtime = CompactionFixture(self.f.root / "compaction-receipts.sqlite3")
        self.addCleanup(self.f.runtime.close)
        self.f.identity = GraphIdentity("run-1", "thread-1", 1, COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION)
        self.f.driver = self.driver

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def driver(self, saver):
        f = self.f
        driver = DurableGraphAdapter(compile_compaction_run_graph(f.runtime, saver,
            logical_runtime=f.runtime, retry_resolver=f.runtime, compaction_runtime=f.runtime, max_tool_calls=4),
            saver, f.identity)
        f.runtime.driver = driver
        return driver

    async def route(self, saver):
        f = self.f
        position = await f.until(saver, await f.start(saver), lambda value: value.next_nodes == ("compaction_route",))
        proof = await StoppedRolePreparationReader(f.runtime.driver).inspect_role_preparation(position)
        self.assertEqual((proof.request.role, proof.trigger_ref), ("planner", "initial-snapshot"))
        self.assertEqual((f.runtime.preparations, f.runtime.attempts), ([], []))
        return position, proof

    async def result(self, saver, start=None):
        f = self.f
        if start is None:
            start, _ = await self.route(saver)
        return await f.until(saver, start, lambda value: value.next_nodes[0] in {
            "compaction_ready", "compaction_result", "compaction_limit"})

    async def test_complete_registration_and_new_compiler_identity_are_required(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            graph = compile_compaction_run_graph(f.runtime, saver, logical_runtime=f.runtime,
                retry_resolver=f.runtime, compaction_runtime=f.runtime, max_tool_calls=4)
            old_identity = replace(f.identity, graph_version=ROLE_PREPARATION_GRAPH_VERSION,
                                   state_schema_version=ROLE_PREPARATION_STATE_VERSION)
            old_graph = compile_role_preparation_run_graph(f.runtime, saver, logical_runtime=f.runtime,
                retry_resolver=f.runtime, max_tool_calls=4)
            for candidate, identity in ((graph, old_identity), (old_graph, f.identity),
                                       (graph, replace(f.identity, state_schema_version=8))):
                with self.assertRaises(GraphConflict):
                    DurableGraphAdapter(candidate, saver, identity)
            _, facts = await self.route(saver)
            await f.advance(saver, facts.position)
            selected = f.runtime.binding
            original = asdict(selected)
            for key, value in (("binding_sha256", "bad"), ("decision_ref", ""),
                               ("summary_request", asdict(facts.request)),
                               ("context_ref", asdict(replace(selected.context_ref, classification="redacted_projection"))),
                               ("original_request", asdict(selected.summary_request)), ("extra", True)):
                with self.subTest(key=key), self.assertRaises(ModelGraphError):
                    compaction_request({**original, key: value})

    async def test_unselected_task_keeps_original_model_and_completion_path(self):
        f = self.f
        f.runtime.selected = False
        f.runtime.checkpoints = True
        async with open_checkpoint_store(f.path) as saver:
            position, _ = await self.route(saver)
            position = await f.until(saver, position, lambda value: value.kind == "completion_candidate")
            self.assertEqual(f.runtime.model_requests, ["planner", "actor", "actor", "evaluator", "reporter"])
            self.assertEqual([item.ordinal for item in f.runtime.preparations], [1, 2, 3, 4, 5])
            self.assertEqual(f.runtime.staged, 1)
            await f.runtime.driver.verify_completion_candidate(position, "completion-one")

    async def test_accepted_exchange_reopens_and_inert_gate_never_dispatches_task(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            original, role = await self.route(saver)
            position = await self.result(saver, original)
            self.assertEqual(position.next_nodes, ("compaction_ready",))
            proof = await f.runtime.driver.inspect_compaction_result(position)
            self.assertEqual(proof.request.original_request, role.request)
            self.assertEqual(proof.preparation.ordinal, 1)
            self.assertEqual(proof.outcome.kind, "accepted")
            self.assertIsNone(proof.retry_resolution)
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts), f.runtime.staged), (1, 1, 0))
            self.assertEqual(f.runtime.model_requests, [])
            self.assertEqual(len(f.runtime.binding_checks), 2)
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertEqual(values["model_request"], asdict(role.request))
            self.assertEqual((values["role"], values["trigger_ref"], values["input_cursor"]),
                ("planner", role.trigger_ref, {"applied_input_seq": 0, "context_revision": 0}))
            self.assertTrue(all(values[key] is None for key in ("model_step", "model_outcome", "logical_model_preparation", "completion")))
            rows = await f.rows(saver)
            receipts = tuple(f.runtime.db.execute("SELECT * FROM receipts ORDER BY key"))
        async with open_checkpoint_store(f.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            self.assertEqual(await driver.inspect_compaction_result(position), proof)
            self.assertEqual(await f.rows(saver), rows)
            for _ in range(2):
                position = await f.advance(saver, position)
                replay = await f.runtime.driver.inspect_compaction_result(position)
                self.assertEqual((replay.request, replay.preparation, replay.outcome),
                                 (proof.request, proof.preparation, proof.outcome))
            self.assertEqual(tuple(f.runtime.db.execute("SELECT * FROM receipts ORDER BY key")), receipts)
            self.assertEqual((len(f.runtime.attempts), f.runtime.model_requests, f.runtime.staged), (1, [], 0))

    async def test_retry_reopens_same_preparation_and_complete_original_binding(self):
        f = self.f
        f.runtime.retry = True
        async with open_checkpoint_store(f.path) as saver:
            position, _ = await self.route(saver)
            position = await f.until(saver, position, lambda value: value.tasks[-1].node == "retry_gate")
            position = await f.advance(saver, position)
            facts = await f.runtime.driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.model_retry.step.role, "compactor")
        async with open_checkpoint_store(f.path) as saver:
            f.runtime.retry_disposition = "ready"
            position = await f.until(saver, await f.advance(saver, position),
                                     lambda value: value.tasks[-1].node == "request_once")
            f.runtime.retry = False
            position = await self.result(saver, position)
            proof = await f.runtime.driver.inspect_compaction_result(position)
            self.assertEqual(proof.retry_resolution.original_outcome.kind, "retry_wait")
            self.assertEqual(proof.retry_resolution.disposition, "ready")
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 2))
            self.assertEqual(len(set(f.runtime.attempts)), 1)
            root = await saver.aget_tuple(f.runtime.driver.config)
            wrapper = await f.runtime.driver.graph.aget_state(root.parent_config, subgraphs=True)
            completed = await saver.aget_tuple(wrapper.tasks[0].state.config)
            before_send = await saver.aget_tuple(completed.parent_config)
            changed = deepcopy(before_send.checkpoint)
            changed["channel_values"]["model_outcome"]["retry_ref"] = "foreign_retry"
            await saver.aput(before_send.parent_config, changed, before_send.metadata, {})
            try:
                with self.assertRaises(GraphConflict):
                    await f.runtime.driver.inspect_compaction_result(position)
            finally:
                await saver.aput(before_send.parent_config, before_send.checkpoint, before_send.metadata, {})
            self.assertEqual(await f.runtime.driver.inspect_compaction_result(position), proof)

    async def test_superseded_retry_stops_with_original_retry_and_no_task_send(self):
        f = self.f
        f.runtime.retry = True
        f.runtime.retry_disposition = "superseded"
        async with open_checkpoint_store(f.path) as saver:
            position = await self.result(saver)
            self.assertEqual(position.next_nodes, ("compaction_result",))
            proof = await f.runtime.driver.inspect_compaction_result(position)
            self.assertEqual(proof.outcome.kind, "stale")
            self.assertEqual(proof.outcome.attempt_id, proof.retry_resolution.original_outcome.attempt_id)
            self.assertEqual(proof.retry_resolution.disposition, "superseded")
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts), f.runtime.model_requests), (1, 1, []))

    async def test_limit_is_summary_receipt_without_attempt_or_ordinary_preparation(self):
        f = self.f
        f.runtime.maximum = 1
        f.runtime.put("logical:used", {})
        async with open_checkpoint_store(f.path) as saver:
            position = await self.result(saver)
            proof = await f.runtime.driver.inspect_compaction_result(position)
            self.assertEqual(position.next_nodes, ("compaction_limit",))
            self.assertIsInstance(proof.preparation, ModelLoopLimit)
            self.assertEqual(proof.preparation.request, proof.request.summary_request)
            self.assertEqual(proof.preparation.consumed_loops, 1)
            self.assertIsNone(proof.outcome)
            self.assertEqual(f.runtime.attempts, [])
            self.assertEqual(f.runtime.model_requests, [])

    async def test_invalid_prepared_input_is_refused_before_any_attempt(self):
        f = self.f
        f.runtime.bad_preparation = True
        async with open_checkpoint_store(f.path) as saver:
            position, _ = await self.route(saver)
            position = await f.until(saver, position, lambda value: value.tasks[-1].node == "prepare_model_step")
            with self.assertRaisesRegex(ModelGraphError, "registered input"):
                await f.advance(saver, position)
            self.assertEqual(f.runtime.attempts, [])

    async def test_active_route_and_preparation_require_complete_original_dispatch(self):
        f = self.f
        original_load, original_prepare = f.runtime.load_compaction_request, f.runtime.prepare_compaction_step
        verified = []

        async def load(identity, request):
            for wrong in (replace(request, purpose_ref="foreign"), replace(request, request_id="foreign")):
                with self.assertRaises(GraphConflict):
                    await f.runtime.driver.verify_compaction_route(identity, wrong)
            verified.append("route")
            return await original_load(identity, request)

        async def prepare(identity, request):
            for wrong in (replace(request, decision_ref="foreign"),
                          replace(request, summary_request=replace(request.summary_request, purpose_ref="foreign"))):
                with self.assertRaises(GraphConflict):
                    await f.runtime.driver.verify_compaction_preparation(identity, wrong)
            verified.append("prepare")
            return await original_prepare(identity, request)

        f.runtime.load_compaction_request, f.runtime.prepare_compaction_step = load, prepare
        async with open_checkpoint_store(f.path) as saver:
            position, facts = await self.route(saver)
            with self.assertRaises(GraphConflict):
                await f.runtime.driver.verify_compaction_route(f.identity, facts.request)
            position = await f.until(saver, position, lambda value: value.tasks[-1].node == "prepare_model_step")
            self.assertEqual((f.runtime.preparations, f.runtime.attempts), ([], []))
            with self.assertRaises(GraphConflict):
                await f.runtime.driver.verify_compaction_preparation(f.identity, f.runtime.binding)
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "request_once")
            self.assertEqual((verified, len(f.runtime.preparations), f.runtime.attempts), (["route", "prepare"], 1, []))

    async def refused_outcome(self, kind):
        f = self.f
        f.runtime.summary_outcome = kind
        async with open_checkpoint_store(f.path) as saver:
            position = await self.result(saver)
            proof = await f.runtime.driver.inspect_compaction_result(position)
            self.assertEqual((position.next_nodes, proof.outcome.kind), (("compaction_result",), kind))
            self.assertIsNone(proof.retry_resolution)
            self.assertEqual((f.runtime.model_requests, f.runtime.staged, len(f.runtime.attempts)), ([], 0, 1))
            position = await f.advance(saver, position)
            self.assertEqual((await f.runtime.driver.inspect_compaction_result(position)).outcome, proof.outcome)
            self.assertEqual(len(f.runtime.attempts), 1)

    async def test_stale_result_does_not_send_original_task(self):
        await self.refused_outcome("stale")

    async def test_unavailable_result_does_not_send_original_task(self):
        await self.refused_outcome("unavailable")

    async def test_fault_result_does_not_send_original_task(self):
        await self.refused_outcome("fault")

    async def test_load_failure_never_falls_back_to_ordinary_request(self):
        f = self.f

        async def refused(identity, request):
            await f.runtime.driver.verify_compaction_route(identity, request)
            raise RuntimeError("original registration unavailable")

        f.runtime.load_compaction_request = refused
        async with open_checkpoint_store(f.path) as saver:
            position, _ = await self.route(saver)
            with self.assertRaisesRegex(RuntimeError, "original registration unavailable"):
                await f.advance(saver, position)
            self.assertEqual((f.runtime.preparations, f.runtime.attempts, f.runtime.model_requests), ([], [], []))

    async def test_stop_during_active_read_cannot_return_a_route_proof(self):
        f = self.f

        async def stopped(identity, request):
            driver = f.runtime.driver
            original = driver._expected

            async def close_after_read(expected):
                snapshot = await original(expected)
                self.assertFalse((await driver.stop_and_drain(timeout=0)).driver_stopped)
                return snapshot

            driver._expected = close_after_read
            try:
                return await driver.verify_compaction_route(identity, request)
            finally:
                driver._expected = original

        f.runtime.load_compaction_request = stopped
        async with open_checkpoint_store(f.path) as saver:
            position, _ = await self.route(saver)
            with self.assertRaisesRegex(GraphConflict, "stopped during"):
                await f.advance(saver, position)
            self.assertEqual((f.runtime.preparations, f.runtime.attempts), ([], []))

    async def test_active_send_and_retry_refuse_foreign_noncanonical_or_duplicate_writes(self):
        f = self.f
        f.runtime.retry, f.runtime.retry_disposition = True, "superseded"
        original_send, original_retry = f.runtime.request_model_once, f.runtime.resolve_model_retry
        checked = []
        async with open_checkpoint_store(f.path) as saver:
            async def attack(identity, step, outcome=None):
                driver = f.runtime.driver
                snapshot = await driver._snapshot()
                root = await saver.aget_tuple(snapshot.config)
                self.assertFalse(root.pending_writes)
                task_id = snapshot.tasks[0].id
                cases = [[("foreign_task", ())], [(task_id, None)], [(task_id, False)],
                         [(task_id, [])], [(task_id, ()), ("foreign_task", ())]]
                for writes in cases:
                    for task, value in writes:
                        await saver.aput_writes(root.config, [("__interrupt__", value)], task)
                    try:
                        with self.subTest(stage="retry" if outcome else "send", writes=writes), self.assertRaisesRegex(
                            GraphConflict,
                            "^(Model checkpoint has another pending task or interrupt|"
                            "Compactor ancestor has foreign or noncanonical static writes)$",
                        ):
                            await driver.verify_compaction_step(identity, f.runtime.binding, step, outcome=outcome)
                    finally:
                        await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns='' AND checkpoint_id=?",
                            (identity.graph_thread_id, root.config["configurable"]["checkpoint_id"]))
                        await saver.conn.commit()
                    checked.append("retry" if outcome else "send")

            async def send(identity, step):
                await attack(identity, step)
                return await original_send(identity, step)

            async def retry(identity, step, outcome):
                await attack(identity, step, outcome)
                return await original_retry(identity, step, outcome)

            f.runtime.request_model_once, f.runtime.resolve_model_retry = send, retry
            position = await self.result(saver)
            await f.runtime.driver.inspect_compaction_result(position)
            self.assertEqual(checked, ["send"] * 5 + ["retry"] * 5)

    async def test_changed_result_route_and_pending_writes_are_rejected(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.result(saver)
            driver = f.runtime.driver
            proof = await driver.inspect_compaction_result(position)
            root = await saver.aget_tuple(driver.config)
            wrapper = await saver.aget_tuple(root.parent_config)
            route = await saver.aget_tuple(wrapper.parent_config)
            for record, changes in (
                    (root, {"compaction_outcome": asdict(replace(proof.outcome, response_ref="foreign"))}),
                    (root, {"model_request": asdict(proof.request.summary_request)}),
                    (wrapper, {"compaction_request": asdict(replace(proof.request, decision_ref="foreign"))}),
                    (route, {"input_cursor": {"applied_input_seq": 1, "context_revision": 0}})):
                changed = deepcopy(record.checkpoint)
                changed["channel_values"].update(changes)
                await saver.aput(record.parent_config, changed, record.metadata, {})
                try:
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_compaction_result(position)
                finally:
                    await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            self.assertEqual(await driver.inspect_compaction_result(position), proof)
            await saver.aput_writes(root.config, [("__resume__", "foreign")], position.tasks[0].task_id)
            with self.assertRaises(GraphConflict):
                await driver.inspect_compaction_result(position)

    async def test_cancelled_result_inspection_keeps_original_saver_owner(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.result(saver)
            driver, original = f.runtime.driver, saver.aget_tuple
            entered, release = asyncio.Event(), asyncio.Event()

            async def delayed(config):
                entered.set()
                await release.wait()
                return await original(config)

            saver.aget_tuple = delayed
            task = asyncio.create_task(driver.inspect_compaction_result(position))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertFalse((await driver.stop_and_drain(timeout=0)).driver_stopped)
                self.assertTrue(saver.driver_active(f.identity.graph_thread_id))
            finally:
                release.set()
                await f.stop(driver)
                saver.aget_tuple = original
            await driver.inspect_compaction_result(position)


if __name__ == "__main__":
    unittest.main()
