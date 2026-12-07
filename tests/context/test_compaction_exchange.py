"""Original compaction exchange checks, with offline installed ChatModel I/O."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from enum import IntEnum
from hashlib import sha256
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_exchange import CompactionExchangeError, parse_compaction_exchange
from devflow.context.compaction_input import parse_compaction_input, prepare_compaction_data
from devflow.context.compaction_response import parse_compaction_response
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION, create_attempt_provider
from tests.context import test_compaction_facts as facts_support
from tests.context.test_compaction_input import fixture as input_fixture, with_input
from tests.context.test_compaction_response import fixture as response_fixture, reference
from tests.context.test_compaction_summary import rehash
from tests.context.test_meter_v2 import exposure, meter
from tests.models import generic_fixtures
from tests.models.provider_fixtures import wrapper
from tests.models.streaming_fixtures import WireStream, event
from tests.models.test_owned_graph_stop import CountedTransport


def fixture(protocol="model-attempt.v1"):
    arguments = input_fixture(protocol)
    response = response_fixture(protocol)
    return {**arguments, "result": response["result"], "response_bytes": response["response_bytes"]}


class CompactionExchangeTests(unittest.TestCase):
    def reject(self, arguments):
        with self.assertRaises(CompactionExchangeError) as caught:
            parse_compaction_exchange(**arguments)
        self.assertEqual(caught.exception.code, "COMPACTION_EXCHANGE_INVALID")
        self.assertEqual(str(caught.exception), "Compaction model exchange rejected")

    def test_explicit_original_exchange_reuses_both_parsers_without_mutating_sources(self):
        for protocol in ("model.v2", "model-attempt.v1"):
            arguments = fixture(protocol)
            before = deepcopy(arguments)
            parsed = parse_compaction_exchange(**arguments)
            common = {key: arguments[key] for key in ("protocol", "request", "material", "facts")}
            self.assertEqual(parsed.input, parse_compaction_input(**common, input_bytes=arguments["input_bytes"]))
            self.assertEqual(parsed.response, parse_compaction_response(**common,
                result=arguments["result"], response_bytes=arguments["response_bytes"]))
            self.assertEqual(parsed.input.request_sha256, parsed.response.request_sha256)
            self.assertEqual(parsed.input.data.material_sha256, parsed.response.summary.summary.material_sha256)
            binding = {"format": "devflow.compaction-exchange.candidate.v1",
                       "input_sha256": parsed.input.sha256, "response_sha256": parsed.response.sha256}
            self.assertEqual(parsed.sha256, sha256(canonical_bytes(binding)).hexdigest())
            self.assertEqual(arguments, before)
            self.assertEqual(parsed, parse_compaction_exchange(**deepcopy(arguments)))
            with self.assertRaises(FrozenInstanceError):
                parsed.sha256 = "f" * 64
            for name in ("accepted", "adopted", "ready", "permission", "retired", "selection_verified"):
                self.assertFalse(hasattr(parsed, name))

    def test_equal_request_with_different_valid_output_material_is_refused(self):
        arguments = fixture()
        original = parse_compaction_exchange(**arguments)
        material = arguments["material"]
        changed = rehash(replace(material,
            source_guard=replace(material.source_guard, manifest_sha256="f" * 64)))
        response = {key: value for key, value in arguments.items() if key != "input_bytes"}
        unrelated = parse_compaction_response(**{**response, "material": changed})
        self.assertEqual(unrelated.request_sha256, original.input.request_sha256)
        self.assertNotEqual(unrelated.summary.summary.material_sha256, original.input.data.material_sha256)
        self.reject({**arguments, "material": changed})
        self.reject({**arguments, "facts": tuple(reversed(arguments["facts"]))})

    def test_actual_raw_rebinding_changes_exchange_while_old_refs_are_rejected(self):
        arguments = fixture()
        original = parse_compaction_exchange(**arguments)
        self.reject({**arguments, "input_bytes": arguments["input_bytes"] + b" "})
        self.reject({**arguments, "response_bytes": arguments["response_bytes"] + b" "})
        changed = with_input(arguments, arguments["input_bytes"] + b" ")
        changed["response_bytes"] += b" "
        changed["result"]["response_ref"] = reference(changed["response_bytes"])
        parsed = parse_compaction_exchange(**changed)
        self.assertEqual(parsed.input.data, original.input.data)
        self.assertEqual(parsed.response.summary, original.response.summary)
        self.assertNotEqual(parsed.input.input_ref, original.input.input_ref)
        self.assertNotEqual(parsed.response.response_ref, original.response.response_ref)
        self.assertNotEqual(parsed.sha256, original.sha256)

    def test_complete_text_cannot_override_failed_result_or_wrong_original_attempt(self):
        original = fixture()
        for mutate in (
            lambda value: value["request"].update(attempt_id="other_attempt"),
            lambda value: value["request"]["step"].update(model_step_id="other_step"),
            lambda value: value["result"].update(attempt_no=102),
            lambda value: value["result"].update(response_complete=False),
            lambda value: value["result"].update(status="failed", response_complete=False,
                finish_reason="error", error_code="MODEL_STREAM_INCOMPLETE"),
        ):
            changed = deepcopy(original)
            mutate(changed)
            self.reject(changed)
        output = loads(original["response_bytes"])
        output["message"]["message"]["content"] = '{"goals":[],"goals":[]}'
        content = canonical_bytes(output)
        self.reject({**original, "response_bytes": content,
            "result": {**original["result"], "response_ref": reference(content)}})

    def test_loaded_exchange_does_no_io_and_errors_never_echo_content(self):
        arguments = fixture()
        with patch("builtins.open", side_effect=AssertionError("file access")), \
                patch("socket.socket.connect", side_effect=AssertionError("network access")):
            parsed = parse_compaction_exchange(**arguments)
            for key, value in (("request", {"secret": "DO_NOT_ECHO"}), ("result", None),
                               ("input_bytes", b"secret"), ("response_bytes", b"secret"),
                               ("material", None), ("facts", []), ("protocol", "guess")):
                self.reject({**arguments, key: value})
        self.assertEqual(parsed.response.summary.facts, arguments["facts"])

    def test_request_types_are_validated_before_detaching_original_json(self):
        class Number(IntEnum):
            OLD_ATTEMPT = 100
            NEW_ATTEMPT = 101

        class Text(str):
            pass

        for protocol, number in (("model.v2", Number.OLD_ATTEMPT), ("model-attempt.v1", Number.NEW_ATTEMPT)):
            original = fixture(protocol)
            for mutate in (
                lambda value: value["request"].update(attempt_no=number),
                lambda value: value["request"].update(attempt_id=Text("attempt_1")),
                lambda value: value["request"]["step"].update(role=Text("compactor")),
            ):
                changed = deepcopy(original)
                mutate(changed)
                self.reject(changed)
            self.reject({**original, "protocol": Text(protocol)})


def response(provider, text):
    if provider == "openai":
        return {"id": "response_summary", "object": "response", "created_at": 1796400000,
                "model": "configured-model", "status": "completed", "output": [
                    {"id": "summary_message", "type": "message", "role": "assistant", "status": "completed",
                     "content": [{"type": "output_text", "text": text, "annotations": []}]}],
                "usage": {"input_tokens": 13, "output_tokens": 7}}
    return {"id": "response_summary", "object": "chat.completion", "created": 1796400000,
            "model": "configured-model", "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": text, "reasoning_content": "opaque-summary-reasoning"}}],
            "usage": {"prompt_tokens": 13, "completion_tokens": 7}}


def frames(text, *, complete):
    original = response("deepseek", text)
    base = {key: original[key] for key in ("id", "model", "created")}
    base["object"] = "chat.completion.chunk"

    def chunk(delta, finish=None):
        return event({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], "usage": None})

    values = [chunk({"role": "assistant", "content": "", "reasoning_content": "opaque-summary-reasoning"}),
              chunk({"content": text[:5]}), chunk({"content": text[5:]})]
    if complete:
        values.extend([chunk({}, "stop"), event({**base, "choices": [], "usage": original["usage"]}), event("[DONE]")])
    return values


class CompactionChatModelTests(unittest.IsolatedAsyncioTestCase):
    async def exchange(self, provider, *, streaming=False, complete=True,
                       instruction=b"Fixture compaction instruction"):
        factual = facts_support.fixture(partial=True)
        data = prepare_compaction_data(**{key: factual[key] for key in ("material", "context", "facts")})
        original_profile = generic_fixtures.profile
        with patch.object(generic_fixtures, "profile", lambda name: {
            **original_profile(name), "adapter_version": ADAPTER_VERSION,
        }):
            unused, request, artifacts, credentials, _, catalog = (
                await generic_fixtures.make_generic_provider(provider, role="compactor")
            )
        await unused.aclose()
        request.update(contract_version="model-attempt.v1", attempt_no=101)
        bundle = loads(await artifacts.read(request["step"]["input_ref"]))
        bundle["context"] = request["step"]["context"] = deepcopy(factual["context"])
        bundle["messages"] = [wrapper("system", content=instruction.decode()),
                              wrapper(content=data.content.decode())]
        input_bytes = canonical_bytes(bundle)
        input_ref = await artifacts.write(input_bytes, classification="restricted_raw")
        request["step"].update(input_ref=input_ref, input_hash=input_ref["sha256"])
        before = deepcopy(request)
        seen = []
        text = factual["body"].decode()
        wire = WireStream(frames(text, complete=complete)) if streaming else None

        def handler(http_request):
            seen.append(http_request)
            if wire is not None:
                return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)
            return httpx.Response(200, json=response(provider, text))

        transport = CountedTransport(handler)
        adapter = create_attempt_provider(unused._binding, artifacts=artifacts, credentials=credentials,
            tool_artifacts=catalog.artifacts.objects, http_transport=transport, streaming=streaming)
        self.addAsyncCleanup(adapter.aclose)
        counter = meter(adapter, request, artifacts, streaming=streaming)
        self.assertIs(counter._projector, adapter)
        measured = counter.measure(bundle, exposure(request, catalog))
        self.assertEqual((seen, credentials.bindings), ([], []))
        result = await adapter.request(request)
        await adapter.aclose()
        self.assertEqual(request, before)
        self.assertEqual((len(seen), len(credentials.bindings), transport.close_count), (1, 1, 1))
        self.assertEqual(measured.request_bytes, len(seen[0].content))
        self.assertEqual(measured.quality, "estimated")
        sent = loads(seen[0].content)
        history = sent["input" if provider == "openai" else "messages"]
        systems = [value for value in history if value["role"] == "system"]
        self.assertEqual(len(systems), 1)
        self.assertEqual(systems[0]["content"].encode(), instruction)
        users = [value for value in history if value["role"] == "user"]
        self.assertEqual(len(users), 1)
        self.assertEqual(users[0]["content"].encode(), data.content)
        self.assertFalse(sent.get("tools"))
        self.assertNotIn("opaque-summary-reasoning", users[0]["content"])
        response_bytes = await artifacts.read(result["response_ref"])
        arguments = dict(protocol="model-attempt.v1", request=request, result=result,
            input_bytes=input_bytes, response_bytes=response_bytes, material=factual["material"], facts=factual["facts"])
        if not complete:
            self.assertEqual((result["status"], result["error_code"]), ("failed", "MODEL_STREAM_INCOMPLETE"))
            self.assertFalse(result["response_complete"])
            self.assertIsNone(result["continuation_ref"])
            partial = loads(response_bytes)
            self.assertEqual(await artifacts.read(partial["transport"]["raw_ref"]), b"".join(wire.frames))
            self.assertTrue(wire.closed)
            with self.assertRaises(CompactionExchangeError):
                parse_compaction_exchange(**arguments)
            self.assertEqual((len(seen), transport.close_count), (1, 1))
            return
        self.assertEqual((result["status"], result["attempt_no"]), ("completed", 101), result)
        self.assertEqual((result["usage"]["input_tokens"], result["usage"]["output_tokens"]), (13, 7))
        raw_before = deepcopy(artifacts.contents)
        with patch.object(artifacts, "read", AsyncMock(side_effect=AssertionError("parser read"))), \
                patch.object(artifacts, "write", AsyncMock(side_effect=AssertionError("parser write"))), \
                patch.object(credentials, "resolve", AsyncMock(side_effect=AssertionError("parser credential"))), \
                patch.object(adapter._transport, "send", AsyncMock(side_effect=AssertionError("parser send"))):
            parsed = parse_compaction_exchange(**arguments)
            self.assertEqual(parsed, parse_compaction_exchange(**deepcopy(arguments)))
            for operation in (artifacts.read, artifacts.write, credentials.resolve, adapter._transport.send):
                operation.assert_not_called()
        self.assertEqual(artifacts.contents, raw_before)
        self.assertEqual(parsed.input.data, data)
        self.assertEqual(parsed.response.summary.facts, factual["facts"])
        self.assertEqual(parsed.input.input_ref.sha256, sha256(input_bytes).hexdigest())
        self.assertEqual(parsed.response.response_ref.sha256, sha256(response_bytes).hexdigest())
        self.assertEqual(loads(response_bytes)["contract_version"], "model.v2")
        continuation = result["continuation_ref"]
        self.assertEqual(continuation["contract_version"], "model.v2")
        original = loads(await artifacts.read(continuation["artifact"]))
        self.assertEqual(original["source"]["source_attempt_id"], request["attempt_id"])
        if wire is not None:
            self.assertTrue(wire.closed)
        self.assertEqual((len(seen), transport.close_count), (1, 1))
        return arguments

    async def test_openai_original_input_meter_and_complete_output(self):
        await self.exchange("openai")

    async def test_deepseek_stream_original_input_meter_and_complete_output(self):
        await self.exchange("deepseek", streaming=True)

    async def test_complete_summary_text_in_incomplete_stream_is_not_a_valid_exchange(self):
        await self.exchange("deepseek", streaming=True, complete=False)


if __name__ == "__main__":
    unittest.main()
