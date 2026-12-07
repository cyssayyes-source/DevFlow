"""Original logical Owner reads a Windows file and replays it to ChatDeepSeek.

Model HTTP is offline. Internal start is a trusted test capability, not a
public generation grant or an installed-desktop acceptance test.
"""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.conversations.service import ConversationService
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.models.attempt_documents import validate_attempt_output
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.models import ModelProtocol
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.credentials import ProviderBinding
from devflow.runtime.ports.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.runtime.ports.model import ModelBinding
from devflow.runtime.run_profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.service import WorkspaceRoot, WorkspaceService
from tests.integration import test_logical_execution_owner as support
from tests.models import test_execution_owner_read as native
from tests.runtime import test_attempt_dispatch as dispatch_support


setUpModule = dispatch_support.setUpModule


@unittest.skipUnless(os.name == "nt", "Original Windows BackendOwner and native workspace")
class DeepSeekLogicalReadSuccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.f = support.LogicalExecutionOwnerTests()
        f = self.f
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.provider_id, f.streaming, f.native_read = "deepseek", True, True

        def create_run(profile, key, session=None):
            # Tool execution excludes the control data directory and descendants.
            f.repo = Path(workspace.name)
            observe = lambda path: WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
            registered = WorkspaceService(f.db, observe_root=observe).create(name="Logical read", root=str(f.repo))
            f.session = ConversationService(f.db).create_session(
                workspace_id=registered["id"], title="Logical read success")["id"]
            f.legacy_profile = profile
            value = profile.document()
            f.binding = ProviderBinding("read_deepseek", 1, "deepseek",
                "deepseek.chat-completions.v1", "https://example.invalid/v1", "secret")
            SqliteProviderConfigurations(f.db).register(f.binding, expected_version=None)
            f.profile = {**value["model_binding"]["profile"], "provider_id": "deepseek",
                "api_profile": f.binding.api_profile, "adapter_version": ADAPTER_VERSION}
            value.pop("loop_policy")
            value.update(version=2, graph_version=LOGICAL_RUN_GRAPH_VERSION,
                state_schema_version=LOGICAL_RUN_STATE_VERSION,
                streaming=True, provider_binding=asdict(f.binding))
            value["model_binding"] = asdict(ModelBinding(f.binding.endpoint, f.binding.credential_ref, f.profile))
            value["estimate_policy"]["profile_sha256"] = sha256(canonical_bytes(f.profile)).hexdigest()
            f.profiled = FrozenRunProfile(canonical_bytes(value))
            self.fixture_contents = b"first\nverified second\n"
            (f.repo / "hello.txt").write_bytes(self.fixture_contents)
            f.creation = {"contract_version": "logical-run.v1", "text": "Read hello.txt and explain the requirement",
                "execution_mode": "controlled_local",
                "model": {name: f.profile[name] for name in ("provider_id", "model_id", "api_profile")}
                    | {"configuration_ref": f.binding.config_id},
                "execution_limits": {"mode": "loop_only.v1", "max_loops": 5}}
            return f.runs.create_profiled(session or f.session, f.creation, idempotency_key=key,
                profiles=TrustedRunProfiles((f.profiled,)))

        f.create_run = create_run
        await f.asyncSetUp()
        self.wires = []
        wire_response = f.wire_response

        def streamed(payload):
            reply = wire_response(payload)
            self.wires.append(reply.stream)
            return reply

        f.wire_response = streamed

    async def checkpoints(self):
        return tuple([await self.f.saver.conn.execute_fetchall(
            "SELECT * FROM " + table + " ORDER BY rowid") for table in ("checkpoints", "writes")])

    async def test_native_read_original_continuation_reaches_last_slot_formal_report(self):
        f = self.f
        self.assertEqual(f.catalog["version"], 8)
        tool_entry, = f.profiled.document()["actor_tools"]
        self.assertEqual((tool_entry["provider_name"], tool_entry["tool"]["version"]), ("read_note", 8))
        self.assertEqual(f.runs.runtime_profile(f.run["id"]).document(), f.profiled.document())
        with f.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
            self.assertEqual(tuple(reader.execute(
                "SELECT budget_limits,deadline_at FROM run_configurations WHERE run_id=?",
                (f.run["id"],)).fetchone()), (None, None))
        owner = f.build()
        f.assert_unstarted()
        self.assertIs(owner.models.protocol, ModelProtocol.ATTEMPT_V1)
        f.release_request.set()
        with patch.object(owner.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop gate")), \
                patch.object(owner.runtime, "persist_loop_update", side_effect=AssertionError("Legacy counters")), \
                patch.object(owner.runtime, "observation_progress", wraps=owner.runtime.observation_progress) as observed, \
                patch.object(owner.tools, "execute", wraps=owner.tools.execute) as executed:
            driver = owner.start(f.run["id"])
            loop, watcher = driver._task, driver.supervisor._task
            outcome = await asyncio.wait_for(driver.wait(), 1800)
        self.assertEqual((outcome.status, outcome.reason), ("succeeded", None), repr(outcome))
        self.assertIs(driver._task, loop)
        self.assertIs(driver.supervisor._task, watcher)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual([role for role, _ in f.requests], ["planner", "actor", "actor", "evaluator", "reporter"])
        self.assertEqual((len(f.http_requests), len(f.credential_reads), len(f.transports)), (5, 5, 5))
        self.assertEqual([transport.close_count for transport in f.transports], [1] * 5)
        self.assertEqual(len(self.wires), 5)
        self.assertTrue(all(wire.closed for wire in self.wires))
        native.ExecutionReadContract.assert_original_replay(f)

        steps, attempts = f.rows("model_steps"), f.rows("model_attempts")
        self.assertEqual((len(steps), len(attempts)), (5, 5))
        self.assertEqual({row["accepted_attempt_id"] for row in steps}, {row["id"] for row in attempts})
        for attempt in attempts:
            request, result = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(result, request=request)
            self.assertEqual((attempt["status"], attempt["attempt_no"]), ("completed", 1))
            self.assertTrue(attempt["local_retirement_ref"] and result["response_complete"])
            self.assertEqual(result["usage"]["measurement_quality"], "measured")

        call, = f.rows("tool_calls")
        mapping, = f.rows("role_tool_mappings")
        group, = f.rows("tool_group_results")
        self.assertEqual((call["status"], mapping["provider_call_id"]), ("succeeded", "original_native_call"))
        self.assertEqual((mapping["call_id"], mapping["attempt_id"]), (call["id"], attempts[1]["id"]))
        executed.assert_awaited_once()
        observed.assert_awaited_once_with(driver.identity, mapping["group_ref"], group["evidence_ref"])
        original_result = owner.tools.result(driver.identity, call["id"])
        self.assertTrue(original_result.adopted)
        data_ref = ArtifactRef(**original_result.result["data_ref"])
        data = loads(f.store.read_internal(data_ref, run_id=f.run["id"]))
        self.assertEqual(data["data"]["lines"], ["first", "verified second"])
        self.assertEqual((f.repo / "hello.txt").read_bytes(), self.fixture_contents)

        replay, = [row for row in f.rows("model_replay_sources") if row["group_ref"] is not None]
        self.assertEqual((replay["group_ref"], replay["result_ref"], replay["attempt_id"]),
            (mapping["group_ref"], group["evidence_ref"], mapping["attempt_id"]))
        original_request, original_response = loads(attempts[1]["request"]), loads(attempts[1]["result"])
        output = loads(f.store.read_internal(ArtifactRef(**original_response["response_ref"]), run_id=f.run["id"]))
        validate_attempt_output(output, request=original_request)
        continuation = original_response["continuation_ref"]
        self.assertEqual(output["message"]["continuation_ref"], continuation)
        original = loads(f.store.read_internal(ArtifactRef(**continuation["artifact"]), run_id=f.run["id"]))
        self.assertEqual(original["source"], {key: value for key, value in continuation.items() if key != "artifact"})
        transport = original["transport"]
        self.assertTrue(transport["terminal_seen"] and transport["done_seen"])
        self.assertFalse(transport["truncated"])
        self.assertIsNone(transport["error_code"])
        self.assertEqual(f.store.read_internal(ArtifactRef(**transport["raw_ref"]), run_id=f.run["id"]),
            b"".join(self.wires[1].frames))
        continued = loads(f.http_requests[2].content)
        assistant, = [message for message in continued["messages"] if message.get("tool_calls")]
        tool_message, = [message for message in continued["messages"] if message["role"] == "tool"]
        self.assertEqual(assistant, original["response"]["choices"][0]["message"])
        self.assertEqual(tool_message["tool_call_id"], mapping["provider_call_id"])
        tool_output = loads(tool_message["content"])
        self.assertEqual(tool_output["outcome"], "succeeded")
        history = loads(tool_output["content"])
        self.assertEqual((history["format"], history["call_id"], history["provider_call_id"], history["historical"]),
            ("devflow.tool-history.v1", call["id"], mapping["provider_call_id"], True))
        self.assertEqual(history["facts"]["result"], original_result.result)
        self.assertEqual(history["facts"]["data"], data)
        self.assertEqual(history["facts"]["coverage"], "complete_result_data")
        self.assertFalse(history["facts"]["referenced_bodies_included"])
        self.assertFalse(history["facts"]["truncated"])
        next_request = loads(attempts[2]["request"])
        bundle = loads(f.store.read_internal(ArtifactRef(**next_request["step"]["input_ref"]), run_id=f.run["id"]))
        replayed, = [wrapper for wrapper in bundle["messages"] if wrapper["message"].get("tool_calls")]
        self.assertEqual(replayed, output["message"])

        accounting = f.accounting()
        self.assertEqual((accounting["consumed"]["logical_steps"], accounting["consumed"]["model_attempts"],
            accounting["consumed"]["tokens"]), (5, 5, 100))
        self.assertEqual(accounting["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(f.rows("agent_loop_states"), [])
        self.assertEqual(f.rows("agent_loop_events"), [])
        self.assertTrue(all(row["status"] == "settled" for row in f.rows("graph_segments")))
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertEqual(len(f.rows("agent_completion_candidates")), 1)
        final = f.runs.get(f.run["id"])
        self.assertEqual((final["status"], final["validation_status"]), ("succeeded", "not_run"))
        message, = [row for row in f.rows("messages") if row["usage_class"] == "run_result"]
        self.assertEqual(message["id"], final["result_message_id"])
        content = f.store.read_projection(message["content_ref"], run_id=f.run["id"])
        self.assertEqual(content, b"Requirement explained.")
        self.assertEqual(message["content_hash"], sha256(content).hexdigest())
        event, = [loads(row["payload"]) for row in f.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual((event["status"], event["validation_status"]), ("succeeded", "not_run"))
        facts, checkpoints = f.durable(), await self.checkpoints()
        self.assertEqual(await driver.wait(), outcome)
        self.assertIs(owner.start(f.run["id"]), driver)
        self.assertEqual(owner.tools.result(driver.identity, call["id"]), original_result)
        self.assertEqual(f.durable(), facts)
        self.assertEqual(await self.checkpoints(), checkpoints)
        self.assertEqual((len(f.http_requests), len(f.credential_reads)), (5, 5))
        self.assertTrue(await owner.release_terminal(f.run["id"], timeout=30))
        self.assertEqual(f.durable(), facts)


if __name__ == "__main__":
    unittest.main()
