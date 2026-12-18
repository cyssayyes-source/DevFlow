"""T's candidate schemas through real ChatModels; no tool execution or admission."""

from copy import deepcopy
import unittest

import httpx

from contracts.validation import ContractError, loads
from devflow.infrastructure.models.langchain_provider import create_langchain_provider
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION
from devflow.infrastructure.models.tool_projection import FixedToolProjection
from devflow.application.models.ports import ModelBinding
from devflow.tools.directory_search import directory_search_schemas
from devflow.tools.grep import grep_schemas
from devflow.tools.index_queries import index_query_schema
from devflow.tools.managed_process import manage_process_input_schema
from devflow.tools.terminal_contracts import terminal_input_schema
from devflow.tools.text_write import text_write_schema
from devflow.tools.validation import canonical_bytes, digest
from tests.context.test_meter_v2 import exposure, meter
from tests.models.generic_fixtures import tool_response
from tests.models.provider_fixtures import Credentials, MemoryArtifacts, PROVIDERS, profile, wrapper
from tests.models.streaming_fixtures import WireStream, event
from tests.tools.test_harness import HarnessFixture


def candidates():
    """Only input schemas are real; definitions and business results are fixtures."""
    return (
        ("write_file", text_write_schema("write_file"), {
            "path": "src/new.py", "mode": "create", "content": "print('\u4e2d\u6587')\r\n",
            "before": {"exists": False, "sha256": None}, "encoding": "utf-8", "newline": "crlf"}),
        ("edit_file", text_write_schema("edit_file"), {
            "path": "src/old.py", "old_text": "old(\"value\")", "new_text": "new(\"value\")\n",
            "expected_sha256": "a" * 64, "expected_matches": 2}),
        ("list_directory", directory_search_schemas("list_directory")[0], {
            "path": "src", "max_depth": 2, "max_entries": 20, "cursor": "original-page"}),
        ("glob_search", directory_search_schemas("glob_search")[0], {
            "scope": "src", "patterns": ["**/*.py", "!**/test_*"], "max_depth": 4, "max_results": 10}),
        ("grep_search", grep_schemas()[0], {
            "scope": "src", "pattern": "def\\s+run", "mode": "regex", "case_sensitive": False,
            "context_lines": 2, "max_matches": 10, "timeout_seconds": 5, "max_output_bytes": 4096}),
        ("semantic_search", index_query_schema("semantic_search"), {
            "query": "\u539f\u59cb\u8bf7\u6c42 cleanup", "scope": "src", "top_k": 5,
            "index_revision": "original-index"}),
        ("get_symbols", index_query_schema("get_symbols"), {
            "path": "src/old.py", "language": "python", "symbol_kinds": ["class", "method"],
            "max_symbols": 50}),
        ("execute_shell", terminal_input_schema("execute_shell"), {
            "command": {"mode": "direct", "executable": "python.exe", "argv": ["-c", "print('ok')"]},
            "cwd": "src", "timeout_seconds": 5, "max_output_bytes": 4096}),
        ("git_status", terminal_input_schema("git_status"), {
            "paths": ["src/old.py"], "max_entries": 20, "max_output_bytes": 4096}),
        ("git_diff", terminal_input_schema("git_diff"), {
            "comparison": "index", "paths": ["src/old.py"], "max_output_bytes": 4096}),
        ("manage_process", manage_process_input_schema(), {
            "operation": "query", "resource_id": "original-resource", "cursor": "original-log",
            "max_entries": 10, "max_output_bytes": 4096}),
    )


