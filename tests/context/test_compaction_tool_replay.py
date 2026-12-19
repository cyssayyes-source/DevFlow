"""Whole native tool replay survives formal-history replacement with ChatDeepSeek.

The Run/history are explicit SQL fixture facts. Real source/Gateway/ToolCycle
services execute a Windows read; only the three model HTTP replies are offline.
There is no successor adoption, sending, Owner/profile or desktop activation.
"""

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.context.builder import canonical_bytes
from devflow.context.meter import ByteEstimatePolicy
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime import compaction_replacement as replacement
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.runtime.runs import RunService
from devflow.workspaces.models import WorkspaceRoot
from tests.context import test_compaction_exchange as exchange_support
from tests.context import test_compaction_replacement_composition as replay_support
from tests.models.generic_fixtures import tool_response
from tests.runtime.loop_limits_support import insert_loop_run
from tests.runtime import test_compaction_execution as execution_support
from tests.runtime import test_compaction_replacement as support


_REASONING = "Original DeepSeek reasoning for the exact native read call."


@unittest.skipUnless(os.name == "nt", "Replays a native Windows file read")
class CompactionToolReplayTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    streaming = True
    thinking = True
    history_padding = "Original unresolved historical detail. " * 240

    def setUp(self):
        self.setup_runtime()
        self.now = datetime.now(timezone.utc)
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.repo = Path(workspace.name)
        self.original_file = "first\r\nverified \u4e2d\u6587 second\r\n".encode()
        (self.repo / "hello.txt").write_bytes(self.original_file)
        def observe(path):
            return WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)

        observed = observe(self.repo)
        with self.db.transaction() as tx:
            # Replace unused generic seeds before creating any Run or source.
            tx.execute("DELETE FROM sessions WHERE id='third'")
            tx.execute("DELETE FROM workspaces WHERE id='two'")
            tx.execute("INSERT INTO workspaces VALUES(?,?,?,?,?)",
                       ("two", "native read", observed.canonical_root, observed.identity_key, self.now.isoformat()))
            tx.execute("INSERT INTO sessions VALUES(?,?,?,NULL,?)",
                       ("third", "two", "native replay", self.now.isoformat()))
            tx.commit()
        self.catalog_manager = NativeReadCatalog(self.db, self.store)
        installed = self.catalog_manager.install(created_at=self.now.isoformat())
        self.catalog, self.tool_bindings = installed.snapshot, installed.bindings
        self.actor_tools = (("read_note", installed.tools["read_file"]),)
        with self.db.transaction() as tx:
            for tool in installed.tools.values():
                self.catalog_manager.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.catalog["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        self.service = RunService(self.db, self.catalog_manager.metadata, observe_root=observe)
        self.binding = ProviderBinding("deepseek", 1, "deepseek", "deepseek.chat-completions.v1",
                                       "https://example.invalid/v1", "secret")
        self.configurations = SqliteProviderConfigurations(self.db)
        self.configurations.register(self.binding, expected_version=None)
        self.history_ids, self.history_bytes = [], []
        request = {"text": "Read the original hello.txt", "execution_mode": "controlled_local",
            "model": {"provider_id": "deepseek", "model_id": "offline", "api_profile": self.binding.api_profile},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                "deadline_seconds": 600, "max_graph_steps": 30}}
        for index, status in enumerate(("failed", "cancelled")):
            origin = self.create_template(request, "history_" + str(index))
            content = (status + ": original unresolved work\n" + self.history_padding).encode()
            raw = self.store.publish_raw(origin["id"], content)
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, raw, kind="fixture", created_at=self.now.isoformat())
                tx.commit()
            projection = self.store.publish_projection(origin["id"], content, projection_rule_version=1,
                                                        source_artifact_id=raw.reference.artifact_id)
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, projection, kind="message_projection", created_at=self.now.isoformat())
                tx.execute("UPDATE runs SET status=?,finished_at=? WHERE id=?", (status, self.now.isoformat(), origin["id"]))
                message = MessageRepository(self.db).create(tx, {
                    "id": "formal_" + str(index), "session_id": "third", "run_id": origin["id"],
                    "role": "assistant", "status": "final", "version": 1, "content_offset": len(content.decode()),
                    "created_at": self.now.isoformat(), "source_model_step_id": None, "source_attempt_id": None,
                    "source_input_entry_id": None, "based_input_seq": 0, "context_revision": 0,
                    "usage_class": "run_result", "superseded_reason": None,
                    "content_ref": projection.reference.artifact_id, "content_hash": sha256(content).hexdigest(),
                })
                tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message["id"], origin["id"]))
                tx.commit()
            self.history_ids.append(message["id"])
            self.history_bytes.append(content)
        request["source_message_ids"] = self.history_ids
        template = self.create_template(request, "template")
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=? WHERE id=?", (self.now.isoformat(), template["id"]))
            tx.commit()
        identifier = insert_loop_run(self.db, template["id"], max_loops=3, session_id="third",
            graph_version=self.graph_version, state_schema_version=self.state_schema_version)
        self.run = {"id": identifier, "workspace_id": "two"}
        with self.db.transaction() as tx:
            original = loads(tx.execute("SELECT input_snapshot FROM run_inputs WHERE run_id=?", (template["id"],)).fetchone()[0])
            message = MessageRepository(self.db).create(tx, dict(original["trigger_message"], id="loop_trigger", run_id=identifier))
            config_hash = tx.execute("SELECT config_hash FROM run_configurations WHERE run_id=?", (identifier,)).fetchone()[0]
            content = canonical_bytes(dict(original, run_id=identifier, trigger_message=message, config_hash=config_hash))
            tx.execute("INSERT INTO run_inputs VALUES(?,?,?,?,?)",
                (identifier, message["id"], canonical_bytes(self.history_ids).decode(), content.decode(), sha256(content).hexdigest()))
            tx.execute("INSERT INTO run_source_messages SELECT ?,ordinal,source_message_id,source_version "
                       "FROM run_source_messages WHERE run_id=?", (identifier, template["id"]))
            tx.commit()
        self.identity = self.scheduler.schedule(identifier)
        self.profile = {"provider_id": "deepseek", "model_id": "offline", "api_profile": self.binding.api_profile,
            "config_version": 1, "adapter_version": self.adapter_version, "capability_version": "text-only-v1"}
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile, thinking=True)
        self.capacity = CapacityPolicy(100000, 90000, 1000, 1000)
        self.policy = ByteEstimatePolicy(sha256(canonical_bytes(self.profile)).hexdigest(), "fixture-v1", 1, 1024, 32, 64)
        self.requests, self.transports, self.credential_reads = [], [], []
        self.resolver = PersistentCredentialResolver(self.configurations, secret_reader=self.secret)
        self.requirements = PlanRequirements(frozenset({"explain"}),
            (AcceptanceCriterion("coherent", "semantic", "original_request"),), frozenset(), frozenset(), 4)
        self.loop_policy = LoopPolicy("fixture", 1, 20, 3, 3, 3, 3, 3, 3)
        self.segment_count = 0
        self.rebuild_runtime()
        specs = []
        for role in ("planner", "actor", "evaluator", "reporter"):
            publication = self.sources.prepare_exposure(identifier, model_profile=self.profile, role=role,
                tools=self.actor_tools if role == "actor" else ())
            with self.db.transaction() as tx:
                exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
                tx.commit()
            specs.append(FrozenModelDispatchSpec.create(run_id=identifier, provider_binding=self.binding,
                model_binding=self.model, role=role, tool_catalog=self.catalog, tool_exposure_ref=asdict(exposure.reference),
                max_output_tokens=1000, timeout_seconds=10, streaming=True, capacity=self.capacity, estimate_policy=self.policy))
        self.runtime.configure(self.identity, requirements=self.requirements, loop_policy=self.loop_policy, dispatches=tuple(specs))

    def create_template(self, request, key):
        prepared = self.service.prepare("third", request, binding=self.binding, catalog=self.catalog,
            graph_version="runtime-fixture-v1", state_schema_version=1, capabilities=frozenset({"workspace_read"}))
        return self.service.create("third", request, idempotency_key=key, prepared=prepared)

    def rebuild_runtime(self):
        with patch.object(execution_support, "CompactionModelDispatch", replay_support._FixtureDispatch):
            super().rebuild_runtime()

    def response(self, spec, request):
        role = spec.document()["role"]
        self.requests.append((role, request))
        if role == "planner":
            payload = {"kind": "plan_proposal", "steps": [{
                "step_id": "explain", "ordinal": 1, "objective": "Read the original hello.txt",
                "goal_ids": ["explain"], "depends_on": [], "required": True,
                "acceptance": [asdict(item) for item in self.requirements.acceptance], "constraints": [], "capabilities": [],
            }]}
            response = exchange_support.response("deepseek", canonical_bytes(payload).decode())
        elif role == "actor":
            self.assertEqual(sum(name == "actor" for name, _ in self.requests), 1)
            response = tool_response("deepseek", name="read_note",
                arguments={"path": "hello.txt", "start_line": 1, "max_lines": 20}, call_id="original_native_call")
            response["choices"][0]["message"]["reasoning_content"] = _REASONING
            self.tool_message = deepcopy(response["choices"][0]["message"])
            # Streaming has no text delta; the original accumulator retains "".
            self.tool_message["content"] = ""
        else:
            self.assertEqual(role, "compactor")
            response = exchange_support.response("deepseek", self.summary_text)
        return self.wire_response(response)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(self.close_owner)
        boundaries = []
        for _ in range(35):
            await self.next_segment()
            snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
            outcome = snapshot.values.get("model_outcome")
            boundaries.append((self.position.next_nodes, snapshot.values.get("role"), outcome))
            if outcome is not None:
                self.assertEqual(outcome["kind"], "accepted", boundaries)
            with self.db.snapshot() as connection:
                count = connection.execute("SELECT count(*) FROM tool_group_results WHERE run_id='loop'").fetchone()[0]
            if self.position.next_nodes == ("compaction_route",) and count == 1:
                break
        else:
            self.fail(f"Tool replay did not reach the next actor preparation: {boundaries}")
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        with self.db.snapshot() as connection:
            actor = connection.execute("SELECT * FROM model_steps WHERE run_id='loop' AND role='actor'").fetchone()
            self.assertEqual(actor["status"], "completed")
            self.actor_step = actor["id"]
            physical = connection.execute("SELECT * FROM tool_calls WHERE run_id='loop'").fetchall()
            self.assertEqual(len(physical), 1)
            self.assertEqual((physical[0]["status"], physical[0]["adopted"]), ("succeeded", 1))
        self.group_replay = self.sources.replay.acquire(self.identity, self.actor_step, server_now=self.now)

    async def close_owner(self):
        self.coordinator.signal_stop(self.identity)
        self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=5))
        self.assertTrue(await self.coordinator.drain_cleanup())

    def attempt(self):
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT a.* FROM model_attempts a JOIN model_steps s ON s.id=a.model_step_id "
                                      "WHERE a.run_id='loop' AND s.role='compactor'").fetchall()
        self.assertEqual(len(rows), 1)
        return dict(rows[0])

    async def test_deepseek_native_group_and_reasoning_remain_whole_during_replacement(self):
        await self.prepare_ready()
        self.assertEqual((self.ready.request.original_request.role, self.ready.preparation.ordinal), ("actor", 3))
        original_rows = self.originals()
        original_rows.update(self.rows("model_replay_sources", "context_source_versions", "agent_context_snapshots",
                                       "agent_context_bindings", "messages", "run_source_messages"))
        tool_rows = self.rows("tool_calls", "tool_group_results", "role_tool_groups", "role_tool_mappings")
        checkpoints = await self.checkpoint_rows()
        group = loads(self.group_replay.messages)
        self.assertEqual([item["message"]["role"] for item in group], ["assistant", "tool"])
        continuation = group[0]["continuation_ref"]
        self.assertIsNotNone(continuation)
        self.assertEqual(group[1]["message"]["tool_call_id"], "original_native_call")
        self.assertIn("verified", group[1]["message"]["content"])
        self.assertIn("\u4e2d\u6587", group[1]["message"]["content"])
        calls, measure = [], replacement.measure_dispatch

        def measured(*args, **kwargs):
            value = measure(*args, **kwargs)
            provider = kwargs["provider"]
            replay = dict(kwargs["replay_artifacts"])
            calls.append((provider, replay, provider.project_history(args[1], artifacts=replay), value))
            return value

        with patch.object(replacement, "measure_dispatch", side_effect=measured):
            result = await self.replacement.evaluate(self.position)
        self.assertEqual(result.disposition, "useful")
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0][0], calls[1][0])
        self.assertEqual(calls[0][1], calls[1][1])
        self.assertEqual((calls[0][3], calls[1][3]),
                         (result.original_measurement, result.replacement_measurement))
        self.assertIn(continuation["artifact"]["artifact_id"], calls[0][1])
        self.assertLess(result.replacement_measurement.input_tokens, result.original_measurement.input_tokens)
        self.assertLess(result.replacement_measurement.request_bytes, result.original_measurement.request_bytes)
        original = loads(self.store.read_internal(self.material.original.input_ref, run_id="loop"))
        candidate = loads(self.store.read_internal(result.input_ref, run_id="loop"))
        evaluation = loads(self.store.read_internal(result.evaluation_ref, run_id="loop"))
        start, end = evaluation["original_message_interval"]
        self.assertEqual(end - start, 2)
        self.assertEqual(candidate["messages"][:start], original["messages"][:start])
        self.assertEqual(candidate["messages"][start + 1:], original["messages"][end:])
        self.assertEqual({key: value for key, value in candidate.items() if key != "messages"},
                         {key: value for key, value in original.items() if key != "messages"})
        for bundle in (original, candidate):
            offset = bundle["messages"].index(group[0])
            self.assertEqual(bundle["messages"][offset:offset + 2], group)
            self.assertEqual(sum(item["message"]["role"] == "tool" for item in bundle["messages"]), 1)
        for _, _, projected, _ in calls:
            offset = next(index for index, item in enumerate(projected) if item.get("tool_calls"))
            self.assertEqual(projected[offset], self.tool_message)
            self.assertEqual(projected[offset + 1]["role"], "tool")
            self.assertEqual(projected[offset + 1]["tool_call_id"], "original_native_call")
            self.assertEqual(loads(projected[offset + 1]["content"]),
                             {"outcome": "succeeded", "content": group[1]["message"]["content"]})
        history = candidate["messages"][start]
        self.assertEqual(history["message"]["role"], "user")
        self.assertIsNone(history["continuation_ref"])
        self.assertNotIn(_REASONING, history["message"]["content"])
        self.assertEqual(self.rows(*original_rows), original_rows)
        self.assertEqual(self.rows(*tool_rows), tool_rows)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        stable = self.rows(*original_rows, *tool_rows, "artifacts", "command_receipts")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Replay published again")):
            self.assertEqual(await self.replacement.evaluate(self.position), result)
        self.assertEqual(self.rows(*stable), stable)

        read, refused = self.store.read_internal, []
        identifier = continuation["artifact"]["artifact_id"]

        def absent(reference, **kwargs):
            if reference.artifact_id == identifier:
                refused.append(identifier)
                raise AdmissionDenied("ORIGINAL_TOOL_CONTINUATION_UNAVAILABLE")
            return read(reference, **kwargs)

        with patch.object(self.store, "read_internal", side_effect=absent), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("Missing group was republished")):
            with self.assertRaisesRegex(AdmissionDenied, "ORIGINAL_TOOL_CONTINUATION_UNAVAILABLE"):
                await self.replacement.evaluate(self.position)
        self.assertTrue(refused)
        self.assertEqual(self.rows(*stable), stable)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual((self.repo / "hello.txt").read_bytes(), self.original_file)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "compactor"])
        self.assertEqual((len(self.credential_reads), [item.closes for item in self.transports]), (3, [1, 1, 1]))
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 3)
        with self.db.snapshot() as connection:
            attempts = connection.execute("SELECT charged_tokens,local_retirement_ref FROM model_attempts "
                                          "WHERE run_id='loop' ORDER BY rowid").fetchall()
            self.assertEqual([row["charged_tokens"] for row in attempts], [20, 20, 20])
            self.assertTrue(all(row["local_retirement_ref"] for row in attempts))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id='loop'").fetchone()[0], 1)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs WHERE id='loop'").fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_successors WHERE run_id='loop'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
