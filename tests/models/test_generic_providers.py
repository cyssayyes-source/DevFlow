from copy import deepcopy
import asyncio
import unittest

from contracts.modules_v2 import validate_module_request
from contracts.validation import ContractError, loads
from devflow.infrastructure.models.generic_providers import GenericDeepSeekProvider, GenericOpenAIProvider
from devflow.infrastructure.models.streaming import StreamResponse
from devflow.application.models.ports import ModelBinding, ProviderCancelled
from devflow.tools.validation import canonical_bytes, digest
from tests.models.generic_fixtures import continue_generic, make_generic_provider, tool_response
from tests.models.provider_fixtures import PROVIDERS, make_provider, wrapper
from tests.tools.test_harness import HarnessFixture


def reopen(provider, request, artifacts, credentials, transport, fixture, material=None):
    cls = GenericOpenAIProvider if provider == "openai" else GenericDeepSeekProvider
    return cls(ModelBinding("https://provider.test/v1", request["credential_ref"],
                            request["step"]["model_profile"], thinking=provider == "deepseek"),
               artifacts=artifacts, credentials=credentials, transport=transport,
               tool_artifacts=fixture.artifacts.objects if material is None else material)


class GenericProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_attempt_exact_projection_and_reopened_continuation(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, credentials, transport, fixture = await make_generic_provider(provider)
                result = await adapter.request(request)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(result["usage"]["input_tokens"], 13)
                output = loads(await artifacts.read(result["response_ref"]))
                call = output["message"]["message"]["tool_calls"][0]
                self.assertEqual(call["provider_name"], "echo_fixed")
                self.assertEqual(call["invocation"], {"tool": fixture.tool, "arguments": {"text": "hello"}})
                exposure = loads(fixture.artifacts.objects[request["step"]["tool_exposure_ref"]["artifact_id"]])
                schema_ref = exposure["entries"][0]["provider_schema_ref"]
                self.assertEqual(transport.calls[0][1]["tools"], [loads(fixture.artifacts.objects[schema_ref["artifact_id"]])])
                next_request = await continue_generic(request, result, artifacts)
                restarted = reopen(provider, request, artifacts, credentials, transport, fixture)
                second = await restarted.request(next_request)
                self.assertEqual(second["status"], "completed")
                self.assertEqual(len(transport.calls), 2)
                history = transport.calls[1][1]["input" if provider == "openai" else "messages"]
                replay_id = history[1]["call_id"] if provider == "openai" else history[1]["tool_calls"][0]["id"]
                self.assertEqual(replay_id, "call_fixture")
                await restarted.aclose()

    async def test_frozen_and_generic_requests_reject_each_other_before_dispatch(self):
        for provider in PROVIDERS:
            generic, request, _, _, transport, _ = await make_generic_provider(provider)
            frozen, old_request, _, _, old_transport = await make_provider(provider)
            for target, invalid in ((generic, old_request), (frozen, request)):
                with self.assertRaises(ContractError):
                    await target.request(invalid)
            with self.assertRaises(ContractError):
                validate_module_request("model.request", request)
            self.assertFalse(transport.calls)
            self.assertFalse(old_transport.calls)

    async def test_unknown_name_self_reported_identity_invalid_arguments_and_call_limit(self):
        for provider in PROVIDERS:
            for response in (
                tool_response(provider, name="unexposed"),
                tool_response(provider, arguments={"text": "x" * 33}),
                tool_response(provider, arguments={"text": "hello", "version": 2}),
            ):
                adapter, request, _, _, transport, _ = await make_generic_provider(provider)
                transport.response = response
                result = await adapter.request(request)
                self.assertEqual(result["status"], "failed")
                self.assertFalse(result["response_complete"])
                self.assertIsNone(result["continuation_ref"])
                self.assertEqual(len(transport.calls), 1)
            adapter, request, _, _, transport, _ = await make_generic_provider(provider)
            response = tool_response(provider)
            calls = response["output"] if provider == "openai" else response["choices"][0]["message"]["tool_calls"]
            calls *= 7
            transport.response = response
            self.assertEqual((await adapter.request(request))["error_code"], "MODEL_TOOL_CALL_LIMIT")

    async def test_old_exposure_maps_original_tool_while_current_name_maps_another(self):
        for provider in PROVIDERS:
            fixture = HarnessFixture()
            second_definition = deepcopy(fixture.definition)
            second_definition["tool_id"] = "native.other_echo"
            second_tool = fixture.ref(second_definition)
            fixture.registry.register(second_tool)
            manifest = {"catalog_id": fixture.catalog["catalog_id"], "version": 1, "tools": [fixture.tool, second_tool]}
            fixture.catalog.update(catalog_digest=digest(manifest), manifest_ref=fixture.artifacts.put(manifest))
            first, request, artifacts, credentials, transport, _ = await make_generic_provider(provider, fixture=fixture)
            result = await first.request(request)
            next_request = await continue_generic(request, result, artifacts)
            _, current, _, _, _, _ = await make_generic_provider(provider, fixture=fixture, tool=second_tool)
            bundle = loads(await artifacts.read(next_request["step"]["input_ref"]))
            for key in ("tool_exposure_ref", "tool_exposure_digest"):
                bundle[key] = current["step"][key]
                next_request["step"][key] = current["step"][key]
            ref = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
            next_request["step"].update(input_ref=ref, input_hash=ref["sha256"])
            restarted = reopen(provider, next_request, artifacts, credentials, transport, fixture)
            new_result = await restarted.request(next_request)
            self.assertEqual(new_result["status"], "completed")
            new_output = loads(await artifacts.read(new_result["response_ref"]))
            self.assertEqual(new_output["message"]["message"]["tool_calls"][0]["invocation"]["tool"], second_tool)
            original = loads(await artifacts.read(result["response_ref"]))
            self.assertEqual(original["message"]["message"]["tool_calls"][0]["invocation"]["tool"], fixture.tool)
            material = dict(fixture.artifacts.objects)
            material.pop(request["step"]["tool_exposure_ref"]["artifact_id"])
            missing = reopen(provider, next_request, artifacts, credentials, transport, fixture, material)
            before = len(credentials.bindings)
            with self.assertRaises(ContractError):
                await missing.request(next_request)
            self.assertEqual(len(credentials.bindings), before)

    async def test_continuation_mapping_tampering_rejected_even_with_new_artifact_hash(self):
        for provider in PROVIDERS:
            adapter, request, artifacts, credentials, transport, _ = await make_generic_provider(provider)
            result = await adapter.request(request)
            next_request = await continue_generic(request, result, artifacts)
            bundle = loads(await artifacts.read(next_request["step"]["input_ref"]))
            continuation = bundle["messages"][1]["continuation_ref"]
            envelope = loads(await artifacts.read(continuation["artifact"]))
            envelope["mapping"]["echo_fixed"]["definition_digest"] = "0" * 64
            continuation["artifact"] = await artifacts.write(canonical_bytes(envelope), classification="restricted_raw")
            ref = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
            next_request["step"].update(input_ref=ref, input_hash=ref["sha256"])
            with self.assertRaises(ContractError):
                await adapter.request(next_request)
            self.assertEqual(len(credentials.bindings), 1)
            self.assertEqual(len(transport.calls), 1)

    async def test_nonactor_empty_exposure_and_complete_group_requirement(self):
        for provider in PROVIDERS:
            adapter, request, _, _, transport, _ = await make_generic_provider(provider, role="planner")
            result = await adapter.request(request)
            self.assertEqual(result["status"], "failed")
            self.assertNotIn("tools", transport.calls[0][1])
            adapter, request, artifacts, _, transport, _ = await make_generic_provider(provider)
            result = await adapter.request(request)
            next_request = await continue_generic(request, result, artifacts)
            complete = loads(await artifacts.read(next_request["step"]["input_ref"]))
            for messages in (complete["messages"][:-1], complete["messages"] + [complete["messages"][-1]],
                             complete["messages"][:2] + [wrapper()] + complete["messages"][2:]):
                changed = {**complete, "messages": messages}
                ref = await artifacts.write(canonical_bytes(changed), classification="restricted_raw")
                next_request["step"].update(input_ref=ref, input_hash=ref["sha256"])
                with self.assertRaises(ContractError):
                    await adapter.request(next_request)
            self.assertEqual(len(transport.calls), 1)

    async def test_continuation_source_rejects_numeric_type_aliases(self):
        for provider in PROVIDERS:
            adapter, request, artifacts, credentials, transport, _ = await make_generic_provider(provider)
            result = await adapter.request(request)
            for version in (True, 1.0):
                next_request = await continue_generic(request, result, artifacts)
                bundle = loads(await artifacts.read(next_request["step"]["input_ref"]))
                continuation = bundle["messages"][1]["continuation_ref"]
                envelope = loads(await artifacts.read(continuation["artifact"]))
                envelope["source"]["tool_catalog"]["version"] = version
                continuation["artifact"] = await artifacts.write(canonical_bytes(envelope), classification="restricted_raw")
                ref = await artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
                next_request["step"].update(input_ref=ref, input_hash=ref["sha256"])
                with self.assertRaises(ContractError):
                    await adapter.request(next_request)
            self.assertEqual(len(credentials.bindings), 1)
            self.assertEqual(len(transport.calls), 1)

    async def test_error_cancel_usage_and_secret_boundaries_stay_single_request(self):
        for provider in PROVIDERS:
            adapter, request, _, _, transport, _ = await make_generic_provider(provider)
            transport.response.pop("usage")
            result = await adapter.request(request)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["usage"]["measurement_quality"], "unknown")
            transport.release = asyncio.Event()
            transport.entered.clear()
            task = asyncio.create_task(adapter.request(request))
            await asyncio.wait_for(transport.entered.wait(), 5)
            task.cancel()
            with self.assertRaises(ProviderCancelled) as raised:
                await task
            self.assertEqual(raised.exception.result["contract_version"], "model.v2")
            self.assertTrue(transport.drained)
            self.assertEqual(len(transport.calls), 2)

    async def test_complete_looking_unverified_stream_never_produces_tool_calls(self):
        for factory in (make_generic_provider, make_provider):
            for provider in PROVIDERS:
                for terminal, done, truncated in ((False, False, False), (True, False, True), (True, True, False)):
                    values = await factory(provider)
                    adapter, request, artifacts, _, transport = values[:5]
                    transport.response = StreamResponse(deepcopy(transport.response), b"", terminal, done, truncated=truncated)
                    result = await adapter.request(request)
                    self.assertEqual(result["status"], "failed")
                    self.assertFalse(result["response_complete"])
                    self.assertIsNone(result["continuation_ref"])
                    evidence = loads(await artifacts.read(result["response_ref"]))
                    self.assertEqual(await artifacts.read(evidence["transport"]["raw_ref"]), b"")
