"""Real profile creation and original Owner question flow with offline ChatModels.

Internal start/control are trusted test capabilities, not desktop authorization.
The provider profile and one-loop limit are fixed before actual Run creation.
"""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import os
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.agent.graph_documents import decode_graph_document
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION
from devflow.application.runs.control import PauseCommand
from devflow.application.common.credentials import ProviderBinding
from devflow.application.runs.graph import AppliedInputs, GraphPosition, ResumeIntent
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.models.ports import ModelBinding
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.tools.validation import canonical_bytes
from tests.integration import test_logical_execution_owner as support
from tests.runtime import test_attempt_dispatch as dispatch_support


setUpModule = dispatch_support.setUpModule


class LogicalOwnerQuestionContract:
    async def asyncSetUp(self):
        self.f = support.LogicalExecutionOwnerTests()
        f = self.f
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.provider_id, f.streaming, f.question_before_plan = self.provider_id, self.streaming, True

        def create_run(profile, key, session=None):
            # Adapt the existing profile template before creating any Run, using
            # the real registry, profile validator and immutable creation path.
            f.legacy_profile = profile
            value = profile.document()
            if self.provider_id == "deepseek":
                f.binding = ProviderBinding("question_deepseek", 1, "deepseek",
                    "deepseek.chat-completions.v1", "https://example.invalid/v1", "secret")
                SqliteProviderConfigurations(f.db).register(f.binding, expected_version=None)
            f.profile = {**value["model_binding"]["profile"], "provider_id": self.provider_id,
                "api_profile": f.binding.api_profile, "adapter_version": ADAPTER_VERSION}
            value.pop("loop_policy")
            value.update(version=2, graph_version=LOGICAL_RUN_GRAPH_VERSION,
                state_schema_version=LOGICAL_RUN_STATE_VERSION, actor_tools=[],
                streaming=self.streaming, provider_binding=asdict(f.binding))
            value["model_binding"] = asdict(ModelBinding(f.binding.endpoint, f.binding.credential_ref, f.profile))
            value["estimate_policy"]["profile_sha256"] = sha256(canonical_bytes(f.profile)).hexdigest()
            f.profiled = FrozenRunProfile(canonical_bytes(value))
            f.creation = {"contract_version": "logical-run.v1", "text": "Choose the target to explain",
                "execution_mode": "controlled_local",
                "model": {name: f.profile[name] for name in ("provider_id", "model_id", "api_profile")}
                    | {"configuration_ref": f.binding.config_id},
                "execution_limits": {"mode": "loop_only.v1", "max_loops": 1}}
            return f.runs.create_profiled(session or f.session, f.creation, idempotency_key=key,
                profiles=TrustedRunProfiles((f.profiled,)))

        f.create_run = create_run
        await f.asyncSetUp()

    async def until(self, driver, predicate):
        async with asyncio.timeout(180):
            while not predicate():
                if driver._task.done():
                    self.fail(f"Original driver ended before expected boundary: {driver._task.result()}")
                await asyncio.sleep(0.01)

    async def checkpoints(self):
        return tuple([await self.f.saver.conn.execute_fetchall(
            "SELECT * FROM " + table + " ORDER BY rowid") for table in ("checkpoints", "writes")])

    def run_row(self):
        with self.f.db.snapshot() as reader:
            return dict(reader.execute("SELECT * FROM runs WHERE id=?", (self.f.run["id"],)).fetchone())

    def model_facts(self):
        with self.f.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT id FROM runs").fetchall()[0][0], self.f.run["id"])
            self.assertEqual(reader.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
            return tuple([dict(row) for row in reader.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("model_steps", "model_attempts", "model_retirements", "model_usage_evidence", "role_candidates"))

    async def test_real_created_question_resumes_original_owner_then_reaches_limit(self):
        f = self.f
        before = f.durable()
        self.assertEqual(f.runs.create_profiled(f.session, f.creation, idempotency_key="queued",
            profiles=TrustedRunProfiles((f.profiled,))), f.run)
        self.assertEqual(f.durable(), before)
        self.assertEqual(f.runs.runtime_profile(f.run["id"]).document(), f.profiled.document())
        with f.db.snapshot() as reader:
            configuration = reader.execute("SELECT * FROM run_configurations WHERE run_id=?", (f.run["id"],)).fetchone()
            self.assertIsNone(configuration["budget_limits"])
            self.assertIsNone(configuration["deadline_at"])
        owner = f.build()
        f.assert_unstarted()
        f.release_request.set()
        with patch.object(owner.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop gate")), \
                patch.object(owner.runtime, "question_comparison_digest", side_effect=AssertionError("Legacy question cap")):
            driver = owner.start(f.run["id"])
            loop, watcher = driver._task, driver.supervisor._task
            self.assertEqual((driver.identity.graph_version, driver.identity.state_schema_version),
                (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION))
            await self.until(driver, lambda: driver.phase == "human_wait")
            self.assertIs(owner.get(f.run["id"]), driver)
            self.assertIs(owner.models._checkpoint.__self__, owner.coordinator)
            self.assertIs(owner.runtime.inputs, owner.inputs)
            self.assertIs(owner.coordinator._inputs, owner.inputs)
            self.assertEqual(len(f.rows("agent_role_configurations")), 4)
            self.assertEqual(f.rows("agent_loop_states"), [])
            self.assertEqual(self.run_row()["status"], "waiting_input")
            position = driver.position
            target, = position.waits
            binding = target.binding
            self.assertTrue(target.checkpoint_namespace)
            self.assertEqual(binding.kind, "question")
            original_model = self.model_facts()
            attempt, = f.rows("model_attempts")
            request, result = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(result, request=request)
            self.assertEqual(result["status"], "completed")
            self.assertTrue(result["response_complete"] and attempt["local_retirement_ref"])
            self.assertEqual([row["kind"] for row in f.rows("role_candidates")], ["ask_question"])
            body = loads(f.http_requests[0].content)
            self.assertEqual(body["model"], f.profile["model_id"])
            self.assertIs(body["stream"], self.streaming)
            self.assertFalse(body.get("tools"))
            self.assertEqual(f.http_requests[0].url.path,
                "/v1/responses" if self.provider_id == "openai" else "/v1/chat/completions")

            f.scheduler.set_pause(PauseCommand(f.run["id"], 0, "owner_question_pause", "pause"))
            driver.notify()
            await self.until(driver, lambda: self.run_row()["pause_status"] == "paused")
            question = owner.human.get(driver.identity, binding)
            answer_request = {"question_revision": binding.revision,
                "expected_question_version": question["version"], "disposition": "submitted",
                "values": {"target": "Original logical target"}}
            answer = owner.human.answer(driver.identity, binding, answer_request, idempotency_key="owner_answer")
            intent = owner.human.pending_intent(driver.identity, binding)
            self.assertEqual(intent.target, target)
            self.assertEqual(answer["input"]["status"], "received")
            parked = await self.checkpoints()
            facts = f.durable()
            observed = asyncio.Event()
            state = driver._state

            def polled():
                value = state()
                observed.set()
                return value

            with patch.object(driver, "_state", side_effect=polled):
                driver.notify()
                await asyncio.wait_for(observed.wait(), 10)
            self.assertEqual(driver.position, position)
            self.assertEqual(await self.checkpoints(), parked)
            self.assertEqual(owner.human.answer(driver.identity, binding, answer_request,
                idempotency_key="owner_answer"), answer)
            self.assertEqual(f.durable(), facts)
            self.assertEqual(f.rows("input_applications"), [])
            self.assertEqual(self.model_facts(), original_model)

            with patch.object(owner.runtime, "_build", side_effect=AssertionError("No context beyond final loop")), \
                    patch.object(owner.models, "request_once", side_effect=AssertionError("No request beyond final loop")):
                f.scheduler.set_pause(PauseCommand(f.run["id"], 1, "owner_question_continue", "continue"))
                driver.notify()
                outcome = await asyncio.wait_for(driver.wait(), 180)

        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertIs(driver._task, loop)
        self.assertIs(driver.supervisor._task, watcher)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual(self.model_facts(), original_model)
        self.assertEqual([role for role, _ in f.requests], ["planner"])
        self.assertEqual((len(f.http_requests), len(f.credential_reads), len(f.transports)), (1, 1, 1))
        self.assertEqual(f.transports[0].close_count, 1)
        resume, = [row for row in f.rows("graph_segments") if row["operation"] == "resume"]
        resumed = loads(resume["request"])
        self.assertEqual(decode_graph_document(canonical_bytes(resumed["expected"]), expected_type=GraphPosition), position)
        self.assertEqual(decode_graph_document(canonical_bytes(resumed["intent"]), expected_type=ResumeIntent), intent)
        with f.db.snapshot() as reader:
            intent_row = reader.execute("SELECT * FROM question_resume_intents WHERE id=?", (intent.intent_id,)).fetchone()
        self.assertEqual((intent_row["id"], intent_row["status"], intent_row["dispatch_segment_id"]),
            (intent.intent_id, "settled", resume["id"]))
        application, = f.rows("input_applications")
        self.assertEqual(application["status"], "confirmed")
        evidence = decode_graph_document(application["evidence"].encode(), expected_type=AppliedInputs,
            expected_identity=driver.identity)
        self.assertEqual(evidence.batch.input_ids, (answer["input"]["id"],))
        segment, = [row for row in f.rows("graph_segments") if row["operation"] == "apply_inputs"]
        self.assertEqual(segment["id"], application["dispatch_segment_id"])
        applied = loads(segment["request"])
        self.assertEqual(applied["batch"], loads(application["batch"]))
        self.assertEqual(applied["expected"], loads(application["origin"]))
        self.assertEqual(decode_graph_document(segment["position"].encode(), expected_type=GraphPosition), evidence.position)
        self.assertTrue(all(row["status"] == "settled" for row in f.rows("graph_segments")))
        account = f.accounting()
        self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"],
            account["consumed"]["tokens"]), (1, 1, 20))
        self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0})
        self.assertEqual(f.rows("tool_calls"), [])
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertEqual((self.run_row()["received_input_seq"], self.run_row()["applied_input_seq"],
            self.run_row()["context_revision"]), (1, 1, 1))
        self.assertIsNone(self.run_row()["blocking_question_id"])
        final = f.runs.get(f.run["id"])
        self.assertEqual((final["status"], final["validation_status"]), ("failed", "not_run"))
        message, = [row for row in f.rows("messages") if row["usage_class"] == "run_result"]
        self.assertEqual(message["id"], final["result_message_id"])
        event, = [loads(row["payload"]) for row in f.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual((event["status"], event["validation_status"]), ("failed", "not_run"))
        facts, checkpoints = f.durable(), await self.checkpoints()
        self.assertEqual(await driver.wait(), outcome)
        self.assertIs(owner.start(f.run["id"]), driver)
        self.assertEqual(owner.human.answer(driver.identity, binding, answer_request, idempotency_key="owner_answer"), answer)
        self.assertEqual(f.durable(), facts)
        self.assertEqual(await self.checkpoints(), checkpoints)
        self.assertTrue(await owner.release_terminal(f.run["id"], timeout=30))


@unittest.skipUnless(os.name == "nt", "Original Windows BackendOwner and workspace")
class OpenAILogicalOwnerQuestionTests(LogicalOwnerQuestionContract, unittest.IsolatedAsyncioTestCase):
    provider_id, streaming = "openai", False


@unittest.skipUnless(os.name == "nt", "Original Windows BackendOwner and workspace")
class DeepSeekLogicalOwnerQuestionTests(LogicalOwnerQuestionContract, unittest.IsolatedAsyncioTestCase):
    provider_id, streaming = "deepseek", True


if __name__ == "__main__":
    unittest.main()
