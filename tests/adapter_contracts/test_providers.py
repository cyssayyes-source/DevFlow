"""One assertion set for both providers and each explicit envelope implementation.

Transport is offline. These assertions do not certify any hosted model/profile.
"""

import asyncio
from copy import deepcopy
import json
import unittest

from contracts.validation import loads
from devflow.infrastructure.models import ProviderProtocolError
from devflow.infrastructure.models.sdk_transport import ProviderTransportError
from tests.adapter_contracts.provider_factories import attempt_case, frozen_case, generic_case
from tests.models.provider_fixtures import PROVIDERS


class _ProviderAssertions:
    async def fixture(self, provider):
        case = await self.make_case(provider)
        self.addAsyncCleanup(case.resources[0].aclose)
        return case

    async def test_single_complete_request_has_exact_identity_and_valid_tool_binding(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                case = await self.fixture(provider)
                adapter, request, artifacts, credentials, transport = case.resources
                original_request = deepcopy(request)
                result = await adapter.request(request)
                self.assertEqual(request, original_request)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(len(credentials.bindings), 1)
                self.assertEqual(result["usage"]["input_tokens"], 100)
                self.assertEqual(result["usage"]["output_tokens"], 20)
                self.assertEqual(result["usage"]["cached_input_tokens"], 10)
                case.validate_result(result, request=request)
                output = loads(await artifacts.read(result["response_ref"]))
                case.validate_output(output, request=request)
                call = output["message"]["message"]["tool_calls"][0]
                self.assertEqual(call, case.expected_call)
                self.assertNotIn("opaque-fixture-state", json.dumps(output["message"]["message"]))
                await adapter.aclose()
                await adapter.aclose()
                self.assertTrue(transport.closed)

    async def test_missing_usage_does_not_retry_or_reject_complete_response(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, transport = (await self.fixture(provider)).resources
                transport.response.pop("usage")
                result = await adapter.request(request)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["usage"]["measurement_quality"], "unknown")
                self.assertIsNone(result["usage"]["input_tokens"])
                self.assertEqual(len(transport.calls), 1)

    async def test_partial_with_usage_never_exposes_executable_output_or_continuation(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, transport = (await self.fixture(provider)).resources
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
                    case = await self.fixture(provider)
                    adapter, request, _, _, transport = case.resources
                    if provider == "openai":
                        call = transport.response["output"][1]
                    else:
                        call = transport.response["choices"][0]["message"]["tool_calls"][0]["function"]
                    if changed == "incomplete":
                        call["arguments"] = '{"path":'
                    elif changed == "unknown":
                        call["name"] = "unexposed_tool"
                    else:
                        arguments = case.expected_call["invocation"]["arguments"]
                        key = next(iter(arguments))
                        # A last-value-wins parser would otherwise accept this exact schema.
                        call["arguments"] = (json.dumps({key: arguments[key]})[:-1]
                                             + "," + json.dumps(arguments)[1:])
                    result = await adapter.request(request)
                    self.assertEqual(result["status"], "failed")
                    self.assertFalse(result["response_complete"])
                    self.assertIsNone(result["continuation_ref"])
                    self.assertEqual(len(transport.calls), 1)

    async def test_bound_profile_and_credential_rejected_before_secret_resolution(self):
        for provider in PROVIDERS:
            for field in ("credential_ref", "model_id"):
                with self.subTest(provider=provider, field=field):
                    adapter, request, _, credentials, transport = (await self.fixture(provider)).resources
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
                adapter, request, artifacts, credentials, transport = (await self.fixture(provider)).resources
                artifacts.contents[request["step"]["input_ref"]["artifact_id"]] = b"corrupt"
                with self.assertRaises(ProviderProtocolError):
                    await adapter.request(request)
                self.assertFalse(credentials.bindings)
                self.assertFalse(transport.calls)

    async def test_opaque_continuation_roundtrip_preserves_complete_tool_history(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                case = await self.fixture(provider)
                adapter, request, artifacts, _, transport = case.resources
                result = await adapter.request(request)
                resumed = await case.continue_request(request, result, artifacts)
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
                    case = await self.fixture(provider)
                    adapter, request, artifacts, _, transport = case.resources
                    result = await adapter.request(request)
                    resumed = await case.continue_request(request, result, artifacts)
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
                adapter, request, _, _, transport = (await self.fixture(provider)).resources
                transport.error = ProviderTransportError("MODEL_RATE_LIMITED")
                result = await adapter.request(request)
                self.assertEqual(result["error_code"], "MODEL_RATE_LIMITED")
                self.assertIsNone(result["response_ref"])
                self.assertEqual(len(transport.calls), 1)

    async def test_cancellation_waits_for_local_transport_cleanup(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, _, _, transport = (await self.fixture(provider)).resources
                transport.release = asyncio.Event()
                task = asyncio.create_task(adapter.request(request))
                try:
                    await asyncio.wait_for(transport.entered.wait(), 5)
                    task.cancel()
                finally:
                    transport.release.set()
                    await asyncio.gather(task, return_exceptions=True)
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(transport.drained)
                self.assertEqual(len(transport.calls), 1)

    async def test_control_secret_is_not_persisted_even_if_provider_echoes_it(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, transport = (await self.fixture(provider)).resources
                transport.response["unsafe_extra"] = "fixture-test-secret"
                before = deepcopy(artifacts.contents)
                result = await adapter.request(request)
                self.assertEqual(result["error_code"], "MODEL_SECRET_IN_RESPONSE")
                self.assertEqual(artifacts.contents, before)

    async def test_required_artifact_write_failure_is_not_reported_as_provider_success(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, _, _ = (await self.fixture(provider)).resources
                async def fail_write(*args, **kwargs):
                    raise OSError("fixture storage fault")
                artifacts.write = fail_write
                with self.assertRaises(OSError):
                    await adapter.request(request)


class ProviderContracts(_ProviderAssertions, unittest.IsolatedAsyncioTestCase):
    make_case = staticmethod(frozen_case)


class GenericProviderContracts(_ProviderAssertions, unittest.IsolatedAsyncioTestCase):
    make_case = staticmethod(generic_case)


class AttemptProviderContracts(_ProviderAssertions, unittest.IsolatedAsyncioTestCase):
    make_case = staticmethod(attempt_case)
