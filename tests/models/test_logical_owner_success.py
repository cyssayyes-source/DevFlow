"""A real logical Run reaches its formal result through offline ChatDeepSeek.

Internal Owner start is a trusted fixture capability, not public generation.
The OpenAI counterpart already lives in test_logical_execution_owner.
"""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import os
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.models.attempt_documents import validate_attempt_output
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION, AttemptLangChainTransport
from devflow.runtime import model_dispatch
from devflow.runtime.models import ModelProtocol
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.credentials import ProviderBinding
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.models.ports import ModelBinding
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.tools.validation import canonical_bytes
from tests.integration import test_logical_execution_owner as support
from tests.runtime import test_attempt_dispatch as dispatch_support


setUpModule = dispatch_support.setUpModule


@unittest.skipUnless(os.name == "nt", "Original Windows BackendOwner and workspace")
class DeepSeekLogicalOwnerSuccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = support.LogicalExecutionOwnerTests()
        f = self.f
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.provider_id, f.streaming, f.question_before_plan = "deepseek", True, False

        def create_run(profile, key, session=None):
            f.legacy_profile = profile
            value = profile.document()
            f.binding = ProviderBinding("success_deepseek", 1, "deepseek",
                "deepseek.chat-completions.v1", "https://example.invalid/v1", "secret")
            SqliteProviderConfigurations(f.db).register(f.binding, expected_version=None)
            f.profile = {**value["model_binding"]["profile"], "provider_id": "deepseek",
                "api_profile": f.binding.api_profile, "adapter_version": ADAPTER_VERSION}
            value.pop("loop_policy")
            value.update(version=2, graph_version=LOGICAL_RUN_GRAPH_VERSION,
                state_schema_version=LOGICAL_RUN_STATE_VERSION, actor_tools=[],
                streaming=True, provider_binding=asdict(f.binding))
            value["model_binding"] = asdict(ModelBinding(f.binding.endpoint, f.binding.credential_ref, f.profile))
            value["estimate_policy"]["profile_sha256"] = sha256(canonical_bytes(f.profile)).hexdigest()
            f.profiled = FrozenRunProfile(canonical_bytes(value))
            f.creation = {"contract_version": "logical-run.v1", "text": "Explain the original requirement",
                "execution_mode": "controlled_local",
                "model": {name: f.profile[name] for name in ("provider_id", "model_id", "api_profile")}
                    | {"configuration_ref": f.binding.config_id},
                "execution_limits": {"mode": "loop_only.v1", "max_loops": 4}}
            return f.runs.create_profiled(session or f.session, f.creation, idempotency_key=key,
                profiles=TrustedRunProfiles((f.profiled,)))

        f.create_run = create_run
        await f.asyncSetUp()
        self.measurements, self.sent, self.wires = [], [], []
        measure = model_dispatch.measure_dispatch
        response, wire_response = f.response, f.wire_response

        def measured(spec, bundle, material, **kwargs):
            value = measure(spec, bundle, material, **kwargs)
            provider = kwargs.get("provider")
            if provider is not None:
                self.measurements.append((provider, value))
            return value

        def respond(spec, request):
            provider, measurement = self.measurements[-1]
            self.assertIs(type(provider._transport), AttemptLangChainTransport)
            self.assertIs(provider._transport.supplied_http_transport.inner, f.transports[-1])
            self.assertEqual(measurement.request_bytes, len(request.content))
            self.assertEqual(measurement.profile_sha256, sha256(canonical_bytes(f.profile)).hexdigest())
            self.assertEqual(spec.document()["model_binding"]["profile"], f.profile)
            self.assertIs(spec.document()["streaming"], True)
            self.sent.append((provider, measurement))
            return response(spec, request)

        def streamed(payload):
            reply = wire_response(payload)
            self.wires.append(reply.stream)
            return reply

        f.response, f.wire_response = respond, streamed
        self.enterContext(patch.object(model_dispatch, "measure_dispatch", side_effect=measured))

    async def checkpoints(self):
        return tuple([await self.f.saver.conn.execute_fetchall(
            "SELECT * FROM " + table + " ORDER BY rowid") for table in ("checkpoints", "writes")])

    async def test_last_logical_report_preserves_stream_originals_and_unique_terminal_result(self):
        f = self.f
        before = f.durable()
        self.assertEqual(f.runs.create_profiled(f.session, f.creation, idempotency_key="queued",
            profiles=TrustedRunProfiles((f.profiled,))), f.run)
        self.assertEqual(f.durable(), before)
        self.assertEqual(f.runs.runtime_profile(f.run["id"]).document(), f.profiled.document())
        with f.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
            configuration = reader.execute("SELECT * FROM run_configurations WHERE run_id=?", (f.run["id"],)).fetchone()
            self.assertIsNone(configuration["budget_limits"])
            self.assertIsNone(configuration["deadline_at"])
        owner = f.build()
        f.assert_unstarted()
        self.assertIs(owner.models.protocol, ModelProtocol.ATTEMPT_V1)
        f.release_request.set()
        with patch.object(owner.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop gate")), \
                patch.object(owner.runtime, "persist_loop_update", side_effect=AssertionError("Legacy counters")):
            driver = owner.start(f.run["id"])
            loop, watcher = driver._task, driver.supervisor._task
            outcome = await asyncio.wait_for(driver.wait(), 360)
        self.assertEqual(outcome.status, "succeeded")
        self.assertEqual((driver.identity.graph_version, driver.identity.state_schema_version),
            (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION))
        self.assertIs(driver._task, loop)
        self.assertIs(driver.supervisor._task, watcher)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual([role for role, _ in f.requests], ["planner", "actor", "evaluator", "reporter"])
        self.assertEqual((len(f.http_requests), len(f.credential_reads), len(f.transports)), (4, 4, 4))
        self.assertEqual((len(self.sent), len(self.wires)), (4, 4))
        self.assertEqual(len({id(provider) for provider, _ in self.sent}), 4)
        for provider, measurement in self.sent:
            measured = [value for actual, value in self.measurements if actual is provider]
            self.assertGreaterEqual(len(measured), 2)
            self.assertTrue(all(value == measurement for value in measured))
        for request in f.http_requests:
            body = loads(request.content)
            self.assertEqual(request.url.path, "/v1/chat/completions")
            self.assertEqual(body["model"], f.profile["model_id"])
            self.assertIs(body["stream"], True)
            self.assertFalse(body.get("tools"))

        steps, attempts = f.rows("model_steps"), f.rows("model_attempts")
        self.assertEqual((len(steps), len(attempts)), (4, 4))
        self.assertEqual({row["accepted_attempt_id"] for row in steps}, {row["id"] for row in attempts})
        for attempt, wire in zip(attempts, self.wires, strict=True):
            request, result = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(result, request=request)
            self.assertEqual((attempt["status"], attempt["attempt_no"]), ("completed", 1))
            self.assertTrue(attempt["local_retirement_ref"])
            self.assertEqual(request["step"]["model_profile"], f.profile)
            self.assertTrue(result["response_complete"])
            self.assertEqual(result["usage"]["measurement_quality"], "measured")
            output = loads(f.store.read_internal(ArtifactRef(**result["response_ref"]), run_id=f.run["id"]))
            validate_attempt_output(output, request=request)
            self.assertEqual(output["message"]["continuation_ref"], result["continuation_ref"])
            continuation = loads(f.store.read_internal(
                ArtifactRef(**result["continuation_ref"]["artifact"]), run_id=f.run["id"]))
            evidence = continuation["transport"]
            self.assertTrue(evidence["terminal_seen"] and evidence["done_seen"])
            self.assertFalse(evidence["truncated"])
            self.assertIsNone(evidence["error_code"])
            self.assertEqual(f.store.read_internal(ArtifactRef(**evidence["raw_ref"]), run_id=f.run["id"]),
                b"".join(wire.frames))
            self.assertEqual(continuation["response"]["choices"][0]["message"]["reasoning_content"],
                "offline fixture reasoning")
            self.assertTrue(wire.closed)
        accounting = f.accounting()
        self.assertEqual((accounting["consumed"]["logical_steps"], accounting["consumed"]["model_attempts"],
            accounting["consumed"]["tokens"]), (4, 4, 80))
        self.assertEqual(accounting["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(f.rows("agent_loop_states"), [])
        self.assertEqual(f.rows("tool_calls"), [])
        self.assertTrue(all(row["status"] == "settled" for row in f.rows("graph_segments")))
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertEqual(len(f.rows("agent_completion_candidates")), 1)
        with f.db.snapshot() as reader:
            self.assertIsNone(reader.execute("SELECT 1 FROM command_receipts WHERE scope=?",
                ("failure:" + f.run["id"],)).fetchone())
        final = f.runs.get(f.run["id"])
        self.assertEqual((final["status"], final["validation_status"]), ("succeeded", "not_run"))
        message, = [row for row in f.rows("messages") if row["usage_class"] == "run_result"]
        self.assertEqual(message["id"], final["result_message_id"])
        content = f.store.read_projection(message["content_ref"], run_id=f.run["id"])
        self.assertEqual(content, b"Requirement explained.")
        self.assertEqual(message["content_hash"], sha256(content).hexdigest())
        event, = [loads(row["payload"]) for row in f.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual((event["status"], event["validation_status"]), ("succeeded", "not_run"))
        self.assertTrue(all(transport.close_count == 1 for transport in f.transports))
        facts, checkpoints = f.durable(), await self.checkpoints()
        self.assertEqual(await driver.wait(), outcome)
        self.assertIs(owner.start(f.run["id"]), driver)
        self.assertEqual(f.runs.get(f.run["id"]), final)
        self.assertEqual(f.durable(), facts)
        self.assertEqual(await self.checkpoints(), checkpoints)
        self.assertEqual((len(f.http_requests), len(f.credential_reads)), (4, 4))
        self.assertTrue(await owner.release_terminal(f.run["id"], timeout=30))
        self.assertEqual(f.durable(), facts)


if __name__ == "__main__":
    unittest.main()
