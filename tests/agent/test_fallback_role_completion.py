"""Actual graph/saver role composition; receipts and model replies are fixtures."""

from dataclasses import asdict, replace
import json
import unittest

from devflow.agent.compaction_documents import COMPACTION_RESET_FIELDS
from devflow.agent.fallback_run import FALLBACK_RESET_FIELDS
from devflow.agent.graph_adapter import GraphConflict
from devflow.agent.logical_model import preparation
from devflow.agent.successor_run import SUCCESSOR_RESET_FIELDS
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.ports.agent import ModelOutcome, PreparedModelStep
from devflow.agent.state.compaction_fallback import CompactionFallback
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from tests.agent import test_compaction_fallback_run as support


class RoleFallbackFixture(support.FallbackFixture):
    def __init__(self, path, selected_roles):
        super().__init__(path)
        self.selected_roles = selected_roles
        self.maximum = 5 + sum(role in selected_roles for role in
                               ("planner", "actor", "actor", "evaluator", "reporter"))
        self.checkpoints = True

    async def load_compaction_request(self, identity, original_request):
        self.selected = original_request.role in self.selected_roles
        return await super().load_compaction_request(identity, original_request)

    async def prepare_compaction_step(self, identity, request):
        await self.driver.verify_compaction_preparation(identity, request)
        if request != self.binding:
            raise AssertionError("Summary request changed its original registration")
        key = "logical:" + request.summary_request.request_id
        existing = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if existing:
            return preparation(json.loads(existing[0]))
        count = self.db.execute("SELECT count(*) FROM receipts WHERE key LIKE 'logical:%'").fetchone()[0]
        if count >= self.maximum:
            result = ModelLoopLimit(identity, request.summary_request, "limit-summary", "c" * 64,
                                    self.maximum, self.maximum)
        else:
            step = PreparedModelStep(request.summary_request.request_id, request.summary_request.request_id,
                                     "compactor", request.context_ref.artifact_id, request.context_ref.sha256)
            result = PreparedLogicalModel(identity, request.summary_request, step,
                "prepared-" + request.summary_request.request_id, "c" * 64, count + 1, self.maximum)
        self.put(key, asdict(result))
        self.preparations.append(result)
        return result

    async def request_model_once(self, identity, step):
        result = await super().request_model_once(identity, step)
        if step.role == "compactor":
            return replace(result, attempt_id="attempt-" + step.model_step_id,
                           response_ref="response-" + step.model_step_id)
        return result


class FallbackRoleCompletionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = support.FallbackRunTests()
        self.base.addCleanup = self.addCleanup
        self.base.setUp()
        self.f = self.base.f

    async def asyncSetUp(self):
        await self.base.asyncSetUp()

    async def complete(self, selected_roles):
        f = self.f
        runtime = RoleFallbackFixture(f.root / "role-fallback.sqlite3", selected_roles)
        self.addCleanup(runtime.close)
        f.runtime = runtime
        routes, results, dispatches = [], [], []
        async with open_checkpoint_store(f.path) as saver:
            position = await f.start(saver)
            for _ in range(180):
                driver = runtime.driver
                values = (await driver.graph.aget_state(driver.config)).values
                if position.kind == "completion_candidate":
                    break
                if position.next_nodes == ("compaction_route",):
                    request = values["model_request"]
                    if not routes or routes[-1] != request:
                        routes.append(request)
                    reset = COMPACTION_RESET_FIELDS | SUCCESSOR_RESET_FIELDS | FALLBACK_RESET_FIELDS
                    for field in reset - {"compaction_retry_ready"}:
                        self.assertIsNone(values[field], field)
                    self.assertIs(values["compaction_retry_ready"], False)
                    self.assertIsNone(values["model_step"])
                    self.assertIsNone(values["model_outcome"])
                elif position.next_nodes == ("compaction_ready",):
                    proof = await driver.inspect_compaction_result(position)
                    if not results or results[-1] != proof:
                        results.append(proof)
                    request = proof.request.original_request
                    runtime.fallback = CompactionFallback(proof,
                        ArtifactRef("input-" + request.request_id, "a" * 64, 100, "restricted_raw"),
                        "compaction_fallback_" + request.request_id)
                elif position.next_nodes == ("dispatch_decision",):
                    request = values["model_request"]
                    outcome = values["model_outcome"]
                    decision = await runtime.load_role_decision(f.identity,
                        ModelOutcome(**outcome))
                    self.assertEqual(decision.source.model_step_id, values["model_step"]["model_step_id"])
                    self.assertEqual(values["model_step"]["request_id"], request["request_id"])
                    self.assertEqual(values["logical_model_preparation"]["request"], request)
                    if request["role"] in selected_roles:
                        self.assertEqual(values["compaction_continuation_kind"], "fallback")
                        self.assertEqual(values["compaction_outcome"]["kind"], "accepted")
                        self.assertNotEqual(outcome["model_step_id"], values["compaction_step"]["model_step_id"])
                    else:
                        self.assertIsNone(values["prepared_fallback"])
                        self.assertIsNone(values["compaction_outcome"])
                    if not dispatches or dispatches[-1] != request:
                        dispatches.append(request)
                position = await f.advance(saver, position)
            else:
                self.fail("Role fallback graph did not reach completion")

            expected_roles = ["planner", "actor", "actor", "evaluator", "reporter"]
            self.assertEqual([item["role"] for item in routes], expected_roles)
            self.assertEqual(dispatches, routes)
            self.assertEqual(runtime.model_requests, expected_roles)
            self.assertEqual([item.request.original_request.role for item in results],
                             [role for role in expected_roles if role in selected_roles])
            self.assertEqual([item.ordinal for item in runtime.preparations], list(range(1, runtime.maximum + 1)))
            self.assertEqual(len({item.step.model_step_id for item in runtime.preparations}), runtime.maximum)
            self.assertEqual(runtime.preparations[-1].request.role, "reporter")
            self.assertEqual((runtime.staged, runtime.acceptances, runtime.adoption_calls), (1, 1, 0))
            self.assertEqual(runtime.executed, ["call-one", "call-two"])
            self.assertEqual(len(runtime.fallback_attempts), len(results))
            await driver.verify_completion_candidate(position, "completion-one")
            with self.assertRaises(GraphConflict):
                await driver.verify_completion_candidate(position, "foreign-completion")
            saved = await f.rows(saver)
            receipts = tuple(runtime.db.execute("SELECT * FROM receipts ORDER BY key"))
            calls = (len(runtime.attempts), len(runtime.fallback_attempts), len(runtime.model_requests))

        async with open_checkpoint_store(f.path) as saver:
            driver = self.base.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            await driver.verify_completion_candidate(position, "completion-one")
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)
            self.assertEqual(await f.rows(saver), saved)
            self.assertEqual(tuple(runtime.db.execute("SELECT * FROM receipts ORDER BY key")), receipts)
            self.assertEqual((len(runtime.attempts), len(runtime.fallback_attempts), len(runtime.model_requests)), calls)

    async def test_all_roles_fallback_and_last_admitted_report_reopens_as_completion(self):
        await self.complete({"planner", "actor", "evaluator", "reporter"})

    async def test_actor_fallback_clears_before_ordinary_evaluation_and_report(self):
        await self.complete({"actor"})


if __name__ == "__main__":
    unittest.main()