class NamedToolMaterial(HarnessFixture):
    def __init__(self):
        super().__init__()
        self.selections = {}
        for selection in ("original", "current"):
            tools = {}
            for name, schema, _ in candidates():
                definition = deepcopy(self.definition)
                ref = self.artifacts.put(schema)
                definition.update(tool_id="native." + selection + "_" + name,
                    input_schema={"schema_id": schema["$id"], "sha256": ref["sha256"], "document_ref": ref})
                definition["limits"]["max_argument_bytes"] = 1_048_576
                tools[name] = self.registry.register(self.ref(definition))
            self.selections[selection] = tools
        manifest = {"catalog_id": "catalog_named", "version": 1,
                    "tools": [tool for tools in self.selections.values() for tool in tools.values()]}
        self.catalog = {"catalog_id": manifest["catalog_id"], "version": 1,
                        "catalog_digest": digest(manifest), "manifest_ref": self.artifacts.put(manifest)}

    def publish(self, model_profile, selection):
        projector = FixedToolProjection(model_profile, self.registry.schemas)
        self.named_tools, self.projected = deepcopy(self.selections[selection]), []
        entries = []
        for name, tool in self.named_tools.items():
            definition = self.registry.definition(tool)
            projected = projector.project("candidate_" + name, definition)
            self.projected.append(projected)
            entries.append({"provider_name": "candidate_" + name, "tool": tool,
                            "provider_schema_ref": self.artifacts.put(projected)})
        document = {"catalog": self.catalog, "role": "actor", "profile_digest": projector.profile_digest,
                    "entries": entries}
        ref = self.artifacts.put(document)
        return {"contract_version": "model.v2", "role": "actor", "tool_catalog": deepcopy(self.catalog),
                "tool_exposure_ref": ref, "tool_exposure_digest": ref["sha256"]}


def response(provider, selected):
    body = tool_response(provider)
    calls = []
    for name, _, arguments in selected:
        one = tool_response(provider, name="candidate_" + name, arguments=arguments, call_id="call_" + name)
        calls.extend(one["output"] if provider == "openai" else one["choices"][0]["message"]["tool_calls"])
    body.update(id="response_named", model="configured-model")
    if provider == "openai":
        body["output"] = calls
    else:
        body["choices"][0]["message"]["tool_calls"] = calls
    return body


def frames(provider, body):
    if provider == "openai":
        initial = {**body, "status": "in_progress", "output": []}
        initial.pop("usage")
        return [event({"type": "response.created", "sequence_number": 0, "response": initial}, "response.created"),
                event({"type": "response.completed", "sequence_number": 1, "response": body}, "response.completed")]

    def chunk(delta, finish=None):
        return {"id": body["id"], "model": body["model"], "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

    message = body["choices"][0]["message"]
    result = [event(chunk({"role": "assistant", "content": None,
                           "reasoning_content": message["reasoning_content"]}))]
    for index, call in enumerate(message["tool_calls"]):
        arguments = call["function"]["arguments"]
        split = len(arguments) // 2
        result.append(event(chunk({"tool_calls": [{**call, "index": index,
            "function": {"name": call["function"]["name"], "arguments": arguments[:split]}}]})))
        result.append(event(chunk({"tool_calls": [{"index": index,
                                                   "function": {"arguments": arguments[split:]}}]})))
    result.extend([event(chunk({}, "tool_calls")), event({"id": body["id"], "model": body["model"],
        "object": "chat.completion.chunk", "choices": [], "usage": body["usage"]}), event("[DONE]")])
    return result


class CountingHTTP(httpx.MockTransport):
    def __init__(self, body, provider, streaming):
        self.requests, self.wires, self.closes = [], [], 0

        def handler(request):
            self.requests.append(request)
            if streaming:
                wire = WireStream(frames(provider, body))
                self.wires.append(wire)
                return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)
            return httpx.Response(200, json=body)

        super().__init__(handler)

    async def aclose(self):
        self.closes += 1
        await super().aclose()


