"""Normal desktop HTTP selects parser tools and consumes original symbols.

The model HTTP transport is offline; bootstrap, authority, Gateway, Tree-sitter,
context replay, finalization and shutdown use their original implementation.
"""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from contracts import desktop_generation_v2, logical_observation_v2
from contracts.desktop_v1 import desktop_to_json
from contracts.validation import loads
from devflow.bootstrap import compose_desktop_execution, run_desktop
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.local_index_service import LocalIndexService
from devflow.application.common.artifacts import ArtifactRef
from devflow.tools.local_embeddings import LocalEmbeddings
from devflow.tools.symbol_index import TreeSitterSymbols
from tests.api.test_desktop import HEADER, startup
from tests.models.generic_fixtures import tool_response


@unittest.skipUnless(os.name == "nt", "Actual Windows desktop and workspace required")
class ParserDesktopSuccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_parser_task_replays_symbols_and_releases_original_desktop(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = b"def invoice_total(invoice):\n    return sum(invoice)\n"
        (workspace / "invoice.py").write_bytes(source)
        database = SqliteDatabase(data / "business.sqlite3")
        ready, listening, requests, closed, owners, parses = asyncio.Event(), {}, [], [], [], []

        def compose(*args, **kwargs):
            value = compose_desktop_execution(*args, **kwargs)
            owners.append(value.owner)
            return value

        parse = TreeSitterSymbols.parse

        async def observed_parse(parser, request, control):
            with database.snapshot() as reader:
                self.assertEqual(reader.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
            parses.append(request)
            return await parse(parser, request, control)

        def transport(spec):
            role = spec.document()["role"]

            def response(request):
                requests.append((role, request))
                if role == "actor" and len(requests) == 2:
                    return httpx.Response(200, json=tool_response("openai", name="parse_symbols", arguments={
                        "path": "invoice.py", "language": "python", "symbol_kinds": ["function"],
                        "max_symbols": 10}, call_id="original_parser_call"))
                if role == "planner":
                    payload = {"kind": "plan_proposal", "steps": [{"step_id": "inspect", "ordinal": 1,
                        "objective": "Identify the original function", "goal_ids": ["original_request"],
                        "depends_on": [], "required": True, "acceptance": [{"criterion_id": "request_addressed",
                            "kind": "semantic", "requirement_ref": "original_request"}],
                        "constraints": [], "capabilities": ["workspace_read"]}]}
                elif role == "actor":
                    payload = {"kind": "step_candidate", "rationale": "Original symbol result inspected",
                        "evidence_ids": []}
                else:
                    with database.snapshot() as reader:
                        candidate, = reader.execute("SELECT candidate_ref FROM role_candidates "
                            "WHERE kind='step_candidate'").fetchall()
                    payload = ({"kind": "accept_step", "rationale": "Original function identified",
                        "criterion_ids": ["request_addressed"], "evidence_ids": [candidate[0]]} if role == "evaluator" else
                        {"kind": "final_report", "report": "invoice.py defines invoice_total.",
                            "evidence_ids": [candidate[0]]})
                return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
                    "role": "assistant", "status": "completed", "content": [{"type": "output_text",
                        "text": json.dumps(payload)}]}], "usage": {"input_tokens": 13, "output_tokens": 7}})

            class Transport(httpx.MockTransport):
                async def aclose(self):
                    closed.append(role)
                    await super().aclose()

            return Transport(response)

        def announce(stream, value, *, protocol_version):
            listening.update(value)
            ready.set()

        with patch("devflow.bootstrap.write_listening_pipe", announce), patch(
                "devflow.bootstrap.compose_desktop_execution", compose), patch.object(
                TreeSitterSymbols, "parse", observed_parse), patch.object(
                LocalEmbeddings, "__init__", side_effect=AssertionError("No semantic model construction")), patch.object(
                LocalIndexService, "prepare_build", side_effect=AssertionError("No implicit index build")):
            boot = asyncio.create_task(run_desktop(data, desktop_to_json("StartupRequest", startup(
                required_capabilities=["desktop-profiles.v3", "desktop-generation.v2", "logical-observation.v2",
                    "local-index.v1"])), logical_tools_agent=True, http_transport_factory=transport))

            async def cleanup():
                if not boot.done():
                    boot.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(boot), 90)
                except asyncio.CancelledError:
                    pass

            self.addAsyncCleanup(cleanup)
            await asyncio.wait_for(ready.wait(), 30)

            async def exchange(method, path, body=None, expected=200):
                encoded = b"" if body is None else json.dumps(body).encode()
                reader, writer = await asyncio.open_connection(listening["host"], listening["port"])
                try:
                    writer.write((f"{method} {path} HTTP/1.1\r\nHost: {listening['host']}:{listening['port']}\r\n"
                        f"Authorization: {HEADER}\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(encoded)}\r\n\r\n").encode() + encoded)
                    await writer.drain()
                    raw = await asyncio.wait_for(reader.read(), 30)
                finally:
                    writer.close()
                    await writer.wait_closed()
                head, result = raw.split(b"\r\n\r\n", 1)
                self.assertEqual(int(head.split()[1]), expected, result)
                return loads(result)

            instance = {"instance_id": listening["instance_id"]}
            status = await exchange("POST", "/local-index/v1/status", instance)
            self.assertEqual((status["status"]["enabled"], status["status"]["model_ready"]), (False, False))
            registered = await exchange("POST", "/desktop-profiles/v3/register", instance | {
                "idempotency_key": "parser_config", "proposal": {"config_id": "parser", "expected_version": None,
                    "provider_id": "openai", "endpoint": "https://example.invalid/v1", "credential_ref": "opaque",
                    "model_id": "offline", "thinking": False, "streaming": False}})
            self.assertEqual(registered["record"]["tool_catalog"]["version"], 10)
            place = await exchange("POST", "/api/v2/workspaces", {"name": "Parser", "root": str(workspace)}, 201)
            session = await exchange("POST", "/api/v2/sessions", {"workspace_id": place["id"], "title": "Symbols"}, 201)
            prepared = await exchange("POST", "/desktop-generation/v2/prepare", instance | {
                "contract_version": "desktop-generation.v2", "session_id": session["id"],
                "idempotency_key": "parser_send", "confirmation_scope": "original_main_send",
                "request": {"contract_version": "logical-run.v1", "text": "Identify the function in invoice.py",
                    "execution_mode": "controlled_local", "model": {"provider_id": "openai",
                        "api_profile": "openai.responses.v1", "model_id": "offline", "configuration_ref": "parser"},
                    "execution_limits": {"mode": "loop_only.v1", "max_loops": 5}}})
            confirmation = instance | {"intent": prepared["intent"], "confirmation_id": "original_send",
                "secret": "offline-parser-secret"}
            started = await exchange("POST", "/desktop-generation/v2/confirm", confirmation)
            desktop_generation_v2.validate_generation("GenerationStatus", started)
            run_id = started["run"]["id"]
            owner = owners[0]
            driver = owner._handles[run_id].driver
            outcome = await asyncio.wait_for(driver.wait(), 1800)
            self.assertEqual((outcome.status, outcome.reason), ("succeeded", None), outcome)
            self.assertEqual([role for role, _ in requests], ["planner", "actor", "actor", "evaluator", "reporter"])
            self.assertEqual(len(parses), 1)
            snapshot = await exchange("GET", "/logical-observation/v2/runs/" + run_id)
            logical_observation_v2.encode_snapshot(snapshot)
            self.assertEqual((snapshot["run"]["status"], snapshot["run"]["validation_status"]), ("succeeded", "not_run"))
            with database.snapshot() as reader:
                call, = [dict(row) for row in reader.execute("SELECT * FROM tool_calls")]
                mapping, = [dict(row) for row in reader.execute("SELECT * FROM role_tool_mappings")]
                attempts = [dict(row) for row in reader.execute("SELECT * FROM model_attempts ORDER BY rowid")]
                self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM artifacts WHERE kind IN "
                    "('local_index_snapshot','local_index_manifest')").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
                self.assertEqual(reader.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 1)
                result = dict(reader.execute("SELECT * FROM messages WHERE usage_class='run_result'").fetchone())
                self.assertEqual(tuple(reader.execute("SELECT consumed_tokens,reserved_tokens,model_attempts "
                    "FROM budget_accounts").fetchone()), (100, 0, 5))
                durable = tuple(reader.iterdump())
            self.assertEqual((call["status"], call["adopted"], mapping["provider_call_id"]),
                ("succeeded", 1, "original_parser_call"))
            tool = loads(call["request"])["tool"]
            profile = owner.runs.runtime_profile(run_id).document()
            self.assertEqual(profile["tool_catalog"]["catalog_id"], "devflow_native_agent")
            self.assertEqual(profile["tool_catalog"]["version"], 10)
            selected, = [entry for entry in profile["actor_tools"] if entry["provider_name"] == "parse_symbols"]
            self.assertEqual(tool, selected["tool"])
            self.assertEqual((tool["tool_id"], tool["version"]), ("native.parse_symbols", 8))
            record = owner.tools.result(driver.identity, call["id"])
            original = loads(owner.store.read_internal(ArtifactRef(**record.result["data_ref"]), run_id=run_id))
            self.assertEqual(original["data"]["sha256"], sha256(source).hexdigest())
            self.assertEqual([symbol["name"] for symbol in original["data"]["symbols"]], ["invoice_total"])
            self.assertTrue(original["data"]["complete"])
            body = loads(requests[2][1].content)
            replay, = [part for part in body["input"] if part.get("type") == "function_call_output"]
            self.assertEqual(replay["call_id"], mapping["provider_call_id"])
            history = loads(loads(replay["output"])["content"])
            self.assertEqual(history["facts"]["data"], original)
            self.assertEqual(history["facts"]["result"], record.result)
            self.assertEqual(history["facts"]["coverage"], "complete_result_data")
            self.assertTrue(all(row["status"] == "completed" and row["local_retirement_ref"] for row in attempts))
            self.assertEqual((workspace / "invoice.py").read_bytes(), source)
            report = owner.store.read_projection(result["content_ref"], run_id=run_id)
            self.assertEqual(report, b"invoice.py defines invoice_total.")
            self.assertEqual(result["content_hash"], sha256(report).hexdigest())
            self.assertEqual(await exchange("POST", "/local-index/v1/status", instance), status)
            refused = await exchange("POST", "/desktop-generation/v2/confirm", confirmation, expected=409)
            self.assertEqual(refused, {"error_code": "GENERATION_ALREADY_RECEIVED"})
            repeated = await exchange("POST", "/desktop-generation/v2/resolve",
                instance | {"intent": prepared["intent"]})
            self.assertEqual(repeated["run"]["id"], run_id)
            self.assertEqual(await driver.wait(), outcome)
            with database.snapshot() as reader:
                self.assertEqual(tuple(reader.iterdump()), durable)
            stopped = await exchange("POST", "/desktop/v1/shutdown", {
                "protocol_version": 1, "request_id": "parser_shutdown", "action": "cancel_and_exit"})
            async with asyncio.timeout(90):
                while not stopped["safe_to_exit"]:
                    await asyncio.sleep(0.05)
                    stopped = await exchange("GET", "/desktop/v1/shutdown")
            self.assertTrue(stopped["evidence_refs"])
            self.assertIsNone(await asyncio.wait_for(asyncio.shield(boot), 90))
        with DataDirectoryLease(data):
            async with open_checkpoint_store(data / "checkpoints.sqlite3"):
                pass
        self.assertEqual(closed, [role for role, _ in requests])
        self.assertEqual(len(requests), 5)


if __name__ == "__main__":
    unittest.main()
