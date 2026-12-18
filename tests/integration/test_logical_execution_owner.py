"""Actual creation, profile configuration and retained logical execution owner."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import os
import unittest
from unittest.mock import patch

from devflow.application.memory.candidates import MemoryCandidateService
from devflow.infrastructure.sqlite.repositories.memory_candidates import SqliteMemoryCandidateStore
from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import LoopPolicy, PlanRequirements
from devflow.context.meter import ByteEstimatePolicy
from devflow.conversations.messages import MessageRepository
from tests.support.conversations import conversation_service
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION
from devflow.memory import MemoryAccess, MemoryDetails, MemoryScope, MemoryService
from devflow.memory.context_source import WorkspaceExperienceSource
from devflow.memory.workspace_version import WorkspaceMemoryVersions
from devflow.infrastructure.sqlite.repositories.accounting import read_loop_accounting
from devflow.runtime.models import ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.models.ports import ModelBinding
from devflow.application.runs.queued_cancellation import cancel_queued
from devflow.infrastructure.sqlite.repositories.run_cancellation import SqliteQueuedCancellationLedger
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.scheduler import _stamp
from devflow.workspaces.policy import is_permitted_workspace_path
from devflow.tools.validation import canonical_bytes
from tests.integration import test_execution_owner as support
from tests.runtime.support import RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses the original Windows BackendOwner and workspace")
class LogicalExecutionOwnerTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id, native_read, streaming, question_before_plan = "openai", False, False, False
    response = support.ExecutionOwnerTests.response
    wire_response = support.ExecutionOwnerTests.wire_response
    rows = support.ExecutionOwnerTests.rows
    durable = support.ExecutionOwnerTests.durable
    secret = support.ExecutionOwnerTests.secret
    build = support.ExecutionOwnerTests.build
    drain_execution = support.ExecutionOwnerTests.drain_execution
    assert_unstarted = support.ExecutionOwnerTests.assert_unstarted
    start_request = support.ExecutionOwnerTests.start_request

    async def asyncSetUp(self):
        self.hold_close = False
        await support.ExecutionOwnerTests.asyncSetUp(self)

    def create_run(self, profile, key, session=None):
        # Reuse only the real platform/storage setup; create the new Run through
        # the actual profile factory and service, before constructing any owner.
        self.legacy_profile = profile
        value = profile.document()
        self.profile = value["model_binding"]["profile"] | {"adapter_version": ADAPTER_VERSION}
        model = ModelBinding(**(value["model_binding"] | {"profile": self.profile}))
        self.profiled = FrozenRunProfile.create(profile_id="logical_owner", profile_version=1,
            provider_binding=self.binding, model_binding=model, catalog=value["tool_catalog"],
            actor_tools=(tuple((entry["provider_name"], entry["tool"]) for entry in value["actor_tools"])
                         if self.native_read else ()), capabilities=frozenset(value["capabilities"]),
            graph_version=LOGICAL_RUN_GRAPH_VERSION, state_schema_version=LOGICAL_RUN_STATE_VERSION,
            max_tool_calls=value["max_tool_calls"], max_output_tokens=value["max_output_tokens"],
            timeout_seconds=value["timeout_seconds"], streaming=False,
            capacity=CapacityPolicy(**value["capacity"]),
            estimate_policy=replace(ByteEstimatePolicy(**value["estimate_policy"]),
                profile_sha256=sha256(canonical_bytes(self.profile)).hexdigest()),
            requirements=decode_agent_document(canonical_bytes(value["requirements"]), expected_type=PlanRequirements),
            loop_policy=None)
        self.creation = {"contract_version": "logical-run.v1", "text": "Explain the original requirement",
            "execution_mode": "controlled_local",
            "model": {name: self.profile[name] for name in ("provider_id", "model_id", "api_profile")}
                | {"configuration_ref": self.binding.config_id},
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 2}}
        return self.runs.create_profiled(session or self.session, self.creation, idempotency_key=key,
            profiles=TrustedRunProfiles((self.profiled,)))

    def construct(self, **kwargs):
        return support.ExecutionOwnerTests.construct(self, **({"model_protocol": ModelProtocol.ATTEMPT_V1} | kwargs))

    def transport(self, spec):
        transport = support.ExecutionOwnerTests.transport(self, spec)
        if not self.hold_close:
            transport.release_close.set()
        return transport

    def accounting(self):
        with self.db.snapshot() as reader:
            return read_loop_accounting(reader, self.run["id"])

    def prepare_experience(self):
        scope = MemoryScope("workspace", self.run["workspace_id"])
        access = MemoryAccess(workspace_ids=frozenset({scope.id}))
        versions = WorkspaceMemoryVersions(self.db, permitted=is_permitted_workspace_path)
        path = self.repo / "test_note.txt"
        path.write_text("Original requirement fixture", encoding="utf-8")
        with self.db.transaction() as tx:
            row = tx.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            cancel_queued(SqliteQueuedCancellationLedger(tx, MessageRepository(self.db)), row, _stamp(self.scheduler.clock()))
            tx.commit()
        version = versions.capture(scope.id, (path.name,))
        candidates = MemoryCandidateService(SqliteMemoryCandidateStore(self.db), access=access)
        candidate = candidates.propose_from_run(scope=scope, run_id=self.run["id"], version=version,
            workspace_sha256=version.sha256, user_intent=True,
            details=MemoryDetails("Explain the original requirement", "Use the fixture sentinel lesson."))
        saved = candidates.review(scope=scope, candidate_id=candidate.id, action="accept",
            idempotency_key="accept-experience", user_intent=True, version=version)
        return WorkspaceExperienceSource(self.db, versions), MemoryService(self.db, access=access), saved, path

    def experience_run(self, key):
        session = conversation_service(self.db).create_session(workspace_id=self.run["workspace_id"], title=key)
        self.run = self.runs.create_profiled(session["id"], self.creation, idempotency_key=key,
            profiles=TrustedRunProfiles((self.profiled,)))
        return self.run["id"]

    def experience_reply(self, spec, request):
        self.requests.append((spec.document()["role"], request))
        payload = {"kind": "final_report", "report": "Direct answer.", "evidence_ids": []}
        return self.wire_response({"status": "completed", "output": [{"type": "message", "role": "assistant",
            "status": "completed", "content": [{"type": "output_text", "text": canonical_bytes(payload).decode()}]}],
            "usage": {"input_tokens": 13, "output_tokens": 7}})

    async def test_workspace_experience_cross_session_with_scope_control_and_forget_fence(self):
        source, memory, saved, _ = self.prepare_experience()
        self.release_request.set()
        owner = self.build(experiences=source)
        for key, enabled, forget in (("recall-off", False, False), ("recall-on", True, False),
                                     ("recall-forget", True, True)):
            memory.set_recall_enabled(scope=saved.scope, enabled=enabled, user_intent=True, idempotency_key=key)
            self.assertEqual(bool(source.select(saved.scope.id, self.creation["text"], limit=2,
                                                now=self.scheduler.clock())), enabled)
            self.assertEqual(source.select("one", self.creation["text"], limit=2, now=self.scheduler.clock()), ())
            run_id = self.experience_run(key)
            first_request = len(self.http_requests)
            def respond(spec, request):
                result = self.experience_reply(spec, request)
                if forget and len(self.http_requests) == first_request + 1:
                    memory.forget(scope=saved.scope, memory_id=saved.memory_id, user_intent=True)
                return result
            self.response = respond
            driver = owner.start(run_id)
            outcome = await asyncio.wait_for(driver.wait(), 120)
            await asyncio.wait_for(driver.supervisor.wait(), 10)
            wire = self.http_requests[first_request].content
            self.assertEqual(b"Use the fixture sentinel lesson." in wire, enabled)
            self.assertEqual(b"reference_only" in wire, enabled)
            self.assertIn(b"Explain the original requirement", wire)
            step, *_ = self.rows("model_steps")
            attempt, *_ = self.rows("model_attempts")
            self.assertEqual(attempt["status"], "completed")
            self.assertEqual(step["status"], "superseded" if forget else "completed")
            self.assertEqual(step["accepted_attempt_id"] is None, forget)
            if not forget:
                self.assertEqual(outcome.status, "succeeded")
                self.assertEqual(len(self.http_requests), first_request + 1)
            self.assertTrue(await owner.release_terminal(run_id))
        self.assertTrue(all(b"Use the fixture sentinel lesson." not in request.content
                            for request in self.http_requests[first_request + 1:]))

    async def test_workspace_file_change_between_registration_and_send_blocks_request(self):
        source, _, saved, path = self.prepare_experience()
        self.assertTrue(source.select(saved.scope.id, self.creation["text"], limit=2, now=self.scheduler.clock()))
        self.response = self.experience_reply
        self.release_request.set()
        owner = self.build(experiences=source)
        run_id = self.experience_run("recall-stale-before-send")
        send = owner.models._send
        def change_file(identity, request):
            path.write_text("Changed after assembly", encoding="utf-8")
            return send(identity, request)
        with patch.object(owner.models, "_send", side_effect=change_file):
            driver = owner.start(run_id)
            await asyncio.wait_for(driver.wait(), 120)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        step, *_ = self.rows("model_steps")
        self.assertTrue(any(item["source_id"] == "memory_reference_" + saved.memory_id.removeprefix("memory_")
                            for item in loads(step["basis"])["value"]["sources"]["sources"]))
        attempt, *_ = self.rows("model_attempts")
        self.assertEqual(attempt["error_code"], "MODEL_SEND_FENCED")
        self.assertEqual(attempt["charged_tokens"], 0)
        self.assertIsNone(step["accepted_attempt_id"])
        self.assertTrue(all(b"Use the fixture sentinel lesson." not in request.content for request in self.http_requests))
        self.assertTrue(await owner.release_terminal(run_id))

    async def test_created_run_uses_original_profile_and_reaches_limit_with_two_actual_requests(self):
        owner = self.build()
        self.assertIsNone(owner._compaction)
        before = self.durable()
        self.assert_unstarted()
        self.assertEqual(self.durable(), before)
        self.release_request.set()
        driver = owner.start(self.run["id"])
        original_loop, original_watch = driver._task, driver.supervisor._task
        self.assertIs(owner.models.protocol, ModelProtocol.ATTEMPT_V1)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.rows("graph_segments"), [])
        configured = self.durable()
        owner.runtime.configure_from_run(driver.identity, self.runs)
        self.assertEqual(self.durable(), configured)
        self.assertEqual(len(self.rows("agent_role_configurations")), 4)
        self.assertEqual(self.rows("agent_loop_states"), [])
        marker = loads(self.rows("agent_configurations")[0]["loop_policy"])
        self.assertEqual(marker, {"mode": "loop_only.v1", "max_loops": 2,
            "limits_ref": self.accounting()["limits_ref"]})
        with patch.object(owner.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop gate")), \
                patch.object(owner.runtime, "persist_loop_update", side_effect=AssertionError("Legacy counters")):
            outcome = await asyncio.wait_for(driver.wait(), 240)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertEqual(outcome.position.next_nodes, ("loop_limit_gate",))
        self.assertIs(driver._task, original_loop)
        self.assertIs(driver.supervisor._task, original_watch)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        self.assertEqual((len(self.http_requests), len(self.credential_reads)), (2, 2))
        attempts = self.rows("model_attempts")
        self.assertEqual(len(attempts), 2)
        for attempt in attempts:
            request, result = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(result, request=request)
            self.assertEqual(attempt["status"], "completed")
            self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual([row["kind"] for row in self.rows("role_candidates")], ["plan_proposal", "step_candidate"])
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        account = self.accounting()
        self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"],
                          account["consumed"]["tokens"]), (2, 2, 40))
        self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        self.assertEqual(self.runs.get(self.run["id"])["validation_status"], "not_run")
        before = self.durable()
        self.assertEqual(await driver.wait(), outcome)
        self.assertIs(owner.start(self.run["id"]), driver)
        self.assertEqual(self.durable(), before)
        self.assertTrue(all(transport.close_count == 1 for transport in self.transports))
        self.assertIsNone(owner._compaction)
        self.assertTrue(await owner.release_terminal(self.run["id"]))

    async def test_original_cancel_keeps_claim_until_actual_transport_cleanup(self):
        self.hold_close = True
        await support.ExecutionOwnerTests.test_actual_sdk_cancel_retains_original_cleanup_then_one_formal_result(self)
        account = self.accounting()
        self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"]), (1, 1))
        self.assertGreater(account["consumed"]["tokens"], 0)
        self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(self.rows("agent_loop_states"), [])

    async def test_last_allowed_report_finishes_through_original_owner_without_an_extra_step(self):
        session = conversation_service(self.db).create_session(workspace_id=self.run["workspace_id"], title="Report")
        request = self.creation | {"execution_limits": {"mode": "loop_only.v1", "max_loops": 4}}
        self.run = self.runs.create_profiled(session["id"], request, idempotency_key="last-report",
            profiles=TrustedRunProfiles((self.profiled,)))
        self.release_request.set()
        owner = self.build()
        with patch.object(owner.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop gate")), \
                patch.object(owner.runtime, "persist_loop_update", side_effect=AssertionError("Legacy counters")):
            driver = owner.start(self.run["id"])
            outcome = await asyncio.wait_for(driver.wait(), 360)
        self.assertEqual(outcome.status, "succeeded")
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "evaluator", "reporter"])
        self.assertEqual((len(self.http_requests), len(self.credential_reads)), (4, 4))
        self.assertEqual(len(self.rows("model_steps")), 4)
        attempts = self.rows("model_attempts")
        self.assertEqual(len(attempts), 4)
        self.assertTrue(all(attempt["status"] == "completed" and attempt["local_retirement_ref"] for attempt in attempts))
        accounting = self.accounting()
        self.assertEqual((accounting["consumed"]["logical_steps"], accounting["consumed"]["model_attempts"],
                          accounting["consumed"]["tokens"]), (4, 4, 80))
        self.assertEqual(accounting["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(self.rows("agent_loop_states"), [])
        with self.db.snapshot() as reader:
            self.assertIsNone(reader.execute("SELECT 1 FROM command_receipts WHERE scope=?",
                ("failure:" + self.run["id"],)).fetchone())
        self.assertEqual(len(self.rows("agent_completion_candidates")), 1)
        final = self.runs.get(self.run["id"])
        self.assertEqual((final["status"], final["validation_status"]), ("succeeded", "not_run"))
        messages = [row for row in self.rows("messages") if row["usage_class"] == "run_result"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["id"], final["result_message_id"])
        content = self.store.read_projection(messages[0]["content_ref"], run_id=self.run["id"])
        self.assertEqual(content, b"Requirement explained.")
        self.assertEqual(messages[0]["content_hash"], sha256(content).hexdigest())
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        before = self.durable()
        self.assertEqual(await driver.wait(), outcome)
        self.assertIs(owner.start(self.run["id"]), driver)
        self.assertEqual(self.durable(), before)
        self.assertTrue(all(transport.close_count == 1 for transport in self.transports))
        self.assertTrue(await owner.release_terminal(self.run["id"]))

    async def test_entry_answer_finishes_with_one_logical_step_and_no_plan(self):
        def answer(spec, request):
            role = spec.document()["role"]
            self.requests.append((role, request))
            self.assertEqual(role, "planner")
            payload = {"kind": "final_report", "report": "Direct answer.", "evidence_ids": []}
            return self.wire_response({"status": "completed", "output": [{"type": "message", "role": "assistant",
                "status": "completed", "content": [{"type": "output_text", "text": canonical_bytes(payload).decode()}]}],
                "usage": {"input_tokens": 13, "output_tokens": 7}})

        self.response = answer
        self.release_request.set()
        owner = self.build()
        with patch.object(WorkspaceExperienceSource, "select", side_effect=AssertionError("Recall is disabled")), \
                patch.object(WorkspaceExperienceSource, "current", side_effect=AssertionError("Recall is disabled")):
            driver = owner.start(self.run["id"])
            outcome = await asyncio.wait_for(driver.wait(), 180)
        self.assertEqual(outcome.status, "succeeded")
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual([role for role, _ in self.requests], ["planner"])
        self.assertEqual(self.rows("agent_plans"), [])
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertIsNone(self.rows("agent_completion_candidates")[0]["plan_id"])
        self.assertTrue(await owner.release_terminal(self.run["id"]))

    async def test_default_owner_refuses_logical_profile_before_any_claim_or_request(self):
        owner = self.build(model_protocol=ModelProtocol.GENERIC_V2)
        before = self.durable()
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_PROFILE_UNSUPPORTED"):
            owner.start(self.run["id"])
        self.assert_unstarted()
        self.assertEqual(self.durable(), before)

    async def test_logical_owner_refuses_legacy_profile_and_missing_native_binding(self):
        other = conversation_service(self.db).create_session(workspace_id=self.run["workspace_id"], title="Old")
        legacy = support.ExecutionOwnerTests.create_run(self, self.legacy_profile, "legacy", other["id"])
        value = self.profiled.document()
        value["actor_tools"] = self.legacy_profile.document()["actor_tools"]
        tools_profile = FrozenRunProfile(canonical_bytes(value))
        other = conversation_service(self.db).create_session(workspace_id=self.run["workspace_id"], title="Tools")
        tools = self.runs.create_profiled(other["id"], self.creation, idempotency_key="tools",
            profiles=TrustedRunProfiles((tools_profile,)))
        owner = self.build(bindings=())
        before = self.durable()
        for run, code in ((legacy, "EXECUTION_PROFILE_UNSUPPORTED"), (tools, "EXECUTION_TOOL_BINDING_UNAVAILABLE")):
            with self.subTest(code=code), self.assertRaisesRegex(AdmissionDenied, code):
                owner.start(run["id"])
            self.assert_unstarted(run["id"])
        self.assertEqual(self.durable(), before)

    async def test_logical_profile_cannot_be_reconfigured_with_legacy_loop_policy(self):
        owner = self.build()
        driver = owner.start(self.run["id"])
        before = self.durable()
        with self.db.transaction() as tx:
            specs = tuple(owner.runtime._settings(tx, driver.identity, role)[0]
                          for role in ("planner", "actor", "evaluator", "reporter"))
        document = self.profiled.document()
        requirements = decode_agent_document(canonical_bytes(document["requirements"]), expected_type=PlanRequirements)
        old_policy = decode_agent_document(canonical_bytes(self.legacy_profile.document()["loop_policy"]), expected_type=LoopPolicy)
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_RUN_PROFILE_MISMATCH"):
            owner.runtime.configure(driver.identity, requirements=requirements, loop_policy=old_policy, dispatches=specs)
        self.assertEqual(self.durable(), before)
        self.assertEqual(self.http_requests, [])
        self.assertTrue(await owner.stop_and_drain(timeout=10))
        self.assertEqual(self.http_requests, [])


if __name__ == "__main__":
    unittest.main()
