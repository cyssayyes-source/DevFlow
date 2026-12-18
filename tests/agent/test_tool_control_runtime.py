"""Candidate RunGraph over the real approval, mapped patch and pause services.

Only graph/profile selection and offline HTTP are fixture inputs. The runtime
owns source, mapping, approval, reservation, file journal and complete-group facts.
This is not installed generation or a production profile selection.
"""

import asyncio
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document
from devflow.agent.run_graph import compile_tool_control_run_graph
from devflow.conversations.service import ConversationService
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.human import HumanWaitService
from devflow.runtime.model_dispatch import GenericModelDispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.runtime.native_patch_catalog import NativePatchCatalog
from devflow.runtime.patches import PatchJournal
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import DrainEvidence
from devflow.agent.state.tool_control import TOOL_CONTROL_GRAPH_VERSION, TOOL_CONTROL_STATE_VERSION
from devflow.runtime.role_candidates import RoleCandidateService
from devflow.runtime.runs import RunService
from devflow.runtime.tool_cycle import ToolCallVerifier, ToolCycleService
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.models.generic_fixtures import tool_response
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class CandidateRunService(RunService):
    """Choose a new Run's candidate identity before its original creation."""

    def prepare(self, *args, **kwargs):
        return super().prepare(*args, **{**kwargs,
            "graph_version": TOOL_CONTROL_GRAPH_VERSION,
            "state_schema_version": TOOL_CONTROL_STATE_VERSION})


