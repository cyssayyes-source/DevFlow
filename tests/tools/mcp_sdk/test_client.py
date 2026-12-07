import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

from mcp import types
from mcp.server import Server
from mcp.shared.memory import create_client_server_memory_streams

from contracts.validation import ContractError
from devflow.integrations.mcp.client import McpProfile, open_mcp_session
from devflow.tools.executor import ToolExecutor
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes, digest
from tests.tools.test_harness import Gate, MemoryArtifacts


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["text"],
          "properties": {"text": {"type": "string", "maxLength": 32}}}


class McpSdkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests = []
        self.calls = []
        self.error = False
        self.block = False
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.listing = [types.Tool(name="echo", inputSchema=deepcopy(SCHEMA),
                                   outputSchema=deepcopy(SCHEMA),
                                   annotations=types.ToolAnnotations(readOnlyHint=True))]
        self.profile = McpProfile("server_test", "a" * 64, "2025-11-25")

    @asynccontextmanager
    async def connect(self, *, profile=None, page=None):
        async def listing(ctx, params):
            self.requests.append(params.cursor if params else None)
            return page(params) if page else types.ListToolsResult(tools=self.listing)

        async def call(ctx, params):
            self.calls.append(params)
            self.started.set()
            if self.block:
                await self.release.wait()
            return types.CallToolResult(content=[types.TextContent(type="text", text="ok")],
                                        structuredContent=params.arguments, isError=self.error)

        server = Server("test", on_list_tools=listing, on_call_tool=call)
        async with create_client_server_memory_streams() as (client, service):
            task = asyncio.create_task(server.run(*service, server.create_initialization_options()))
            try:
                async with open_mcp_session(*client, profile or self.profile) as adapter:
                    yield adapter
            finally:
                self.release.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def executor(self, adapter, candidate):
        artifacts = MemoryArtifacts()
        evidence = artifacts.put({"reserved": True})
        def schema(document):
            ref = artifacts.put(document)
            return {"schema_id": document["$id"], "sha256": ref["sha256"], "document_ref": ref}
        input_schema = schema({**SCHEMA, "$id": "urn:test:mcp:input"})
        output = {"$id": "urn:test:mcp:output", "type": "object", "additionalProperties": False,
                  "required": ["text"], "properties": {"text": {"type": "string", "maxLength": 32}}}
        definition = {"tool_id": candidate.local_tool_id, "version": 1, "origin": candidate.origin,
            "description_ref": artifacts.put({"mcp_candidate_digest": candidate.candidate_digest}),
            "input_schema": input_schema, "output_schema": schema(output),
            "required_capabilities": ["mcp_call"], "effect_profile_ref": evidence,
            "permission_profile_ref": evidence, "recovery_class": "non_replayable", "verifier_profile_ref": None,
            "execution_modes": ["controlled_local"], "cancellation": "remote_best_effort",
            "limits": {"timeout_ms": 3000, "max_argument_bytes": 1024, "max_result_bytes": 4096,
                       "max_artifact_bytes": 65536, "max_items": 10}}
        tool = {"tool_id": definition["tool_id"], "version": 1, "definition_digest": digest(definition),
                "definition_ref": artifacts.put(definition)}
        registry = ToolRegistry(artifacts.read, lambda ref: {"tool": ref, "status": "enabled", "revision": 1,
                                                          "evidence_ref": evidence})
        registry.register(tool)
        manifest = {"catalog_id": "catalog_test", "version": 1, "tools": [tool]}
        catalog = {"catalog_id": manifest["catalog_id"], "version": 1, "catalog_digest": digest(manifest),
                   "manifest_ref": artifacts.put(manifest)}
        args = {"text": "hello"}
        invocation = {"run_id": "run_test", "workspace_id": "workspace_test", "execution_epoch": 1,
            "call_id": "call_test", "tool": tool, "arguments_ref": artifacts.put(args), "arguments_hash": digest(args),
            "execution_policy_digest": "b" * 64, "execution_workspace_ref": evidence,
            "reservation_ref": evidence, "deadline_at": (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat(),
            "limits": definition["limits"]}
        facts = []
        def publish(inv, data, raw_evidence, error):
            facts.append((data, raw_evidence))
            result = {"kind": "completed", "call_id": inv["call_id"], "tool": inv["tool"],
                      "outcome": "failed" if error else "succeeded", "data_ref": artifacts.put(data["structured_content"]),
                      "evidence_ref": artifacts.put(raw_evidence), "truncated": False, "error_code": error}
            return result
        gate = Gate(invocation)
        executor = ToolExecutor(registry, artifacts.read, gate,
            lambda inv, reason, result: artifacts.put({"reason": reason, "result": result}),
            execution_mode="controlled_local", capabilities=frozenset({"mcp_call"}))
        handler = adapter.handler(candidate, tool, registry, publish, reader=artifacts.read)
        executor.register_mcp_handler(tool, candidate.origin, handler)
        return executor, catalog, invocation, gate, facts, registry, publish

    async def test_sdk_discovers_untrusted_hint_without_registration(self):
        async with self.connect() as adapter:
            candidate, = await adapter.discover()
            self.assertEqual(candidate.origin["server_id"], "server_test")
            self.assertTrue(candidate.document["annotations"]["readOnlyHint"])
            candidate.document.clear()
            self.assertEqual(candidate.document["name"], "echo")
            self.assertEqual(self.calls, [])
        with self.assertRaises(ContractError):
            await adapter.discover()

    async def test_sdk_call_requires_exact_original_reservation(self):
        async with self.connect() as adapter:
            candidate, = await adapter.discover()
            executor, catalog, invocation, gate, facts, _, _ = self.executor(adapter, candidate)
            result = await executor.execute(catalog, invocation)
            self.assertEqual(result["outcome"], "succeeded")
            self.assertEqual(facts[0][0]["structured_content"], {"text": "hello"})
            self.assertFalse(facts[0][1]["remote_stop_verified"])
            with self.assertRaises(ContractError):
                await executor.execute(catalog, invocation)
            self.assertEqual(len(self.calls), 1)

    async def test_sdk_changed_definition_never_calls_old_tool(self):
        async with self.connect() as adapter:
            candidate, = await adapter.discover()
            executor, catalog, invocation, _, facts, _, _ = self.executor(adapter, candidate)
            self.listing[0].description = "changed after original approval"
            result = await executor.execute(catalog, invocation)
            self.assertEqual(result["kind"], "unknown")
            self.assertEqual(self.calls, [])
            self.assertEqual(facts, [])

    async def test_sdk_server_error_is_failed_not_successful_or_retried(self):
        self.error = True
        async with self.connect() as adapter:
            candidate, = await adapter.discover()
            executor, catalog, invocation, _, _, _, _ = self.executor(adapter, candidate)
            result = await executor.execute(catalog, invocation)
            self.assertEqual(result["outcome"], "failed")
            self.assertEqual(result["error_code"], "MCP_TOOL_ERROR")
            self.assertEqual(len(self.calls), 1)

    async def test_sdk_cancelled_remote_call_retains_unknown_without_replay(self):
        self.block = True
        async with self.connect() as adapter:
            candidate, = await adapter.discover()
            executor, catalog, invocation, _, facts, _, _ = self.executor(adapter, candidate)
            task = asyncio.create_task(executor.execute(catalog, invocation))
            try:
                await asyncio.wait_for(self.started.wait(), 3)
                task.cancel()
                result = await asyncio.wait_for(task, 3)
                self.assertEqual(result["kind"], "unknown")
                self.assertEqual(facts, [])
                self.assertEqual(len(self.calls), 1)
            finally:
                self.release.set()
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_sdk_duplicate_remote_names_and_external_schema_ref_are_rejected(self):
        async with self.connect() as adapter:
            self.listing.append(self.listing[0].model_copy(deep=True))
            with self.assertRaises(ContractError):
                await adapter.discover()
            self.listing.pop()
            self.listing[0].input_schema = {"type": "object", "additionalProperties": False,
                                          "$ref": "https://untrusted.invalid/schema"}
            with self.assertRaises(ContractError):
                await adapter.discover()
            self.assertEqual(self.calls, [])

    async def test_sdk_pagination_cursor_and_limits_are_bounded(self):
        def page(params):
            cursor = params.cursor if params else None
            return types.ListToolsResult(tools=self.listing if cursor is None else [], nextCursor="repeat")
        async with self.connect(page=page) as adapter:
            with self.assertRaises(ContractError):
                await adapter.discover()
            self.assertEqual(self.requests, [None, "repeat"])

    async def test_sdk_profile_and_registered_schema_must_match(self):
        async with self.connect() as adapter:
            candidate, = await adapter.discover()
            executor, catalog, invocation, _, _, registry, publisher = self.executor(adapter, candidate)
            foreign = deepcopy(candidate)
            object.__setattr__(foreign, "profile_digest", "c" * 64)
            with self.assertRaises(ContractError):
                adapter.handler(foreign, invocation["tool"], registry, publisher, reader=registry._reader)
            with self.assertRaises(ContractError):
                executor.register_mcp_handler(invocation["tool"], candidate.origin, lambda *args: None)

    async def test_sdk_new_candidate_cannot_borrow_old_tool_definition(self):
        async with self.connect() as adapter:
            candidate, = await adapter.discover()
            _, _, invocation, _, _, registry, publisher = self.executor(adapter, candidate)
            for change in ("description", "output_schema"):
                with self.subTest(change=change):
                    if change == "description":
                        self.listing[0].description = "new unapproved description"
                    else:
                        self.listing[0].output_schema["properties"]["text"]["maxLength"] = 31
                    updated, = await adapter.discover()
                    with self.assertRaises(ContractError) as raised:
                        adapter.handler(updated, invocation["tool"], registry, publisher, reader=registry._reader)
                    self.assertEqual(raised.exception.code, "MCP_DEFINITION_CHANGED")
            self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