class NamedToolConsumptionTests(unittest.IsolatedAsyncioTestCase):
    async def setup_case(self, provider):
        material = NamedToolMaterial()
        binding = ModelBinding("https://provider.test/v1", "credential_fixture",
            {**profile(provider), "adapter_version": ADAPTER_VERSION}, thinking=provider == "deepseek")
        fields = material.publish(binding.profile, "original")
        context = {"run_id": "run_fixture", "workspace_id": "workspace_fixture", "execution_epoch": 1,
                   "context_revision": 0, "based_input_seq": 0}
        bundle = {**fields, "schema_version": 2, "context": context, "model_profile": binding.profile,
                  "messages": [wrapper()]}
        storage, credentials = MemoryArtifacts(), Credentials()
        ref = await storage.write(canonical_bytes(bundle), classification="restricted_raw")
        request = {"contract_version": "model.v2", "step": {**fields, "context": context,
            "model_step_id": "step_fixture", "expected_step_version": 1, "input_ref": ref,
            "input_hash": ref["sha256"], "model_profile": binding.profile,
            "max_output_tokens": 4096, "timeout_seconds": 60}, "attempt_id": "attempt_fixture",
            "attempt_no": 1, "execution_epoch": 1, "request_id": "request_fixture",
            "budget_reservation_id": "budget_fixture", "credential_ref": "credential_fixture"}
        return material, binding, bundle, request, storage, credentials

    async def send(self, case, body, streaming):
        material, binding, bundle, request, storage, credentials = case
        http = CountingHTTP(body, binding.profile["provider_id"], streaming)
        adapter = create_langchain_provider(binding, artifacts=storage, credentials=credentials,
            tool_artifacts=material.artifacts.objects, streaming=streaming, http_transport=http)
        try:
            measured = meter(adapter, request, storage, streaming=streaming).measure(bundle, exposure(request, material))
            result = await adapter.request(request)
            self.assertEqual(len(http.requests), 1)
            self.assertEqual(measured.request_bytes, len(http.requests[0].content))
            sent = loads(http.requests[0].content)
            self.assertEqual(sent["tools"], material.projected)
            return result, sent
        finally:
            await adapter.aclose()
            self.assertEqual(http.closes, 1)
            self.assertTrue(all(wire.closed for wire in http.wires))

    async def check_replay(self, provider, streaming):
        case = await self.setup_case(provider)
        material, binding, bundle, request, storage, credentials = case
        original_refs = deepcopy(material.named_tools)
        for projected, (_, schema, _) in zip(material.projected, candidates(), strict=True):
            expected = {key: value for key, value in schema.items() if key not in {"$id", "$schema"}}
            actual = projected["parameters"] if provider == "openai" else projected["function"]["parameters"]
            self.assertEqual(actual, expected)
        first_calls, later_calls = candidates()[:6], candidates()[6:]
        first_body = response(provider, first_calls)
        result, _ = await self.send(case, first_body, streaming)
        self.assertEqual(result["status"], "completed", result)
        original_output = await storage.read(result["response_ref"])
        output = loads(original_output)
        continuation = loads(await storage.read(output["message"]["continuation_ref"]["artifact"]))
        self.assertEqual(continuation["mapping"],
                         {"candidate_" + name: tool for name, tool in original_refs.items()})
        if streaming:
            self.assertEqual(await storage.read(continuation["transport"]["raw_ref"]),
                             b"".join(frames(provider, first_body)))
        calls = output["message"]["message"]["tool_calls"]
        self.assertEqual([item["invocation"] for item in calls],
                         [{"tool": original_refs[name], "arguments": args} for name, _, args in first_calls])
        self.assertEqual([item["provider_call_id"] for item in calls], ["call_" + name for name, _, _ in first_calls])
        self.assertEqual([item["provider_name"] for item in calls], ["candidate_" + name for name, _, _ in first_calls])

        # Both distinct ToolRefs belong to the fixed catalog; only the exposure changes.
        current = material.publish(binding.profile, "current")
        self.assertEqual(current["tool_catalog"], request["step"]["tool_catalog"])
        bundle.update(current)
        request["step"].update(current, model_step_id="step_next")
        request.update(attempt_id="attempt_next", request_id="request_next", budget_reservation_id="budget_next")
        bundle["messages"] += [output["message"]] + [wrapper("tool", content="Fixture result: " + name,
            tool_call_id="call_" + name, tool_outcome="succeeded") for name, _, _ in first_calls]
        ref = await storage.write(canonical_bytes(bundle), classification="restricted_raw")
        request["step"].update(input_ref=ref, input_hash=ref["sha256"])
        second, sent = await self.send(case, response(provider, later_calls), streaming)
        self.assertEqual(second["status"], "completed", second)
        new_output = loads(await storage.read(second["response_ref"]))
        self.assertEqual([item["invocation"] for item in new_output["message"]["message"]["tool_calls"]],
                         [{"tool": material.named_tools[name], "arguments": args} for name, _, args in later_calls])
        history = sent["input" if provider == "openai" else "messages"]
        if provider == "openai":
            self.assertEqual(history[1:7], first_body["output"])
            results = history[7:]
            self.assertEqual([item["call_id"] for item in results], ["call_" + name for name, _, _ in first_calls])
        else:
            self.assertEqual(history[1], continuation["response"]["choices"][0]["message"])
            for key in ("tool_calls", "reasoning_content"):
                self.assertEqual(history[1][key], first_body["choices"][0]["message"][key])
            results = history[2:]
            self.assertEqual([item["tool_call_id"] for item in results], ["call_" + name for name, _, _ in first_calls])
        self.assertEqual(len(results), 6)
        self.assertEqual(await storage.read(result["response_ref"]), original_output)
        self.assertEqual(len(credentials.bindings), 2)

        # A complete group needs the original exposure even when every current name still exists.
        original_exposure = output["message"]["continuation_ref"]["tool_exposure_ref"]
        material.artifacts.objects.pop(original_exposure["artifact_id"])
        http = CountingHTTP(response(provider, later_calls), provider, streaming)
        adapter = create_langchain_provider(binding, artifacts=storage, credentials=credentials,
            tool_artifacts=material.artifacts.objects, streaming=streaming, http_transport=http)
        try:
            with self.assertRaises(ContractError):
                await adapter.request(request)
            self.assertEqual(http.requests, [])
            self.assertEqual(len(credentials.bindings), 2)
        finally:
            await adapter.aclose()
        self.assertEqual(http.closes, 1)

    async def test_openai_nonstreaming_named_catalog_and_replay(self):
        await self.check_replay("openai", False)

    async def test_openai_streaming_named_catalog_and_replay(self):
        await self.check_replay("openai", True)

    async def test_deepseek_nonstreaming_named_catalog_and_replay(self):
        await self.check_replay("deepseek", False)

    async def test_deepseek_streaming_named_catalog_and_replay(self):
        await self.check_replay("deepseek", True)

    async def test_invalid_later_native_argument_rejects_whole_group(self):
        invalids = (
            (0, {**candidates()[0][2], "before": {"exists": False, "sha256": 3}}),
            (5, {**candidates()[5][2], "top_k": 101}),
            (6, {**candidates()[6][2], "symbol_kinds": ["namespace"]}),
            (7, {**candidates()[7][2], "command": {"mode": "direct", "elevate": True}}),
            (10, {**candidates()[10][2], "operation": "restart"}),
        )
        for provider in PROVIDERS:
            for index, arguments in invalids:
                with self.subTest(provider=provider, operation=candidates()[index][0]):
                    case = await self.setup_case(provider)
                    selected = candidates()[index]
                    body = response(provider, [candidates()[2], (selected[0], selected[1], arguments)])
                    result, _ = await self.send(case, body, False)
                    self.assertEqual(result["status"], "failed")
                    self.assertFalse(result["response_complete"])
                    self.assertIsNone(result["continuation_ref"])
                    evidence = loads(await case[4].read(result["response_ref"]))
                    self.assertNotIn("message", evidence)
                    self.assertEqual(evidence["response"], body)
                    self.assertEqual(len(case[5].bindings), 1)


if __name__ == "__main__":
    unittest.main()
