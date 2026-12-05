"""Capacity parity uses the pinned SDK and local HTTP transport, never a model."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import unittest
from unittest.mock import AsyncMock

import httpx

from contracts.validation import ContractError, loads
from devflow.context.builder import ContextError, DeterministicContextBuilder, canonical_bytes, freeze_tool_exposure
from devflow.context.meter import ByteEstimatePolicy, FrozenV2RequestMeter
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.ports.context import CapacityPolicy, ContextUnit, SourceVersion, ToolExposureSnapshot
from tests.context.test_builder import catalog, entry
from tests.models.provider_fixtures import PROVIDERS, RESPONSES, continue_request, make_provider, wrapper
from tests.models.streaming_fixtures import WireStream, chunks


def profile_hash(profile):
    return sha256(canonical_bytes(profile)).hexdigest()


def exposure(profile, *, role="actor", entries=()):
    return freeze_tool_exposure(
        role=role, catalog=catalog(), profile_sha256=profile_hash(profile), entries=entries,
    )


def policy(profile, **overrides):
    values = dict(
        profile_sha256=profile_hash(profile), version="test-estimate.v1", tokens_per_byte=1,
        request_overhead_tokens=1024, message_overhead_tokens=32, tool_overhead_tokens=64,
    )
    values.update(overrides)
    return ByteEstimatePolicy(**values)


def meter(adapter, request, artifacts, *, streaming=False, tools=None, estimate_policy=None):
    profile = request["step"]["model_profile"]
    return FrozenV2RequestMeter(
        adapter, model_profile=profile,
        tools=tuple(request["step"]["tools"] if tools is None else tools),
        max_output_tokens=request["step"]["max_output_tokens"], streaming=streaming,
        artifacts=artifacts.contents, policy=estimate_policy or policy(profile),
    )


class RequestMeterTests(unittest.IsolatedAsyncioTestCase):
    async def test_projected_bytes_match_actual_sdk_body_for_both_profiles_and_modes(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    adapter, request, artifacts, credentials, _ = await make_provider(provider)
                    bundle = loads(await artifacts.read(request["step"]["input_ref"]))
                    bundle["messages"][0]["message"]["content"] = "Check \u4e2d\u6587 \U0001f680 and a quoted \\\"path\\\""
                    reference = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
                    request["step"].update(input_ref=reference, input_hash=reference["sha256"])
                    measured = meter(adapter, request, artifacts, streaming=streaming).measure(
                        bundle, exposure(bundle["model_profile"]),
                    )
                    self.assertFalse(credentials.bindings)
                    seen = []

                    async def handler(http_request):
                        seen.append(http_request)
                        if streaming:
                            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(chunks(provider)))
                        return httpx.Response(200, json=RESPONSES[provider])

                    adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler), streaming=streaming)
                    result = await adapter.request(request)
                    self.assertEqual(result["status"], "completed")
                    self.assertEqual(len(seen), 1)
                    self.assertEqual(measured.request_bytes, len(seen[0].content))
                    self.assertEqual(measured.quality, "estimated")
                    self.assertEqual(measured.profile_sha256, profile_hash(bundle["model_profile"]))
                    self.assertEqual(measured.input_tokens, measured.request_bytes + 1024 + 32 + 64)
                    await adapter.aclose()

    async def test_continuation_bytes_and_tools_match_sdk_without_reads_during_measurement(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    adapter, request, artifacts, credentials, _ = await make_provider(provider)
                    initial_wire = []

                    async def first_handler(http_request):
                        initial_wire.append(http_request)
                        if streaming:
                            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(chunks(provider)))
                        return httpx.Response(200, json=RESPONSES[provider])

                    adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(first_handler), streaming=streaming)
                    result = await adapter.request(request)
                    next_request = await continue_request(request, result, artifacts)
                    bundle = loads(await artifacts.read(next_request["step"]["input_ref"]))
                    request_meter = meter(adapter, next_request, artifacts, streaming=streaming)
                    original_read, original_resolve = artifacts.read, credentials.resolve
                    artifacts.read = AsyncMock(side_effect=AssertionError("Meter performed an artifact read"))
                    credentials.resolve = AsyncMock(side_effect=AssertionError("Meter resolved a credential"))
                    measured = request_meter.measure(bundle, exposure(bundle["model_profile"]))
                    artifacts.read.assert_not_called()
                    credentials.resolve.assert_not_called()
                    artifacts.read, credentials.resolve = original_read, original_resolve
                    seen = []

                    async def handler(http_request):
                        seen.append(http_request)
                        if streaming:
                            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(chunks(provider)))
                        return httpx.Response(200, json=RESPONSES[provider])

                    adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler), streaming=streaming)
                    next_result = await adapter.request(next_request)
                    self.assertEqual(next_result["status"], "completed")
                    self.assertEqual(measured.request_bytes, len(seen[0].content))
                    self.assertGreater(measured.request_bytes, len(initial_wire[0].content))
                    body = loads(seen[0].content)
                    if provider == "openai":
                        self.assertIn("encrypted_content", json.dumps(body["input"]))
                    else:
                        self.assertIn("reasoning_content", json.dumps(body["messages"]))
                    await adapter.aclose()

    async def test_missing_or_corrupt_continuation_is_rejected_before_capacity_admission(self):
        for provider in PROVIDERS:
            adapter, request, artifacts, _, _ = await make_provider(provider)
            result = await adapter.request(request)
            next_request = await continue_request(request, result, artifacts)
            bundle = loads(await artifacts.read(next_request["step"]["input_ref"]))
            original = artifacts.contents[result["continuation_ref"]["artifact"]["artifact_id"]]
            for changed in (None, original + b" "):
                with self.subTest(provider=provider, missing=changed is None):
                    identifier = result["continuation_ref"]["artifact"]["artifact_id"]
                    if changed is None:
                        artifacts.contents.pop(identifier)
                    else:
                        artifacts.contents[identifier] = changed
                    with self.assertRaises(ContractError):
                        meter(adapter, next_request, artifacts).measure(bundle, exposure(bundle["model_profile"]))
            await adapter.aclose()

    async def test_schema_payload_contributes_to_estimate_and_size(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, _ = await make_provider(provider)
                bundle = loads(await artifacts.read(request["step"]["input_ref"]))
                projected = exposure(bundle["model_profile"])
                with_tool = meter(adapter, request, artifacts).measure(bundle, projected)
                without_tool = meter(adapter, request, artifacts, tools=()).measure(bundle, projected)
                self.assertGreater(with_tool.request_bytes, without_tool.request_bytes)
                self.assertEqual(with_tool.input_tokens - without_tool.input_tokens, with_tool.request_bytes - without_tool.request_bytes + 64)
                self.assertNotEqual(with_tool.counter_version, without_tool.counter_version)
                await adapter.aclose()

    async def test_non_actor_rejects_frozen_tools_even_when_generic_exposure_is_empty(self):
        adapter, request, artifacts, _, _ = await make_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        for role in ("planner", "evaluator", "reporter", "compactor"):
            with self.subTest(role=role):
                projected = exposure(bundle["model_profile"], role=role)
                with self.assertRaises(ContextError) as raised:
                    meter(adapter, request, artifacts).measure(bundle, projected)
                self.assertEqual(raised.exception.code, "CONTEXT_EXPOSURE_INVALID")
                result = meter(adapter, request, artifacts, tools=()).measure(bundle, projected)
                self.assertEqual(result.quality, "estimated")
        await adapter.aclose()

    async def test_generic_exposure_is_not_inserted_into_frozen_v2_tools(self):
        adapter, request, artifacts, _, _ = await make_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        with self.assertRaises(ContextError) as raised:
            meter(adapter, request, artifacts).measure(bundle, exposure(bundle["model_profile"], entries=(entry(),)))
        self.assertEqual(raised.exception.code, "CONTEXT_CAPABILITY_UNAVAILABLE")
        await adapter.aclose()

    async def test_profile_policy_exposure_and_configuration_are_bound(self):
        adapter, request, artifacts, _, _ = await make_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        request_meter = meter(adapter, request, artifacts)
        for field, value in (("model_id", "changed-model"), ("config_version", 2), ("capability_version", "changed-capability")):
            changed = deepcopy(bundle)
            changed["model_profile"][field] = value
            with self.subTest(field=field), self.assertRaises(ContextError):
                request_meter.measure(changed, exposure(bundle["model_profile"]))
        wrong_policy = replace(policy(bundle["model_profile"]), profile_sha256="0" * 64)
        with self.assertRaises(ContextError):
            meter(adapter, request, artifacts, estimate_policy=wrong_policy)
        different_profile = {**bundle["model_profile"], "config_version": 2}
        with self.assertRaises(ContextError):
            request_meter.measure(bundle, exposure(different_profile))
        original = exposure(bundle["model_profile"])
        with self.assertRaises(ContextError):
            request_meter.measure(bundle, ToolExposureSnapshot(original.document_bytes + b" ", original.sha256))
        await adapter.aclose()

    async def test_configuration_snapshots_survive_caller_mutation(self):
        adapter, request, artifacts, _, _ = await make_provider("openai")
        result = await adapter.request(request)
        request = await continue_request(request, result, artifacts)
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        request_meter = meter(adapter, request, artifacts)
        projected = exposure(bundle["model_profile"])
        before = request_meter.measure(bundle, projected)
        request["step"]["model_profile"]["config_version"] = 2
        request["step"]["tools"].clear()
        artifacts.contents.clear()
        self.assertEqual(before, request_meter.measure(bundle, projected))
        await adapter.aclose()

    async def test_builder_omits_optional_units_and_rejects_mandatory_overflow(self):
        adapter, request, artifacts, _, _ = await make_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        projected = exposure(bundle["model_profile"])
        request_meter = meter(adapter, request, artifacts)
        mandatory_tokens = request_meter.measure(bundle, projected).input_tokens
        source = SourceVersion("source_goal", bundle["context"]["workspace_id"], 1, 1, "a" * 64)
        units = (
            ContextUnit("mandatory", 0, tuple(bundle["messages"]), (source.source_id,), True, 100),
            ContextUnit("optional", 1, (wrapper(content="unneeded history " * 100),), (source.source_id,), False, 1),
        )
        args = dict(
            assembly_id="assembly_meter", context=bundle["context"], model_profile=bundle["model_profile"],
            role="actor", units=units, sources=(source,), exposure=projected,
            capacity=CapacityPolicy(16_384, mandatory_tokens, 4096, 1024),
            server_now=datetime(2026, 12, 5, tzinfo=timezone.utc),
        )
        builder = DeterministicContextBuilder(request_meter)
        prepared = builder.build(**args)
        self.assertEqual(loads(prepared.input_bytes)["messages"], bundle["messages"])
        self.assertEqual(loads(prepared.manifest_bytes)["units"][1]["reason"], "capacity")
        args["capacity"] = replace(args["capacity"], input_limit_tokens=mandatory_tokens - 1)
        with self.assertRaises(ContextError) as raised:
            builder.build(**args)
        self.assertEqual(raised.exception.code, "CONTEXT_LIMIT_EXCEEDED")
        await adapter.aclose()

    async def test_estimate_policy_rejects_invalid_parameters_and_tracks_changes(self):
        adapter, request, artifacts, _, _ = await make_provider("openai")
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        for overrides in (
            {"tokens_per_byte": 0}, {"tokens_per_byte": True}, {"tokens_per_byte": 0.5},
            {"request_overhead_tokens": 0}, {"message_overhead_tokens": -1},
            {"tool_overhead_tokens": True}, {"version": ""},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ContextError):
                policy(bundle["model_profile"], **overrides)
        base = meter(adapter, request, artifacts).measure(bundle, exposure(bundle["model_profile"]))
        doubled = meter(adapter, request, artifacts, estimate_policy=policy(bundle["model_profile"], tokens_per_byte=2)).measure(bundle, exposure(bundle["model_profile"]))
        self.assertEqual(doubled.input_tokens, base.input_tokens + base.request_bytes)
        self.assertNotEqual(doubled.counter_version, base.counter_version)
        await adapter.aclose()

    async def test_meter_rejects_invalid_tools_and_unbounded_preloaded_artifacts(self):
        adapter, request, artifacts, _, _ = await make_provider("openai")
        for tools in (
            ({"name": "read_file", "version": 2},),
            ({"name": "native.unknown", "version": 1},),
            ({"name": "read_file", "version": 1}, {"name": "read_file", "version": 1}),
        ):
            with self.subTest(tools=tools), self.assertRaises(ContractError):
                meter(adapter, request, artifacts, tools=tools)
        artifacts.contents = {"bad": bytearray(b"mutable")}
        with self.assertRaises(ContextError):
            meter(adapter, request, artifacts)
        artifacts.contents = {"large": b"x" * (8 * 1024 * 1024 + 1)}
        with self.assertRaises(ContextError):
            meter(adapter, request, artifacts)
        await adapter.aclose()


if __name__ == "__main__":
    unittest.main()
