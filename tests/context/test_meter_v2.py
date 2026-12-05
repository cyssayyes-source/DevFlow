"""Model-v2 capacity parity uses synthetic artifacts and the actual pinned SDK."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import unittest
from unittest.mock import AsyncMock, Mock

import httpx

from contracts.validation import ContractError, loads
from devflow.context.builder import ContextError, canonical_bytes
from devflow.context.meter import ByteEstimatePolicy, FrozenV2RequestMeter
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.ports.context import ToolExposureSnapshot
from devflow.runtime.ports.model import ModelBinding
from tests.models.generic_fixtures import continue_generic, make_generic_provider, tool_response
from tests.models.provider_fixtures import FixtureTransport, PROVIDERS, profile
from tests.models.streaming_fixtures import WireStream, event


def exposure(request, fixture):
    step = request["step"]
    return ToolExposureSnapshot(fixture.artifacts.objects[step["tool_exposure_ref"]["artifact_id"]],
                                step["tool_exposure_digest"])


def policy(model_profile, **overrides):
    values = {"profile_sha256": sha256(canonical_bytes(model_profile)).hexdigest(),
              "version": "test-estimate.v1", "tokens_per_byte": 1,
              "request_overhead_tokens": 1024, "message_overhead_tokens": 32,
              "tool_overhead_tokens": 64}
    values.update(overrides)
    return ByteEstimatePolicy(**values)


def meter(adapter, request, storage, **overrides):
    step = request["step"]
    values = {"model_profile": step["model_profile"], "role": step["role"],
              "tool_catalog": step["tool_catalog"], "tool_exposure_ref": step["tool_exposure_ref"],
              "tool_exposure_digest": step["tool_exposure_digest"],
              "max_output_tokens": step["max_output_tokens"], "streaming": False,
              "thinking": step["model_profile"]["provider_id"] == "deepseek",
              "artifacts": storage.contents, "policy": policy(step["model_profile"])}
    values.update(overrides)
    return GenericRequestMeter(adapter, **values)


def frames(provider):
    response = tool_response(provider)
    if provider == "openai":
        response.update(id="response_fixture", model="configured-model")
        response["output"].insert(0, {"id": "reasoning_fixture", "type": "reasoning",
                                      "summary": [], "encrypted_content": "opaque-fixture"})
        initial = {"status": "in_progress", "output": [], "id": "response_fixture", "model": "configured-model"}
        return [event({"type": "response.created", "sequence_number": 0, "response": initial}, "response.created"),
                event({"type": "response.completed", "sequence_number": 1, "response": response}, "response.completed")]
    message = response["choices"][0]["message"]
    call = {"index": 0, **message["tool_calls"][0]}
    delta = {"role": "assistant", "content": None, "reasoning_content": message["reasoning_content"],
             "tool_calls": [call]}

    def chunk(data, finish=None):
        return {"id": "response_fixture", "model": "configured-model", "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": data, "finish_reason": finish}]}

    usage = {"id": "response_fixture", "model": "configured-model", "object": "chat.completion.chunk",
             "choices": [], "usage": response["usage"]}
    return [event(chunk(delta)), event(chunk({}, "tool_calls")), event(usage), event("[DONE]")]


class GenericRequestMeterTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_sdk_request_bytes_for_both_profiles_and_transport_modes(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    adapter, request, artifacts, credentials, _, fixture = await make_generic_provider(provider)
                    bundle = loads(await artifacts.read(request["step"]["input_ref"]))
                    bundle["messages"][0]["message"]["content"] = "Quoted \\\"path\\\" and \u4e2d\u6587 \U0001f680"
                    reference = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
                    request["step"].update(input_ref=reference, input_hash=reference["sha256"])
                    measured = meter(adapter, request, artifacts, streaming=streaming).measure(bundle, exposure(request, fixture))
                    self.assertEqual(credentials.bindings, [])
                    seen = []

                    async def handler(http_request):
                        seen.append(http_request)
                        if streaming:
                            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(frames(provider)))
                        return httpx.Response(200, json=tool_response(provider))

                    adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler), streaming=streaming)
                    result = await adapter.request(request)
                    self.assertEqual(result["status"], "completed", result.get("error"))
                    self.assertEqual(len(seen), 1)
                    self.assertEqual(measured.request_bytes, len(seen[0].content))
                    self.assertEqual(measured.quality, "estimated")
                    self.assertEqual(measured.input_tokens, measured.request_bytes + 1024 + 32 + 64)
                    body = loads(seen[0].content)
                    projection = loads(fixture.artifacts.objects[loads(exposure(request, fixture).document_bytes)["entries"][0]["provider_schema_ref"]["artifact_id"]])
                    self.assertEqual(body["tools"], [projection])
                    await adapter.aclose()

    async def test_history_replay_matches_sdk_without_external_reads(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    adapter, request, artifacts, credentials, _, fixture = await make_generic_provider(provider)
                    initial = []

                    async def handler(http_request):
                        initial.append(http_request)
                        if streaming:
                            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(frames(provider)))
                        return httpx.Response(200, json=tool_response(provider))

                    adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler), streaming=streaming)
                    result = await adapter.request(request)
                    self.assertEqual(result["status"], "completed", result.get("error"))
                    continued = await continue_generic(request, result, artifacts)
                    bundle = loads(await artifacts.read(continued["step"]["input_ref"]))
                    request_meter = meter(adapter, continued, artifacts, streaming=streaming)
                    read, resolve, tool_read = artifacts.read, credentials.resolve, fixture.artifacts.read
                    artifacts.read = AsyncMock(side_effect=AssertionError("Unexpected artifact read"))
                    credentials.resolve = AsyncMock(side_effect=AssertionError("Unexpected credential read"))
                    fixture.artifacts.read = Mock(side_effect=AssertionError("Unexpected external tool material read"))
                    measured = request_meter.measure(bundle, exposure(continued, fixture))
                    artifacts.read.assert_not_called()
                    credentials.resolve.assert_not_called()
                    fixture.artifacts.read.assert_not_called()
                    artifacts.read, credentials.resolve, fixture.artifacts.read = read, resolve, tool_read
                    next_result = await adapter.request(continued)
                    self.assertEqual(next_result["status"], "completed", next_result.get("error"))
                    self.assertEqual(measured.request_bytes, len(initial[-1].content))
                    self.assertGreater(measured.request_bytes, len(initial[0].content))
                    if streaming and provider == "openai":
                        self.assertIn("encrypted_content", initial[-1].content.decode())
                    if provider == "deepseek":
                        self.assertIn("reasoning_content", initial[-1].content.decode())
                    await adapter.aclose()

    async def test_current_scope_and_canonical_exposure_are_immutable(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        request_meter = meter(adapter, request, artifacts)
        snapshot = exposure(request, fixture)
        mutations = (
            lambda value: value.update(role="reporter"),
            lambda value: value["tool_catalog"].update(version=2),
            lambda value: value["tool_exposure_ref"].update(artifact_id="other_artifact"),
            lambda value: value["model_profile"].update(config_version=2),
        )
        for mutate in mutations:
            changed = deepcopy(bundle)
            mutate(changed)
            with self.assertRaises(ContextError):
                request_meter.measure(changed, snapshot)
        for changed in (replace(snapshot, sha256="0" * 64),
                        ToolExposureSnapshot(snapshot.document_bytes + b" ", snapshot.sha256)):
            with self.assertRaises(ContextError):
                request_meter.measure(bundle, changed)
        noncanonical = json.dumps(loads(snapshot.document_bytes), indent=2).encode()
        changed = deepcopy(request)
        ref = changed["step"]["tool_exposure_ref"]
        ref.update(sha256=sha256(noncanonical).hexdigest(), size_bytes=len(noncanonical))
        changed["step"]["tool_exposure_digest"] = ref["sha256"]
        changed_bundle = {**bundle, "tool_exposure_ref": ref, "tool_exposure_digest": ref["sha256"]}
        with self.assertRaises(ContextError):
            meter(adapter, changed, artifacts).measure(changed_bundle, ToolExposureSnapshot(noncanonical, ref["sha256"]))
        await adapter.aclose()

    async def test_missing_or_corrupt_continuation_rejects_before_measurement(self):
        for provider in PROVIDERS:
            adapter, request, artifacts, _, _, fixture = await make_generic_provider(provider)
            result = await adapter.request(request)
            continued = await continue_generic(request, result, artifacts)
            bundle = loads(await artifacts.read(continued["step"]["input_ref"]))
            identifier = result["continuation_ref"]["artifact"]["artifact_id"]
            original = artifacts.contents[identifier]
            for content in (None, original + b" "):
                changed = dict(artifacts.contents)
                if content is None:
                    changed.pop(identifier)
                else:
                    changed[identifier] = content
                with self.subTest(provider=provider, missing=content is None), self.assertRaises(ContractError):
                    meter(adapter, continued, artifacts, artifacts=changed).measure(bundle, exposure(continued, fixture))
            await adapter.aclose()

    async def test_old_exposure_is_required_even_when_current_role_has_no_tools(self):
        for provider in PROVIDERS:
            actor, request, artifacts, credentials, _, fixture = await make_generic_provider(provider)
            result = await actor.request(request)
            continued = await continue_generic(request, result, artifacts)
            history = loads(await artifacts.read(continued["step"]["input_ref"]))["messages"]
            reporter, report_request, _, _, _, _ = await make_generic_provider(provider, role="reporter", fixture=fixture)
            current = deepcopy(continued)
            for key in ("role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest"):
                current["step"][key] = deepcopy(report_request["step"][key])
            bundle = loads(await artifacts.read(continued["step"]["input_ref"]))
            bundle.update({key: deepcopy(current["step"][key]) for key in ("role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")})
            bundle["messages"] = history
            measured = meter(reporter, current, artifacts).measure(bundle, exposure(current, fixture))
            self.assertGreater(measured.request_bytes, 0)
            original_id = request["step"]["tool_exposure_ref"]["artifact_id"]
            for corrupt in (False, True):
                material = dict(fixture.artifacts.objects)
                if corrupt:
                    material[original_id] += b" "
                else:
                    material.pop(original_id)
                binding = ModelBinding("https://provider.test/v1", "credential_fixture", profile(provider), thinking=provider == "deepseek")
                broken = type(reporter)(binding, artifacts=artifacts, credentials=credentials,
                                        tool_artifacts=material, transport=FixtureTransport(provider))
                with self.subTest(provider=provider, corrupt=corrupt), self.assertRaises(ContractError):
                    meter(broken, current, artifacts).measure(bundle, exposure(current, fixture))
                await broken.aclose()
            await actor.aclose()
            await reporter.aclose()

    async def test_counter_identity_pins_configuration_and_estimate_policy(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("deepseek")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        snapshot = exposure(request, fixture)
        original = meter(adapter, request, artifacts).measure(bundle, snapshot)
        for overrides in ({"streaming": True}, {"max_output_tokens": 4095},
                          {"policy": policy(bundle["model_profile"], tokens_per_byte=2)}):
            changed = meter(adapter, request, artifacts, **overrides).measure(bundle, snapshot)
            self.assertNotEqual(changed.counter_version, original.counter_version)
        with self.assertRaises(ContextError):
            meter(adapter, request, artifacts, thinking=False).measure(bundle, snapshot)
        binding = ModelBinding("https://provider.test/v1", "credential_fixture", profile("deepseek"), thinking=False)
        ordinary = type(adapter)(binding, artifacts=artifacts, credentials=adapter._credentials,
                                 tool_artifacts=fixture.artifacts.objects, transport=FixtureTransport("deepseek"))
        changed = meter(ordinary, request, artifacts, thinking=False).measure(bundle, snapshot)
        self.assertNotEqual(changed.counter_version, original.counter_version)
        await ordinary.aclose()
        await adapter.aclose()

    async def test_caller_mutation_does_not_replace_frozen_configuration(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("openai")
        result = await adapter.request(request)
        continued = await continue_generic(request, result, artifacts)
        bundle = loads(await artifacts.read(continued["step"]["input_ref"]))
        snapshot = exposure(continued, fixture)
        request_meter = meter(adapter, continued, artifacts)
        before = request_meter.measure(bundle, snapshot)
        continued["step"]["model_profile"]["config_version"] = 2
        continued["step"]["tool_catalog"]["version"] = 2
        continued["step"]["tool_exposure_ref"]["artifact_id"] = "changed"
        artifacts.contents.clear()
        fixture.artifacts.objects.clear()
        self.assertEqual(request_meter.measure(bundle, snapshot), before)
        await adapter.aclose()

    async def test_frozen_protocol_and_generic_protocol_do_not_mix(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        legacy = {key: bundle[key] for key in ("schema_version", "context", "model_profile", "messages")}
        with self.assertRaises(ContractError):
            meter(adapter, request, artifacts).measure(legacy, exposure(request, fixture))
        old_meter = FrozenV2RequestMeter(adapter, model_profile=bundle["model_profile"], tools=(),
                                       max_output_tokens=4096, streaming=False, artifacts=artifacts.contents,
                                       policy=policy(bundle["model_profile"]))
        with self.assertRaises(ContractError):
            old_meter.measure(bundle, exposure(request, fixture))
        await adapter.aclose()

    async def test_bounds_and_nonfinite_projection_fail_closed(self):
        adapter, request, artifacts, _, _, fixture = await make_generic_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        for options in ({"artifacts": {"bad": bytearray(b"mutable")}},
                        {"artifacts": {"large": b"x" * (8 * 1024 * 1024 + 1)}},
                        {"artifacts": {f"entry_{n}": b"" for n in range(513)}},
                        {"streaming": 1}, {"thinking": True}, {"max_output_tokens": True},
                        {"policy": policy(bundle["model_profile"], profile_sha256="0" * 64)}):
            with self.subTest(options=tuple(options)), self.assertRaises(ContextError):
                meter(adapter, request, artifacts, **options)

        class Projector:
            def __init__(self, content):
                self.content = content

            def project_request(self, bundle, *, artifacts, max_output_tokens):
                return {"model": "configured-model", "input": [{"role": "user", "content": self.content}]}

        for content in (float("nan"), "x" * (8 * 1024 * 1024 + 1)):
            with self.assertRaises(ContextError):
                meter(Projector(content), request, artifacts).measure(bundle, exposure(request, fixture))
        await adapter.aclose()


if __name__ == "__main__":
    unittest.main()
