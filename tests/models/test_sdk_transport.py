"""The real SDK talks to httpx.MockTransport; no external network is used."""

import json
import unittest

import httpx

from devflow.infrastructure.models import DeepSeekProvider, OpenAIProvider, ProviderProtocolError
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.ports.model import ModelBinding
from tests.models.provider_fixtures import PROVIDERS, RESPONSES, make_provider, profile


class SDKTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_sdk_serializes_one_request_with_bound_profile_and_safe_settings(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, _ = await make_provider(provider)
                seen = []
                async def handler(http_request):
                    seen.append(http_request)
                    return httpx.Response(200, json=RESPONSES[provider])
                adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler))
                result = await adapter.request(request)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0].headers["authorization"], "Bearer fixture-test-secret")
                self.assertEqual(seen[0].headers["accept-encoding"], "identity")
                body = json.loads(seen[0].content)
                self.assertFalse(body["stream"])
                self.assertEqual(body["model"], "configured-model")
                if provider == "openai":
                    self.assertEqual(seen[0].url.path, "/v1/responses")
                    self.assertFalse(body["store"])
                    self.assertEqual(body["include"], ["reasoning.encrypted_content"])
                    self.assertFalse(body["parallel_tool_calls"])
                    self.assertFalse(body["tools"][0]["strict"])
                else:
                    self.assertEqual(seen[0].url.path, "/v1/chat/completions")
                    self.assertEqual(body["thinking"], {"type": "enabled"})
                    self.assertNotIn("strict", body["tools"][0]["function"])
                await adapter.aclose()

    async def test_rate_limit_and_server_failure_do_not_trigger_sdk_retry(self):
        for provider in PROVIDERS:
            for status in (429, 503):
                with self.subTest(provider=provider, status=status):
                    adapter, request, _, _, _ = await make_provider(provider)
                    seen = []
                    async def handler(http_request):
                        seen.append(http_request)
                        return httpx.Response(status, json={"error": {"message": "fixture error"}}, headers={"Retry-After": "1"})
                    adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler))
                    result = await adapter.request(request)
                    self.assertEqual(result["status"], "failed")
                    self.assertEqual(result["error_code"], "MODEL_RATE_LIMITED" if status == 429 else "MODEL_SERVICE_ERROR")
                    self.assertEqual(len(seen), 1)

    async def test_redirect_is_not_followed_with_bound_credential(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, _ = await make_provider(provider)
                seen = []
                async def handler(http_request):
                    seen.append(http_request)
                    return httpx.Response(307, headers={"Location": "https://other.test/stolen"})
                adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler))
                result = await adapter.request(request)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error_code"], "MODEL_HTTP_ERROR")
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0].url.host, "provider.test")

    async def test_response_size_is_bounded_before_sdk_decoding(self):
        adapter, request, artifacts, _, _ = await make_provider("openai")
        async def handler(http_request):
            return httpx.Response(200, json=RESPONSES["openai"])
        adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler), max_response_bytes=20)
        result = await adapter.request(request)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error_code"], "MODEL_PAYLOAD_TOO_LARGE")
        self.assertEqual(len(artifacts.contents), 1)

    async def test_compressed_response_is_rejected_at_transport_boundary(self):
        adapter, request, _, _, _ = await make_provider("openai")
        async def handler(http_request):
            return httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"opaque compressed body"))
        adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler))
        result = await adapter.request(request)
        self.assertEqual(result["error_code"], "MODEL_RESPONSE_ENCODING_UNSUPPORTED")

    async def test_missing_thinking_continuation_never_becomes_a_complete_response(self):
        adapter, request, _, _, transport = await make_provider("deepseek")
        del transport.response["choices"][0]["message"]["reasoning_content"]
        result = await adapter.request(request)
        self.assertFalse(result["response_complete"])
        self.assertEqual(result["error_code"], "MODEL_CONTINUATION_REQUIRED")

    async def test_invalid_binding_is_rejected_without_resolving_a_secret(self):
        for provider in PROVIDERS:
            for endpoint in ("http://provider.test/v1", "https://user:password@provider.test/v1", "https://provider.test/v1?key=secret", "https://provider.test/v1#fragment", "https://provider.test\\other/v1"):
                with self.subTest(provider=provider, endpoint=endpoint):
                    _, _, artifacts, credentials, transport = await make_provider(provider)
                    implementation = OpenAIProvider if provider == "openai" else DeepSeekProvider
                    with self.assertRaises(ProviderProtocolError):
                        implementation(ModelBinding(endpoint, "credential_fixture", profile(provider)), artifacts=artifacts, credentials=credentials, tool_schemas=None, transport=transport)
                    self.assertFalse(credentials.bindings)

    async def test_usage_token_subcounts_are_not_added_to_totals(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, transport = await make_provider(provider)
                if provider == "openai":
                    transport.response["usage"]["output_tokens_details"]["reasoning_tokens"] = 15
                result = await adapter.request(request)
                self.assertEqual(result["usage"]["output_tokens"], 20)
                self.assertEqual(result["usage"]["input_tokens"], 100)

    async def test_invalid_json_and_nonobject_sdk_responses_are_sanitized(self):
        for body in (b"{not valid json", b"[]"):
            with self.subTest(body=body):
                adapter, request, _, _, _ = await make_provider("openai")
                async def handler(http_request):
                    return httpx.Response(200, content=body, headers={"Content-Type": "application/json"})
                adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(handler))
                result = await adapter.request(request)
                self.assertEqual(result["error_code"], "MODEL_RESPONSE_INVALID")
                self.assertFalse(result["response_complete"])
