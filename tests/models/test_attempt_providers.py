"""New attempt envelopes reuse pinned ChatModels and unchanged v2 originals."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import unittest
from unittest.mock import patch

import httpx

from contracts import model_attempt_v1 as attempts
from contracts.validation import ContractError, loads
from devflow.infrastructure.models.attempt_documents import (
    validate_attempt_continuation, validate_attempt_output,
)
from devflow.infrastructure.models.attempt_providers import (
    ADAPTER_VERSION, AttemptLangChainTransport, create_attempt_provider,
)
from devflow.infrastructure.models.documents_v2 import validate_model_document
from devflow.infrastructure.models.langchain_provider import create_langchain_provider
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION as LEGACY_ADAPTER_VERSION, LangChainTransport
from devflow.infrastructure.models.providers import ProviderProtocolError
from devflow.infrastructure.models.retry_advice import decode_retry_advice
from devflow.infrastructure.models.sdk_transport import ProviderTransportError
from devflow.application.models.ports import ProviderCancelled
from devflow.application.models.retry import RetryAfter
from devflow.tools.validation import canonical_bytes
from tests.context.test_meter_v2 import exposure, frames, meter
from tests.models import generic_fixtures
from tests.models.generic_fixtures import continue_generic, tool_response
from tests.models.provider_fixtures import PROVIDERS
from tests.models.streaming_fixtures import WireStream
from tests.models.test_client_close_evidence import ClosingTransport
from tests.models.test_owned_graph_stop import CountedTransport
from tests.models.test_retry_advice import NOW


async def fixture(provider, *, attempt_no=101):
    original_profile = generic_fixtures.profile

    def profile(name):
        return {**original_profile(name), "adapter_version": ADAPTER_VERSION}

    with patch.object(generic_fixtures, "profile", profile):
        original, request, artifacts, credentials, _, material = await generic_fixtures.make_generic_provider(provider)
    await original.aclose()
    request.update(contract_version=attempts.CONTRACT_VERSION, attempt_no=attempt_no)
    return original._binding, request, artifacts, credentials, material


def provider_for(binding, artifacts, credentials, material, transport, *, streaming=False):
    return create_attempt_provider(binding, artifacts=artifacts, credentials=credentials,
        tool_artifacts=material.artifacts.objects, http_transport=transport,
        streaming=streaming, clock=lambda: NOW)


class AttemptProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_large_numbers_meter_and_v2_continuation_across_both_chatmodels(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                for number in (101, attempts.MAX_ATTEMPT_NUMBER):
                    with self.subTest(provider=provider, streaming=streaming, attempt_no=number):
                        binding, request, artifacts, credentials, material = await fixture(provider, attempt_no=number)
                        original_request = deepcopy(request)
                        seen = []

                        def handler(wire):
                            seen.append(wire)
                            if streaming:
                                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                                      stream=WireStream(frames(provider)))
                            return httpx.Response(200, json=tool_response(provider))

                        transport = CountedTransport(handler)
                        adapter = provider_for(binding, artifacts, credentials, material, transport, streaming=streaming)
                        self.addAsyncCleanup(adapter.aclose)
                        self.assertIs(adapter._transport.supplied_http_transport, transport)
                        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
                        counter = meter(adapter, request, artifacts, streaming=streaming)
                        self.assertIs(counter._projector, adapter)
                        measured = counter.measure(bundle, exposure(request, material))
                        self.assertEqual(credentials.bindings, [])
                        result = await adapter.request(request)
                        await adapter.aclose()
                        attempts.validate_attempt_result(result, request=request)
                        self.assertEqual(result["status"], "completed", result)
                        self.assertEqual((result["contract_version"], result["attempt_no"]),
                                         (attempts.CONTRACT_VERSION, number))
                        self.assertEqual((len(seen), transport.close_count), (1, 1))
                        self.assertEqual(measured.request_bytes, len(seen[0].content))
                        self.assertEqual(request, original_request)
                        self.assertEqual((result["usage"]["input_tokens"], result["usage"]["output_tokens"]), (13, 7))
                        output = loads(await artifacts.read(result["response_ref"]))
                        continuation = result["continuation_ref"]
                        validate_attempt_output(output, request=request)
                        validate_attempt_continuation(continuation, request=request)
                        self.assertEqual(output["contract_version"], "model.v2")
                        self.assertEqual(continuation["contract_version"], "model.v2")
                        self.assertEqual(output["message"]["continuation_ref"], continuation)
                        self.assertEqual(continuation["source_attempt_id"], request["attempt_id"])
                        envelope = loads(await artifacts.read(continuation["artifact"]))
                        self.assertEqual(envelope["codec"], binding.profile["api_profile"]
                                         + f".model-v2.continuation.{2 if streaming else 1}")
                        with self.assertRaises(ContractError):
                            validate_model_document("ModelAttemptRequest", request)
                        with self.assertRaises(ContractError):
                            validate_model_document("ModelAttemptResult", result)
                        changed = deepcopy(request)
                        changed["attempt_no"] = 102 if number == 101 else number - 1
                        with self.assertRaises(ContractError):
                            attempts.validate_attempt_result(result, request=changed)
                        if number == 101:
                            next_request = await continue_generic(request, result, artifacts)
                            next_request["attempt_no"] = 102
                            next_transport = CountedTransport(handler)
                            reopened = provider_for(binding, artifacts, credentials, material,
                                                    next_transport, streaming=streaming)
                            self.addAsyncCleanup(reopened.aclose)
                            next_bundle = loads(await artifacts.read(next_request["step"]["input_ref"]))
                            next_measured = meter(reopened, next_request, artifacts, streaming=streaming).measure(
                                next_bundle, exposure(next_request, material))
                            second = await reopened.request(next_request)
                            await reopened.aclose()
                            self.assertEqual(second["status"], "completed", second)
                            self.assertEqual((second["attempt_no"], next_transport.close_count), (102, 1))
                            self.assertEqual(next_measured.request_bytes, len(seen[1].content))
                            sent = loads(seen[1].content)
                            history = sent["input" if provider == "openai" else "messages"]
                            native = envelope["response"]["output"] if provider == "openai" else [
                                envelope["response"]["choices"][0]["message"]]
                            self.assertEqual(history[1:1 + len(native)], native)

    async def test_old_new_and_mixed_requests_fail_before_credentials_or_http(self):
        binding, request, artifacts, credentials, material = await fixture("openai")
        seen = []
        transport = CountedTransport(lambda wire: seen.append(wire))
        adapter = provider_for(binding, artifacts, credentials, material, transport)
        self.addAsyncCleanup(adapter.aclose)
        for number in (0, True, 1.0, attempts.MAX_ATTEMPT_NUMBER + 1):
            with self.subTest(number=number), self.assertRaises(ContractError):
                await adapter.request({**request, "attempt_no": number})
        old = {**deepcopy(request), "contract_version": "model.v2", "attempt_no": 1}
        mixed = deepcopy(request)
        mixed["step"]["contract_version"] = attempts.CONTRACT_VERSION
        for invalid in (old, mixed):
            with self.assertRaises(ContractError):
                await adapter.request(invalid)
        original, _, _, old_credentials, old_transport, _ = await generic_fixtures.make_generic_provider("openai")
        self.addAsyncCleanup(original.aclose)
        with self.assertRaises(ContractError):
            await original.request({**request, "attempt_no": 1})
        with self.assertRaises(ProviderProtocolError):
            create_attempt_provider(replace(binding, profile={**binding.profile, "adapter_version": LEGACY_ADAPTER_VERSION}),
                artifacts=artifacts, credentials=credentials,
                tool_artifacts=material.artifacts.objects)
        with self.assertRaises(ProviderProtocolError):
            create_langchain_provider(binding, artifacts=artifacts, credentials=credentials,
                tool_artifacts=material.artifacts.objects)
        self.assertEqual((seen, credentials.bindings, old_credentials.bindings, old_transport.calls), ([], [], [], []))

    async def test_transports_refuse_the_other_adapter_without_rewriting_profile(self):
        binding, *_ = await fixture("openai")
        old_binding = replace(binding, profile={**binding.profile, "adapter_version": LEGACY_ADAPTER_VERSION})
        for transport, wrong in ((LangChainTransport(), binding), (AttemptLangChainTransport(), old_binding)):
            self.addAsyncCleanup(transport.aclose)
            with patch.object(httpx, "AsyncHTTPTransport", side_effect=AssertionError("allocated HTTP")):
                with self.assertRaisesRegex(ProviderTransportError, "MODEL_BINDING_MISMATCH"):
                    await transport.send(wrong, "fixture", {}, timeout=1)

    async def test_original_output_and_continuation_bind_all_available_source_fields(self):
        binding, request, artifacts, credentials, material = await fixture("openai")
        adapter = provider_for(binding, artifacts, credentials, material,
            CountedTransport(lambda _: httpx.Response(200, json=tool_response("openai"))))
        self.addAsyncCleanup(adapter.aclose)
        result = await adapter.request(request)
        output = loads(await artifacts.read(result["response_ref"]))
        reference = result["continuation_ref"]
        for mutate in (
            lambda r: r.update(attempt_id="foreign_attempt"),
            lambda r: r["step"].update(model_step_id="foreign_step"),
            lambda r: r["step"]["context"].update(run_id="foreign_run"),
            lambda r: r["step"]["model_profile"].update(model_id="foreign_model"),
            lambda r: r["step"].update(role="planner"),
            lambda r: r["step"]["tool_catalog"].update(catalog_id="foreign_catalog"),
            lambda r: r["step"]["tool_exposure_ref"].update(artifact_id="foreign_exposure"),
        ):
            changed = deepcopy(request)
            mutate(changed)
            attempts.validate_attempt_request(changed)
            for validate, value in ((validate_attempt_output, output), (validate_attempt_continuation, reference)):
                with self.assertRaises(ContractError):
                    validate(value, request=changed)
        for field in ("workspace_id", "based_input_seq", "context_revision"):
            changed = deepcopy(request)
            changed["step"]["context"][field] = "foreign_workspace" if field == "workspace_id" else 1
            with self.assertRaises(ContractError):
                validate_attempt_output(output, request=changed)
        for validate, value in ((validate_attempt_output, output), (validate_attempt_continuation, reference)):
            with self.assertRaises(ContractError):
                validate({**value, "contract_version": attempts.CONTRACT_VERSION}, request=request)
            with self.assertRaises(ContractError):
                validate(value, request={**request, "contract_version": "model.v2", "attempt_no": 1})

    async def test_partial_stream_keeps_raw_evidence_without_output_or_continuation(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                binding, request, artifacts, credentials, material = await fixture(provider)
                raw_frames = frames(provider)[:-1] if provider == "deepseek" else frames(provider)[:1]
                wire = WireStream(raw_frames)
                transport = CountedTransport(lambda _: httpx.Response(200,
                    headers={"content-type": "text/event-stream"}, stream=wire))
                adapter = provider_for(binding, artifacts, credentials, material, transport, streaming=True)
                self.addAsyncCleanup(adapter.aclose)
                result = await adapter.request(request)
                await adapter.aclose()
                attempts.validate_attempt_result(result, request=request)
                self.assertEqual((result["status"], result["attempt_no"], result["error_code"]),
                                 ("failed", 101, "MODEL_STREAM_INCOMPLETE"))
                self.assertFalse(result["response_complete"])
                self.assertIsNone(result["continuation_ref"])
                saved = loads(await artifacts.read(result["response_ref"]))
                self.assertNotIn("message", saved)
                self.assertEqual(await artifacts.read(saved["transport"]["raw_ref"]), b"".join(raw_frames))
                self.assertTrue(wire.closed)
                self.assertEqual(transport.close_count, 1)
                self.assertEqual(result["usage"]["measurement_quality"], "measured" if provider == "deepseek" else "unknown")

    async def test_retry_after_binds_original_full_request_at_attempt_101(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    binding, request, artifacts, credentials, material = await fixture(provider)
                    transport = CountedTransport(lambda _: httpx.Response(429, headers={"Retry-After": "12"},
                        json={"error": {"message": "untrusted response"}}))
                    adapter = provider_for(binding, artifacts, credentials, material, transport, streaming=streaming)
                    self.addAsyncCleanup(adapter.aclose)
                    result = await adapter.request(request)
                    await adapter.aclose()
                    attempts.validate_attempt_result(result, request=request)
                    content = await artifacts.read(result["response_ref"])
                    self.assertEqual(decode_retry_advice(content, request=request, result=result), RetryAfter(429, NOW, 12))
                    self.assertEqual(loads(content)["request_sha256"], sha256(canonical_bytes(request)).hexdigest())
                    self.assertNotIn(b"untrusted", content)
                    self.assertEqual(transport.close_count, 1)
                    changed_request, changed_result = deepcopy(request), deepcopy(result)
                    changed_request["attempt_no"] = changed_result["attempt_no"] = 102
                    with self.assertRaises(ContractError):
                        decode_retry_advice(content, request=changed_request, result=changed_result)
                    with self.assertRaises(ContractError):
                        decode_retry_advice(content, request=request,
                                           result={**result, "contract_version": "model.v2", "attempt_no": 1})

    async def test_cancellation_joins_original_client_and_keeps_usage_on_new_result(self):
        for provider in PROVIDERS:
            for streaming in (False, True):
                with self.subTest(provider=provider, streaming=streaming):
                    binding, request, artifacts, credentials, material = await fixture(provider)
                    raw_frames = frames(provider)
                    wire = WireStream(raw_frames)
                    response = (httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=wire)
                                if streaming else httpx.Response(200, json=tool_response(provider)))
                    transport = ClosingTransport(response)
                    adapter = provider_for(binding, artifacts, credentials, material, transport, streaming=streaming)
                    self.addAsyncCleanup(adapter.aclose)
                    task = asyncio.create_task(adapter.request(request))
                    try:
                        await asyncio.wait_for(transport.entered.wait(), 10)
                        task.cancel()
                        await asyncio.sleep(0)
                        task.cancel()
                        await asyncio.sleep(0)
                        self.assertFalse(task.done())
                        self.assertFalse(transport.closed)
                    finally:
                        transport.release.set()
                        await asyncio.gather(task, return_exceptions=True)
                    with self.assertRaises(ProviderCancelled) as caught:
                        await task
                    result = caught.exception.result
                    attempts.validate_attempt_result(result, request=request)
                    self.assertEqual((result["status"], result["attempt_no"]), ("cancelled", 101))
                    self.assertFalse(result["response_complete"])
                    self.assertIsNone(result["continuation_ref"])
                    self.assertEqual((result["usage"]["input_tokens"], result["usage"]["output_tokens"]), (13, 7))
                    saved = loads(await artifacts.read(result["response_ref"]))
                    self.assertNotIn("message", saved)
                    if streaming:
                        self.assertEqual(await artifacts.read(saved["transport"]["raw_ref"]), b"".join(raw_frames))
                    else:
                        self.assertEqual(saved["response"], tool_response(provider))
                    await adapter.aclose()
                    self.assertEqual((len(transport.requests), transport.closes, transport.closed), (1, 1, True))


if __name__ == "__main__":
    unittest.main()
