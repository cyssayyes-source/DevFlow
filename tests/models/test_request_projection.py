from __future__ import annotations

from copy import deepcopy
import json
import unittest

import httpx

from contracts.validation import loads
from devflow.infrastructure.models import ProviderProtocolError
from devflow.infrastructure.models.request_projection import build_request_payload, project_wire_request
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from tests.models.provider_fixtures import PROVIDERS, RESPONSES, Schemas, continue_request, make_provider
from tests.models.streaming_fixtures import make_streaming_provider


class RequestProjectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_pure_projection_matches_actual_sdk_body_in_both_modes(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    if streaming:
                        adapter, request, artifacts, _, seen = await make_streaming_provider(provider)
                    else:
                        adapter, request, artifacts, _, _ = await make_provider(provider)
                        seen = []

                        async def handler(http_request):
                            seen.append(http_request)
                            return httpx.Response(200, json=RESPONSES[provider])

                        adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler))
                    first = await adapter.request(request)
                    resumed = await continue_request(request, first, artifacts)
                    bundle = loads(await artifacts.read(resumed["step"]["input_ref"]))
                    original = deepcopy(bundle)
                    history = adapter.project_history(bundle, artifacts=artifacts.contents)
                    payload = build_request_payload(
                        adapter._binding, history, [Schemas().resolve("read_file", 1)],
                        max_output_tokens=resumed["step"]["max_output_tokens"],
                    )
                    projected = project_wire_request(payload, streaming=streaming)
                    self.assertEqual(bundle, original)
                    self.assertEqual((await adapter.request(resumed))["status"], "completed")
                    self.assertEqual(json.loads(seen[1].content), projected)
                    self.assertIn("opaque-fixture-state", json.dumps(projected))

    async def test_preloaded_history_has_no_reads_and_rejects_missing_or_changed_bytes(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, _ = await make_streaming_provider(provider)
                result = await adapter.request(request)
                resumed = await continue_request(request, result, artifacts)
                bundle = loads(await artifacts.read(resumed["step"]["input_ref"]))
                reference = bundle["messages"][1]["continuation_ref"]["artifact"]

                async def forbidden_read(_):
                    raise AssertionError("Pure projection read an artifact")

                artifacts.read = forbidden_read
                self.assertTrue(adapter.project_history(bundle, artifacts=artifacts.contents))
                with self.assertRaises(ProviderProtocolError):
                    adapter.project_history(bundle, artifacts={})
                changed = {**artifacts.contents, reference["artifact_id"]: b"changed"}
                with self.assertRaises(ProviderProtocolError):
                    adapter.project_history(bundle, artifacts=changed)
