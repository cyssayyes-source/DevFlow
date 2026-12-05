"""Generic assembly and restarted replay through both actual SDK adapters."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from contracts.validation import loads
from devflow.context.builder import ContextError, canonical_bytes, verify_source_guard
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.documents_v2 import validate_prepared_context
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.ports.context import CapacityPolicy, ContextUnit, SourceVersion
from devflow.runtime.ports.model import ModelBinding
from tests.context.test_meter_v2 import exposure, frames, meter
from tests.models.generic_fixtures import continue_generic, make_generic_provider, tool_response
from tests.models.provider_fixtures import PROVIDERS, wrapper
from tests.models.streaming_fixtures import WireStream


class GenericContextCompositionTests(unittest.IsolatedAsyncioTestCase):
    async def test_assembly_trim_restart_replay_and_sdk_bytes_share_one_boundary(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    adapter, request, artifacts, credentials, _, fixture = await make_generic_provider(provider)
                    seen = []

                    async def handler(http_request):
                        seen.append(http_request)
                        if streaming:
                            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                                  stream=WireStream(frames(provider)))
                        return httpx.Response(200, json=tool_response(provider))

                    def transport():
                        return OpenAISDKTransport(http_transport=httpx.MockTransport(handler), streaming=streaming)

                    adapter._transport = transport()
                    context = request["step"]["context"]
                    now = datetime(2026, 12, 6, tzinfo=timezone.utc)
                    initial = loads(await artifacts.read(request["step"]["input_ref"]))["messages"][0]
                    instruction = SourceVersion("instruction", context["workspace_id"], 1, 1,
                                                sha256(canonical_bytes(initial)).hexdigest())
                    instruction_unit = ContextUnit("instruction", 0, (initial,), (instruction.source_id,), True, 100)
                    capacity = CapacityPolicy(65_536, 50_000, 4096, 1024, max_messages=3)

                    def prepare(current_adapter, current_request, units, sources):
                        builder = GenericContextBuilder(
                            meter(current_adapter, current_request, artifacts, streaming=streaming),
                            tool_exposure_ref=current_request["step"]["tool_exposure_ref"],
                        )
                        with patch.object(artifacts, "read", AsyncMock(side_effect=AssertionError("hidden artifact read"))), \
                                patch.object(credentials, "resolve", AsyncMock(side_effect=AssertionError("hidden credential read"))):
                            prepared = builder.build(
                                assembly_id=current_request["step"]["model_step_id"], context=context,
                                model_profile=current_request["step"]["model_profile"], role="actor",
                                units=units, sources=sources, exposure=exposure(current_request, fixture),
                                capacity=capacity, server_now=now,
                            )
                            artifacts.read.assert_not_called()
                            credentials.resolve.assert_not_called()
                        validate_prepared_context(prepared)
                        verify_source_guard(prepared.source_guard, context=context,
                                            current_sources=sources, server_now=now)
                        return prepared

                    async def dispatch(current_adapter, current_request, prepared):
                        reference = await artifacts.write(prepared.input_bytes, classification="restricted_raw")
                        current_request["step"].update(input_ref=reference, input_hash=reference["sha256"])
                        result = await current_adapter.request(current_request)
                        self.assertEqual(result["status"], "completed", result["error_code"])
                        self.assertEqual(prepared.measurement.request_bytes, len(seen[-1].content))
                        self.assertEqual(prepared.input_sha256, reference["sha256"])
                        return result

                    first = prepare(adapter, request, (instruction_unit,), (instruction,))
                    self.assertEqual(seen, [])
                    first_result = await dispatch(adapter, request, first)
                    continued = await continue_generic(request, first_result, artifacts)
                    history = loads(await artifacts.read(continued["step"]["input_ref"]))["messages"]
                    replay = SourceVersion("tool_observation", context["workspace_id"], 1, 1,
                                           sha256(canonical_bytes(history[1:])).hexdigest())
                    optional = SourceVersion("optional", context["workspace_id"], 1, 1,
                                             sha256(b"unrelated history").hexdigest())
                    units = (
                        instruction_unit,
                        ContextUnit("tool_group", 1, tuple(history[1:]), (replay.source_id,), True, 100),
                        ContextUnit("optional", 2, (wrapper(content="unrelated history"),),
                                    (optional.source_id,), False, 0),
                    )
                    await adapter.aclose()
                    binding = ModelBinding("https://provider.test/v1", "credential_fixture",
                                           deepcopy(request["step"]["model_profile"]), thinking=provider == "deepseek")
                    restarted = type(adapter)(binding, artifacts=artifacts, credentials=credentials,
                                              tool_artifacts=fixture.artifacts.objects, transport=transport())
                    try:
                        second = prepare(restarted, continued, units, (instruction, replay, optional))
                        bundle = loads(second.input_bytes)
                        manifest = loads(second.manifest_bytes)
                        self.assertEqual(bundle["messages"], history)
                        self.assertEqual(manifest["units"][2]["reason"], "capacity")
                        self.assertEqual({source.source_id for source in second.source_guard.sources},
                                         {instruction.source_id, replay.source_id})
                        self.assertEqual(bundle["messages"][1]["continuation_ref"], first_result["continuation_ref"])
                        await dispatch(restarted, continued, second)
                        self.assertEqual(len(seen), 2)
                        self.assertEqual(len(credentials.bindings), 2)
                        with self.assertRaises(ContextError) as error:
                            verify_source_guard(
                                second.source_guard, context=context, server_now=now,
                                current_sources=(instruction, replace(replay, validity_version=2), optional),
                            )
                        self.assertEqual(error.exception.code, "CONTEXT_SOURCE_STALE")
                        self.assertEqual(len(seen), 2)
                    finally:
                        await restarted.aclose()


if __name__ == "__main__":
    unittest.main()
