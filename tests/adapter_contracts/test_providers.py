"""One public assertion set, parameterized over both actual adapter classes.

Transport is offline. These assertions do not certify any hosted model/profile.
"""

import asyncio
from copy import deepcopy
import json
import unittest

from contracts.modules_v2 import validate_model_output, validate_module_response
from contracts.validation import loads
from devflow.infrastructure.models import ProviderProtocolError
from devflow.infrastructure.models.sdk_transport import ProviderTransportError
from tests.models.provider_fixtures import PROVIDERS, continue_request, make_provider


class ProviderContracts(unittest.IsolatedAsyncioTestCase):
    async def test_single_complete_request_has_exact_identity_and_valid_tool_binding(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, credentials, transport = await make_provider(provider)
                result = await adapter.request(request)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(len(credentials.bindings), 1)
                self.assertEqual(result["usage"]["input_tokens"], 100)
                self.assertEqual(result["usage"]["output_tokens"], 20)
                self.assertEqual(result["usage"]["cached_input_tokens"], 10)
                validate_module_response("model.request", result, request=request)
                output = loads(await artifacts.read(result["response_ref"]))
                validate_model_output(output, request=request)
                call = output["message"]["message"]["tool_calls"][0]
                self.assertEqual(call["invocation"]["name"], "read_file")
                self.assertEqual(call["provider_call_id"], "call_fixture")
                self.assertNotIn("opaque-fixture-state", json.dumps(output["message"]["message"]))
                await adapter.aclose()
                await adapter.aclose()
                self.assertTrue(transport.closed)

    async def test_missing_usage_does_not_retry_or_reject_complete_response(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, transport = await make_provider(provider)
                transport.response.pop("usage")
                result = await adapter.request(request)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["usage"]["measurement_quality"], "unknown")
                self.assertIsNone(result["usage"]["input_tokens"])
                self.assertEqual(len(transport.calls), 1)

    async def test_partial_with_usage_never_exposes_executable_output_or_continuation(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, transport = await make_provider(provider)
                if provider == "openai":
                    transport.response.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
                else:
                    transport.response["choices"][0]["finish_reason"] = "length"
                result = await adapter.request(request)
                self.assertEqual(result["status"], "failed")
                self.assertFalse(result["response_complete"])
                self.assertIsNone(result["continuation_ref"])
                self.assertEqual(result["finish_reason"], "length")
                self.assertEqual(result["usage"]["measurement_quality"], "measured")
                partial = loads(await artifacts.read(result["response_ref"]))
                self.assertNotIn("message", partial)
                self.assertEqual(len(transport.calls), 1)

    async def test_incomplete_or_unexposed_arguments_do_not_make_a_plan(self):
        for provider in PROVIDERS:
            for changed in ("incomplete", "unknown", "duplicate"):
                with self.subTest(provider=provider, changed=changed):
                    adapter, request, _, _, transport = await make_provider(provider)
                    if provider == "openai":
                        call = transport.response["output"][1]
                    else:
                        call = transport.response["choices"][0]["message"]["tool_calls"][0]["function"]
                    if changed == "incomplete":
                        call["arguments"] = '{"path":'
                    elif changed == "unknown":
                        call["name"] = "unexposed_tool"
                    else:
                        call["arguments"] = '{"path":"x","path":"y"}'
                    result = await adapter.request(request)
                    self.assertEqual(result["status"], "failed")
                    self.assertFalse(result["response_complete"])
                    self.assertIsNone(result["continuation_ref"])
                    self.assertEqual(len(transport.calls), 1)

    async def test_bound_profile_and_credential_rejected_before_secret_resolution(self):
        for provider in PROVIDERS:
            for field in ("credential_ref", "model_id"):
                with self.subTest(provider=provider, field=field):
                    adapter, request, _, credentials, transport = await make_provider(provider)
                    if field == "credential_ref":
                        request[field] = "different_reference"
                    else:
                        request["step"]["model_profile"][field] = "different-model"
                    with self.assertRaises(ProviderProtocolError):
                        await adapter.request(request)
                    self.assertFalse(credentials.bindings)
                    self.assertFalse(transport.calls)

    async def test_input_corruption_rejected_before_request(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, credentials, transport = await make_provider(provider)
                artifacts.contents[request["step"]["input_ref"]["artifact_id"]] = b"corrupt"
                with self.assertRaises(ProviderProtocolError):
                    await adapter.request(request)
                self.assertFalse(credentials.bindings)
                self.assertFalse(transport.calls)

    async def test_opaque_continuation_roundtrip_preserves_complete_tool_history(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, transport = await make_provider(provider)
                result = await adapter.request(request)
                resumed = await continue_request(request, result, artifacts)
                self.assertEqual((await adapter.request(resumed))["status"], "completed")
                payload = transport.calls[1][1]
                history = payload["input"] if provider == "openai" else payload["messages"]
                self.assertIn("opaque-fixture-state", json.dumps(history))
                if provider == "openai":
                    self.assertEqual(history[1]["type"], "reasoning")
                    self.assertEqual(history[2]["call_id"], "call_fixture")
                    self.assertEqual(history[3]["call_id"], "call_fixture")
                else:
                    self.assertEqual(history[1]["reasoning_content"], "opaque-fixture-state")
                    self.assertEqual(history[2]["tool_call_id"], "call_fixture")

    async def test_continuation_corruption_and_same_hash_wrong_source_fail_closed(self):
        for provider in PROVIDERS:
            for corruption in ("bytes", "source"):
                with self.subTest(provider=provider, corruption=corruption):
                    adapter, request, artifacts, _, transport = await make_provider(provider)
                    result = await adapter.request(request)
                    resumed = await continue_request(request, result, artifacts)
                    reference = result["continuation_ref"]["artifact"]
                    if corruption == "bytes":
                        artifacts.contents[reference["artifact_id"]] += b"corrupt"
                    else:
                        content = loads(artifacts.contents[reference["artifact_id"]])
                        content["source"]["source_run_id"] = "run_other"
                        changed = await artifacts.write(json.dumps(content).encode(), classification="restricted_raw")
                        bundle = loads(await artifacts.read(resumed["step"]["input_ref"]))
                        bundle["messages"][1]["continuation_ref"]["artifact"] = changed
                        new_input = await artifacts.write(json.dumps(bundle).encode(), classification="restricted_raw")
                        resumed["step"].update(input_ref=new_input, input_hash=new_input["sha256"])
                    with self.assertRaises(ProviderProtocolError):
                        await adapter.request(resumed)
                    self.assertEqual(len(transport.calls), 1)

    async def test_network_failure_is_single_attempt_and_never_echoes_details(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, transport = await make_provider(provider)
                transport.error = ProviderTransportError("MODEL_RATE_LIMITED")
                result = await adapter.request(request)
                self.assertEqual(result["error_code"], "MODEL_RATE_LIMITED")
                self.assertIsNone(result["response_ref"])
                self.assertEqual(len(transport.calls), 1)

    async def test_cancellation_waits_for_local_transport_cleanup(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, transport = await make_provider(provider)
                transport.release = asyncio.Event()
                task = asyncio.create_task(adapter.request(request))
                await transport.entered.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(transport.drained)
                self.assertEqual(len(transport.calls), 1)

    async def test_control_secret_is_not_persisted_even_if_provider_echoes_it(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, transport = await make_provider(provider)
                transport.response["unsafe_extra"] = "fixture-test-secret"
                before = deepcopy(artifacts.contents)
                result = await adapter.request(request)
                self.assertEqual(result["error_code"], "MODEL_SECRET_IN_RESPONSE")
                self.assertEqual(artifacts.contents, before)

    async def test_required_artifact_write_failure_is_not_reported_as_provider_success(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, _ = await make_provider(provider)
                async def fail_write(*args, **kwargs):
                    raise OSError("fixture storage fault")
                artifacts.write = fail_write
                with self.assertRaises(OSError):
                    await adapter.request(request)