@unittest.skipUnless(os.name == "nt", "Uses the actual Windows workspace and patch journal")
class ToolControlRuntimeTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    native_read = True
    provider_id = "deepseek"

    def setUp(self):
        self.setup_agent()
        self.after_calls = []
        self.pause_on_after = False
        original = self.runtime.after_wait

        async def after_wait(*args):
            if self.pause_on_after:
                self.pause_on_after = False
                self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
                    idempotency_key="tool-control-pause", action="pause"))
            route = await original(*args)
            self.after_calls.append((args, route))
            return route

        self.runtime.after_wait = after_wait

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def setup_native_read(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        (self.repo / "note.txt").write_bytes(b"original\n")
        self.catalog_manager = NativePatchCatalog(self.db, self.store)
        installed = self.catalog_manager.install(created_at=self.now.isoformat())
        self.catalog, self.patch_binding = installed.snapshot, installed.binding
        self.tool_bindings = ()
        self.actor_tools = (("apply_edit", installed.tool),)
        with self.db.transaction() as tx:
            self.catalog_manager.metadata.set_availability(tx, installed.tool, expected_revision=1,
                status="enabled", evidence_ref=self.catalog["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        def observe(path):
            return WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="Candidate patch", root=str(self.repo))
        self.session_id = ConversationService(self.db).create_session(workspace_id=workspace["id"], title="Original approval")["id"]
        self.service = CandidateRunService(self.db, self.catalog_manager.metadata,
            observe_root=observe, patch_tools=(installed.tool,))
        self.capabilities = frozenset({"workspace_read", "workspace_write"})

    def rebuild_runtime(self):
        self.profile = {**self.profile, "adapter_version": ADAPTER_VERSION}
        self.model = replace(self.model, profile=self.profile)
        self.policy = replace(self.policy, profile_sha256=sha256(canonical_bytes(self.profile)).hexdigest())
        self.sources = AgentSourceService(self.scheduler, self.store,
            skill_sources=skill_registry(self.scheduler.database), catalog=self.catalog_manager.metadata)
        self.roles = RoleCandidateService(self.scheduler, self.store, context=self.sources.role_context,
            source_check=self.sources.source_check, question_source_check=self.sources.question_source_check)
        self.verifier = ToolCallVerifier(self.roles, self.sources.source_check)
        self.journal = PatchJournal(self.scheduler, self.service, self.catalog_manager.metadata,
            self.store, binding=self.patch_binding)
        self.tool_gateway = ReadOnlyToolGateway(self.scheduler, self.service, self.catalog_manager.metadata,
            self.store, bindings=(), patch=self.journal, call_check=self.verifier)
        self.human = HumanWaitService(self.scheduler, self.store, question_source_check=self.roles.question_check)
        self.display = ApprovalDisplayService(self.db, self.store, self.store,
            policy=ApprovalRedactionPolicy("tool-control-fixture-v1", 1))
        self.tools = ToolCycleService(self.scheduler, self.roles, self.tool_gateway, self.human,
            self.store, verifier=self.verifier, display=self.display, patch=self.journal)
        dispatch = GenericModelDispatch(self.sources, artifacts_factory=self.artifacts,
            credentials_factory=self.credentials, http_transport_factory=self.http_transport)
        self.gateway = ModelGateway(self.db, self.scheduler, self.store, dispatch.factory,
            protocol=ModelProtocol.GENERIC_V2, source_check=self.sources.source_check,
            tool_check=self.sources.tool_check, provider_check=dispatch.check, checkpoint_check=self.checkpoint_check)
        self.runtime = AgentRuntimeService(self.scheduler, self.store,
            sources=self.sources, gateway=self.gateway, tools=self.tools)
        self.owned_drivers = []

    async def drain_runtime(self):
        for owner in (self.coordinator, self.gateway, self.tool_gateway):
            owner.signal_stop(self.identity)
        graph = await self.coordinator.drain_for_termination(self.identity, timeout=10)
        model = await self.gateway.drain_run(self.identity, timeout=10)
        tools = await self.tool_gateway.drain_run(self.identity, timeout=10)
        cleanup = await self.coordinator.drain_cleanup()
        proofs = [await driver.stop_and_drain(timeout=10) for driver in self.owned_drivers]
        self.assertTrue(graph and model and tools and cleanup)
        self.assertTrue(all(proof.driver_stopped and proof.writers_stopped and proof.pending_writes == 0
                            for proof in proofs))

    def driver_factory(self, identity):
        self.driver = DurableGraphAdapter(compile_tool_control_run_graph(self.runtime, self.saver,
            max_tool_calls=1), self.saver, identity)
        if not self.owned_drivers:
            # Registered after the saver context so original owners drain first.
            self.addAsyncCleanup(self.drain_runtime)
        self.owned_drivers.append(self.driver)
        return self.driver

    def response(self, spec, request):
        if spec.document()["role"] != "actor":
            return super().response(spec, request)
        if any(role == "actor" for role, _ in self.requests):
            raise AssertionError("Original tool group must finish before another actor request")
        self.requests.append(("actor", request))
        arguments = {"operations": [{"path": "note.txt", "operation": "modify",
            "before": {"exists": True, "sha256": sha256(b"original\n").hexdigest()},
            "patch": "--- a/note.txt\n+++ b/note.txt\n@@ -1 +1 @@\n-original\n+updated\n"}]}
        return self.wire_response(tool_response(self.provider_id, name="apply_edit",
            arguments=arguments, call_id="original_patch_call"))

    def rows(self, table):
        with self.db.snapshot() as db:
            return [dict(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    async def checkpoint_rows(self):
        return {table: await self.saver.conn.execute_fetchall(f"SELECT * FROM {table} ORDER BY rowid")
                for table in ("checkpoints", "writes")}

    async def wait_and_pause(self):
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("Approval not consumed")):
            await self.open_graph()
            for _ in range(30):
                if self.position.waits:
                    break
                await self.next_segment()
            else:
                self.fail("Original mapped patch did not reach its Human interrupt")
            self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
            self.assertTrue(all(loads(row["request"])["model_profile"]["adapter_version"] == ADAPTER_VERSION
                                for row in self.rows("model_steps")))
            self.wait = self.position.waits[0]
            approval = self.human.get(self.identity, self.wait.binding)
            self.decision_request = {"decision": "approve", "approval_revision": self.wait.binding.revision,
                "expected_approval_version": approval["version"],
                "expected_run_version": self.service.get(self.run["id"])["version"]}
            self.decision_receipt = self.human.decide(self.identity, self.wait.binding,
                self.decision_request, idempotency_key="tool-control-approval")
            self.intent = self.human.pending_intent(self.identity, self.wait.binding)
            self.position = await self.coordinator.resume(self.position, self.segment(), self.intent)
            self.assertEqual(self.position.tasks[-1].node, "post_wait_boundary")
            self.pause_on_after = True
            await self.next_segment()
        self.assertEqual(self.position.tasks[-1].node, "recheck_after_wait")
        self.assertEqual(self.after_calls[0][1], "paused")
        self.assertEqual(self.after_calls[0][0][2].intent_id, self.intent.intent_id)
        self.original_approval = self.rows("approvals")
        self.original_intent = self.rows("human_resume_intents")
        self.original_mapping = self.rows("role_tool_mappings")
        self.original_attempts = self.rows("model_attempts")
        self.assertEqual(len(self.original_approval), 1)
        self.assertEqual(len(self.original_mapping), 1)
        self.assertEqual(len(self.original_attempts), 2)
        self.assertTrue(all(row["status"] == "completed" and row["local_retirement_ref"] is not None
                            for row in self.original_attempts))
        self.assertEqual({row["accepted_attempt_id"] for row in self.rows("model_steps")},
                         {row["id"] for row in self.original_attempts})
        self.assertEqual(self.original_approval[0]["settled"], 1)
        self.assertEqual(self.original_intent[0]["status"], "settled")
        self.assertEqual(self.original_approval[0]["confirmed_segment_id"], self.original_intent[0]["dispatch_segment_id"])
        resume = next(row for row in self.rows("graph_segments")
                      if row["id"] == self.original_intent[0]["dispatch_segment_id"])
        self.assertEqual((resume["operation"], resume["status"]), ("resume", "settled"))
        proof = decode_graph_document(resume["drain"].encode(), expected_type=DrainEvidence,
                                      expected_identity=self.identity)
        self.assertTrue(proof.driver_stopped and proof.writers_stopped)
        self.assertEqual(proof.pending_writes, 0)
        self.assertEqual(self.original_mapping[0]["provider_call_id"], "original_patch_call")
        self.group = await self.tools.load_tool_group(self.identity, self.original_mapping[0]["group_ref"])
        self.assertEqual(self.rows("tool_calls")[0]["status"], "planned")
        self.assertIsNone(self.rows("tool_calls")[0]["reservation_id"])
        self.assertEqual(self.rows("patch_authorizations"), [])
        self.pause = RunPauseService(self.scheduler, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway)
        receipt = await self.pause.confirm_pause(self.identity, expected_pause_generation=1)
        self.assertEqual(receipt["pause_status"], "paused")
        before = await self.checkpoint_rows()
        facts = await self.coordinator.inspect_stopped_boundary(self.position)
        self.assertEqual(facts.control_status, "not_control")
        self.assertEqual(await self.coordinator.inspect_stopped_boundary(self.position), facts)
        self.assertEqual(await self.checkpoint_rows(), before)
        self.assertEqual(len(self.after_calls), 1)
        with self.assertRaises(AdmissionDenied) as denied:
            await self.coordinator.advance(self.position, self.segment())
        self.assertEqual(denied.exception.code, "RUN_PAUSED")
        self.assertEqual(await self.checkpoint_rows(), before)
        self.assertEqual((self.repo / "note.txt").read_bytes(), b"original\n")
        return before

    def continue_run(self):
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1,
            idempotency_key="tool-control-continue", action="continue"))

    async def finish_group(self):
        for _ in range(10):
            await self.next_segment()
            if self.position.next_nodes == ("input_sync",):
                return
        self.fail("Original tool group did not return to input synchronization")

    def assert_original_facts(self):
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        self.assertEqual(self.rows("model_attempts"), self.original_attempts)
        self.assertEqual(self.rows("role_tool_mappings"), self.original_mapping)
        self.assertEqual(self.rows("human_resume_intents"), self.original_intent)
        self.assertEqual(self.rows("approvals"), self.original_approval)
        self.assertEqual(len(self.rows("workspace_claims")), 1)

    def assert_original_model_and_wait(self):
        self.assert_original_facts()
        self.assertEqual(self.human.decide(self.identity, self.wait.binding,
            self.decision_request, idempotency_key="tool-control-approval"), self.decision_receipt)

    async def test_continue_uses_original_approval_mapping_and_physical_patch_once(self):
        await self.wait_and_pause()
        self.continue_run()
        writes = []
        original = WindowsWorkspace.write_file

        def write(workspace, expected, content):
            self.assert_original_facts()
            self.assertEqual(self.rows("tool_calls")[0]["status"], "started")
            self.assertEqual(len(self.rows("patch_authorizations")), 1)
            writes.append(expected.path)
            return original(workspace, expected, content)

        with patch.object(WindowsWorkspace, "write_file", write):
            await self.finish_group()
        self.assertEqual(writes, ["note.txt"])
        self.assertEqual((self.repo / "note.txt").read_bytes(), b"updated\n")
        self.assertEqual([route for _, route in self.after_calls], ["paused", "proceed"])
        self.assertEqual(self.after_calls[0][0], self.after_calls[1][0])
        self.assert_original_model_and_wait()
        result = self.tool_gateway.result(self.identity, self.group.call_ids[0])
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        self.assertIsNotNone(self.rows("tool_calls")[0]["reservation_id"])
        self.assertEqual(len(self.rows("patch_authorizations")), 1)
        changes = self.rows("file_changes")
        self.assertEqual(len(changes), 1)
        self.assertEqual((changes[0]["path"], changes[0]["status"]), ("note.txt", "applied"))
        self.assertIsNotNone(changes[0]["evidence_ref"])
        self.assertEqual(len(self.rows("tool_group_results")), 1)
        saved = {name: self.rows(name) for name in
                 ("tool_calls", "file_changes", "tool_group_results", "patch_authorizations")}
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("No replay")):
            known = await self.tools.inspect_tool_call(self.identity, self.group, self.group.call_ids[0])
            self.assertEqual(known.kind, "known")
            self.assertEqual((await self.tools.execute_tool_once(self.identity, self.group, known)).kind, "known")
            await self.tools.verify_tool_group(self.identity, self.group)
        self.assertEqual({name: self.rows(name) for name in saved}, saved)

    async def test_guidance_closes_original_unreserved_group_before_input_application(self):
        await self.wait_and_pause()
        accepted = self.runtime.inputs.guidance(self.run["id"],
            {"kind": "guidance", "text": "Keep the original file unchanged"}, idempotency_key="tool-control-guidance")
        self.assertEqual(accepted["input"]["status"], "received")
        self.continue_run()
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("Superseded call cannot write")):
            await self.finish_group()
        self.assertEqual([route for _, route in self.after_calls], ["paused", "input_sync"])
        self.assertEqual(self.after_calls[0][0], self.after_calls[1][0])
        self.assert_original_model_and_wait()
        self.assertEqual((self.repo / "note.txt").read_bytes(), b"original\n")
        self.assertEqual(self.rows("patch_authorizations"), [])
        call = self.rows("tool_calls")[0]
        self.assertEqual(call["status"], "cancelled")
        self.assertIsNone(call["reservation_id"])
        disposition = {"kind": "input_superseded", "call_id": self.group.call_ids[0],
            "input_id": accepted["input"]["id"], "reason_code": "superseded_by_input"}
        self.assertEqual(loads(call["result"]), disposition)
        self.assertEqual(self.rows("tool_group_closures"), [])
        changes = self.rows("file_changes")
        self.assertEqual(len(changes), 1)
        self.assertEqual((changes[0]["status"], changes[0]["not_dispatched_input_id"]),
                         ("not_applied", accepted["input"]["id"]))
        self.assertIsNone(changes[0]["evidence_ref"])
        self.assertEqual(len(self.rows("tool_group_results")), 1)
        result = loads(self.rows("tool_group_results")[0]["document"])
        self.assertEqual(len(result["calls"]), 1)
        self.assertEqual(result["calls"][0]["provider_call_id"], "original_patch_call")
        self.assertEqual(result["calls"][0]["value"],
                         {"kind": "result", "status": "cancelled", "adopted": False, "result": disposition})
        entries = self.rows("run_input_entries")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["status"], "received")
        self.assertEqual(self.rows("input_applications"), [])

    async def test_cancel_retains_consumed_approval_and_retries_terminal_commit_without_advancing(self):
        checkpoints = await self.wait_and_pause()
        segments = self.rows("graph_segments")
        position = self.position
        cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("tool-control-cancel-v1", 1))
        version = self.service.get(self.run["id"])["version"]
        command = cancellation.request_cancel(self.identity, expected_run_version=version,
                                              idempotency_key="tool-control-cancel")
        self.assertEqual(command["status"], "cancelling")
        original_create = cancellation.messages.create

        def fail_after_message(tx, message):
            original_create(tx, message)
            tx.execute("INSERT INTO missing_terminal_commit_table VALUES (1)")

        with patch.object(self.coordinator, "advance", side_effect=AssertionError("No new graph operation")), \
                patch.object(self.coordinator, "resume", side_effect=AssertionError("No second approval consumption")), \
                patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("Cancelled patch cannot write")):
            with patch.object(cancellation.messages, "create", fail_after_message):
                with self.assertRaises(sqlite3.OperationalError):
                    await cancellation.settle_cancel(self.identity, command_id=command["command_id"], timeout=10)
            run = next(row for row in self.rows("runs") if row["id"] == self.run["id"])
            self.assertEqual(run["status"], "cancelling")
            self.assertIsNone(run["result_message_id"])
            self.assertEqual(self.health.snapshot().status, "storage_fault")
            self.assert_original_model_and_wait()
            self.assertEqual(await self.checkpoint_rows(), checkpoints)
            self.assertEqual(self.rows("graph_segments"), segments)
            self.assertEqual(self.position, position)
            self.assertEqual([row for row in self.rows("messages") if row["usage_class"] == "run_result"], [])
            self.assertEqual([row for row in self.rows("run_events") if row["type"] == "run.finished"], [])
            self.assertEqual(self.rows("patch_authorizations"), [])
            call = self.rows("tool_calls")[0]
            self.assertEqual(call["status"], "cancelled")
            self.assertIsNone(call["reservation_id"])
            disposition = loads(call["result"])
            self.assertEqual(disposition["kind"], "not_started")
            self.assertEqual(self.rows("file_changes")[0]["status"], "not_applied")
            self.assertEqual(self.rows("tool_group_results"), [])
            original_tools = {name: self.rows(name) for name in ("tool_calls", "file_changes", "tool_hook_audit")}
            result = await cancellation.settle_cancel(self.identity, command_id=command["command_id"], timeout=10)
            self.assertEqual(result["status"], "cancelled")
            run = next(row for row in self.rows("runs") if row["id"] == self.run["id"])
            self.assertEqual((run["status"], run["result_message_id"]),
                             ("cancelled", result["result_message_id"]))
            self.assertEqual(self.service.get(self.run["id"])["validation_status"], "not_run")
            self.assertEqual(self.rows("workspace_claims"), [])
            self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
            finished = [row for row in self.rows("run_events") if row["type"] == "run.finished"]
            self.assertEqual(len(finished), 1)
            self.assertEqual(loads(finished[0]["payload"])["validation_status"], "not_run")
            self.assertEqual({name: self.rows(name) for name in original_tools}, original_tools)
            self.assertEqual(self.rows("approvals"), self.original_approval)
            self.assertEqual(self.rows("human_resume_intents"), self.original_intent)
            self.assertEqual(self.rows("role_tool_mappings"), self.original_mapping)
            self.assertEqual(self.rows("model_attempts"), self.original_attempts)
            self.assertEqual(await self.checkpoint_rows(), checkpoints)
            self.assertEqual(self.rows("graph_segments"), segments)
            self.assertEqual((self.repo / "note.txt").read_bytes(), b"original\n")
            self.assertEqual(len(self.after_calls), 1)
            self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
            saved = {name: self.rows(name) for name in
                     ("runs", "messages", "run_events", "artifacts", "command_receipts", *original_tools)}
            self.assertEqual(cancellation.request_cancel(self.identity, expected_run_version=version,
                idempotency_key="tool-control-cancel"), command)
            with patch.object(self.tool_gateway, "cancel_planned", side_effect=AssertionError("Original result reused")):
                self.assertEqual(await cancellation.settle_cancel(self.identity,
                    command_id=command["command_id"], timeout=10), result)
            self.assertEqual({name: self.rows(name) for name in saved}, saved)


if __name__ == "__main__":
    unittest.main()
