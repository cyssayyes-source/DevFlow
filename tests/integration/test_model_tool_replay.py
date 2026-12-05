"""Two offline SDK requests joined by actual tool/result and replay source ledgers.

Each model segment uses an actual durable graph preparation checkpoint. The
segment composition and trusted role context are fixtures, not production
AgentRuntime scheduling, epoch takeover or terminal task acceptance.
"""

from copy import deepcopy
from dataclasses import asdict
import os
import unittest

import httpx

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.agent.role_output import role_output_schema
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.models.generic_providers import GenericDeepSeekProvider, GenericOpenAIProvider
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.sources import EMPTY_EVIDENCE_DIGEST
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.tools.validation import canonical_bytes
from tests.runtime.test_replay_sources import ReplayChecks


class ContinuationChecks:
    def setUp(self):
        ReplayChecks.setUp(self)

    async def asyncSetUp(self):
        await ReplayChecks.asyncSetUp(self)

    completed = ReplayChecks.completed

    async def continued(self, streaming):
        f = self.f
        f.streaming = streaming
        await self.completed()
        original_step = f.prepared_step
        replay = f.sources.replay.acquire(f.identity, original_step.model_step_id, server_now=f.now)
        replay_material = f.sources.replay.material(f.run["id"], (replay.response_ref,), server_now=f.now)
        self.assertEqual(len(replay_material.artifacts), 2 if streaming else 1)
        publication = f.sources.prepare_exposure(f.run["id"], model_profile=f.profile, role="actor", tools=())
        with f.db.transaction() as tx:
            exposure = f.sources.register_exposure(tx, f.identity, publication, server_now=f.now)
            trigger_id = tx.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (f.run["id"],)).fetchone()[0]
            tx.commit()
        material = {**f.sources.load_tool_material(f.run["id"], exposure.reference), **replay_material.tool_artifacts}
        implementation = GenericOpenAIProvider if self.provider_id == "openai" else GenericDeepSeekProvider
        provider = implementation(f.model, artifacts=f.artifacts, credentials=f.credentials, tool_artifacts=material,
            transport=OpenAISDKTransport(http_transport=httpx.MockTransport(f.http_handler), streaming=streaming))
        self.addAsyncCleanup(provider.aclose)
        trigger = f.sources.acquire(f.run["id"], trigger_id, kind="trigger", server_now=f.now)
        unit = f.sources.prepare_unit(trigger, unit_id="trigger", ordinal=0, mandatory=True, server_now=f.now)
        meter = GenericRequestMeter(provider, model_profile=f.profile, role="actor", tool_catalog=f.catalog,
            tool_exposure_ref=asdict(exposure.reference), tool_exposure_digest=exposure.snapshot.sha256,
            max_output_tokens=100, thinking=f.model.thinking, streaming=streaming, artifacts=replay_material.artifacts,
            policy=f.estimate_policy)
        prepared = GenericContextBuilder(meter, tool_exposure_ref=asdict(exposure.reference)).build(
            assembly_id="replay-next", context=f.context, model_profile=f.profile, role="actor",
            units=(unit, replay.unit(unit_id="complete-read-group", ordinal=1, mandatory=True)),
            sources=(trigger.source, *replay.sources), exposure=exposure.snapshot, capacity=f.capacity, server_now=f.now)
        f.spec = f.dispatch_spec(exposure)
        publication = f.sources.prepare_context(f.run["id"], prepared, dispatch=f.spec)
        with f.db.transaction() as tx:
            registered = f.sources.register_context(tx, f.identity, publication, server_now=f.now)
            tx.commit()
        f.basis = DecisionBasis(f.run["id"], f.identity.execution_epoch, 0, 0, prepared.source_guard, EMPTY_EVIDENCE_DIGEST)
        bundle = loads(prepared.input_bytes)
        step = {key: deepcopy(bundle[key]) for key in ("contract_version", "context", "model_profile", "role",
            "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")}
        step.update(model_step_id="replay-step", expected_step_version=1, input_ref=asdict(registered.input_ref),
            input_hash=registered.input_ref.sha256, max_output_tokens=100, timeout_seconds=10)
        f.prepared_context, f.step_request = prepared, step
        f.gateway = f.make_gateway()
        f.prepared_step = f.gateway.register_step(f.identity, "replay-request", step, role="actor",
            expected_output_schema=role_output_schema("actor"), basis=f.basis,
            input_token_bound=prepared.measurement.input_tokens, counter_version=prepared.measurement.counter_version)
        f.saver = await self.enterAsyncContext(open_checkpoint_store(f.root / "replay_checkpoint.sqlite3"))
        f.driver = f.make_driver()
        position = await f.driver.start({"identity": asdict(f.identity), "input_cursor": {
            "applied_input_seq": 0, "context_revision": 0}, "model_request": asdict(ModelRoleRequest(
                f.prepared_step.request_id, "actor", "replay-source-test"))})
        position = await f.driver.advance(position)
        await f.driver.stop_and_drain(timeout=5)
        f.sources = GenericContextSourceService(f.db, f.store, f.store, catalog=f.native.metadata)
        f.gateway = f.make_gateway()
        f.driver = f.make_driver()
        self.assertEqual(await f.driver.inspect(), position)
        # The second response is textual so the now-empty exposure cannot be
        # mistaken for permission to issue a new native call.
        first_handler = f.http_handler
        async def final_response(request):
            response = await first_handler(request)
            if not streaming:
                if self.provider_id == "openai":
                    return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
                        "role": "assistant", "content": [{"type": "output_text", "text": "Observed the two lines"}]}],
                        "usage": {"input_tokens": 21, "output_tokens": 7}})
                return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": "Observed the two lines", "reasoning_content": "original continuation understood"}}],
                    "usage": {"prompt_tokens": 21, "completion_tokens": 7}})
            # Reuse the tested stream framing, replacing only the fixture body.
            from tests.models.streaming_fixtures import WireStream, event
            if self.provider_id == "openai":
                identity = {"id": "response_replay_next", "model": "offline"}
                final = {**identity, "status": "completed", "output": [{"type": "message", "role": "assistant",
                    "content": [{"type": "output_text", "text": "Observed the two lines"}]}],
                    "usage": {"input_tokens": 21, "output_tokens": 7}}
                frames = [event({"type": "response.created", "sequence_number": 0,
                    "response": {**identity, "status": "in_progress", "output": []}}, "response.created"),
                    event({"type": "response.completed", "sequence_number": 1, "response": final}, "response.completed")]
            else:
                base = {"id": "response_replay_next", "model": "offline", "object": "chat.completion.chunk"}
                frames = [event({**base, "choices": [{"index": 0, "delta": {"role": "assistant",
                    "content": "Observed the two lines", "reasoning_content": "original continuation understood"}, "finish_reason": None}]}),
                    event({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}),
                    event({**base, "choices": [], "usage": {"prompt_tokens": 21, "completion_tokens": 7}}), event("[DONE]")]
            await response.aclose()
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(frames))
        f.http_handler = final_response
        await f.driver.advance(position)
        result = await f.gateway.request_once(f.identity, f.prepared_step)
        self.assertEqual(result.kind, "accepted", result.error_code)
        self.assertEqual(len(f.http_calls), 2)
        self.assertEqual(len(f.http_calls[1].content), prepared.measurement.request_bytes)
        body = loads(f.http_calls[1].content)
        text = canonical_bytes(body).decode()
        self.assertIn(f.provider_call_id, text)
        self.assertIn("needle second", text)
        self.assertFalse(body.get("tools"))
        if self.provider_id == "deepseek":
            self.assertIn("private fixture reasoning", text)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM model_replay_sources").fetchone()[0], 1)
        await f.driver.stop_and_drain(timeout=5)
        # An ordinary text response also has its own original continuation.
        text_replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        self.assertEqual(len(text_replay.sources), 1)
        self.assertEqual(len(text_replay.unit(unit_id="text", ordinal=2).messages), 1)

    async def test_actual_nonstreaming_request_after_tool_and_restart(self):
        await self.continued(False)

    async def test_actual_streaming_request_with_original_raw_after_tool_and_restart(self):
        await self.continued(True)


@unittest.skipUnless(os.name == "nt", "Actual Windows read required")
class OpenAIContinuationTests(ContinuationChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


@unittest.skipUnless(os.name == "nt", "Actual Windows read required")
class DeepSeekContinuationTests(ContinuationChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
