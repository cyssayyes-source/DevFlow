"""Actual SDK/adoption/checkpoint candidates; trusted context is a fixture seam.

The resolver below deliberately supplies no plan or machine evidence. Source
validity, model adoption, budget, retirement and artifacts use production stores.
"""

from dataclasses import asdict, replace
from copy import deepcopy
from datetime import datetime
import sqlite3
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import DecisionError, PlanPointer, StepCandidate, ToolDecision
from devflow.agent.role_output_v2 import decode_tool_candidate
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest, ToolGroup
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.runtime.ports.control import PauseCommand
from devflow.application.common.errors import StorageError
from devflow.runtime.role_candidates import RoleCandidateContext, RoleCandidateService
from devflow.tools.validation import canonical_bytes
from tests.models.test_generic_source_sdk import GenericSourceSDKChecks
from tests.runtime.support import RuntimeFixture
from tests.runtime import test_models as legacy


class RoleCandidateChecks(GenericSourceSDKChecks):
    def role_service(self):
        return RoleCandidateService(self.scheduler, self.store,
            context=self.trusted_role_context, source_check=self.sources.source_check)

    def trusted_role_context(self, tx, identity, source):
        # Explicit fixture boundary until production plan/evidence composition.
        self.assertEqual(identity, self.identity)
        self.assertEqual(source.model_step_id, self.prepared_step.model_step_id)
        tx.execute("SELECT id FROM runs WHERE id=?", (identity.run_id,)).fetchone()
        return self.role_context

    async def load_role_decision(self, identity, outcome):
        return await self.role_service().load_role_decision(identity, outcome)

    async def current_decision_basis(self, identity, step):
        self.assertEqual((identity, step), (self.identity, self.prepared_step))
        return self.basis

    async def checkpointed(self):
        await self.prepare_request()
        self.prepared_step = self.register_step()
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.driver = self.make_driver()
        position = await self.driver.start({"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "model_request": asdict(ModelRoleRequest(self.prepared_step.request_id, "actor", "role-candidate-test"))})
        position = await self.driver.advance(position)
        return position

    async def adopt(self):
        position = await self.checkpointed()
        await self.driver.advance(position)
        outcome = await self.gateway.request_once(self.identity, self.prepared_step)
        self.assertEqual(outcome.kind, "accepted", outcome.error_code)
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).driver_stopped)
        self.role_context = RoleCandidateContext(self.basis, frozenset())
        return outcome

    def assert_empty_candidates(self):
        with self.db.snapshot() as db:
            for name in ("role_candidates", "role_tool_groups", "role_tool_mappings", "tool_calls"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {name}").fetchone()[0], 0, name)

    async def test_native_mapping_is_exact_durable_and_never_executes_tools(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        self.assert_empty_candidates()
        with self.db.transaction() as tx:
            decision = service.register(tx, self.identity, prepared)
            tx.commit()
        self.assertIsInstance(decision, ToolDecision)
        group = await service.load_tool_group(self.identity, decision.group_ref)
        with self.db.transaction() as tx:
            service.decision_check(tx, self.identity, decision)
            mappings = service.group_check(tx, self.identity, group)
        self.assertEqual(len(mappings), 1)
        mapping = mappings[0]
        self.assertNotEqual(mapping.call_id, self.provider_call_id)
        self.assertEqual(mapping.provider_call_id, self.provider_call_id)
        self.assertEqual(mapping.provider_name, self.provider_name)
        self.assertEqual(mapping.invocation, {"tool": self.tool, "arguments": self.arguments})
        output = decode_tool_candidate(prepared.output.content)["model_output"]
        for name in ("model_profile", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest", "attempt_id"):
            self.assertEqual(mapping.scope[name], output[name])
        mapping.invocation["arguments"]["path"] = "changed"
        self.assertEqual(mapping.invocation["arguments"], self.arguments)
        self.assertEqual(mapping.source, decision.source)
        group_content = self.store.read_internal(prepared.group.reference, run_id=self.run["id"])
        self.assertEqual(loads(group_content)["calls"][0]["call_id"], mapping.call_id)
        reopened = self.role_service()
        with patch("devflow.runtime.role_candidates.prepare_generic_role_output", side_effect=AssertionError("reparsed")), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("republished")), \
                patch.object(self.store, "read_internal", side_effect=AssertionError("reread")):
            self.assertEqual(await reopened.load_role_decision(self.identity, outcome), decision)
            self.assertEqual(await reopened.load_tool_group(self.identity, decision.group_ref), group)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM role_tool_mappings").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 20)
        self.assertEqual(len(self.http_calls), 1)
        self.read_file.assert_not_called()

    async def test_multiple_native_calls_preserve_order_and_full_arguments(self):
        original_handler = self.http_handler

        async def multiple(request):
            response = await original_handler(request)
            body = response.json()
            calls = body["output"] if self.provider_id == "openai" else body["choices"][0]["message"]["tool_calls"]
            second = deepcopy(calls[0])
            if self.provider_id == "openai":
                second.update(call_id="provider_second", arguments=canonical_bytes({**self.arguments, "path": "OTHER.md"}).decode())
            else:
                second["id"] = "provider_second"
                second["function"]["arguments"] = canonical_bytes({**self.arguments, "path": "OTHER.md"}).decode()
            calls.append(second)
            return httpx.Response(200, json=body)

        self.http_handler = multiple
        outcome = await self.adopt()
        service = self.role_service()
        decision = await service.load_role_decision(self.identity, outcome)
        group = await service.load_tool_group(self.identity, decision.group_ref)
        with self.db.transaction() as tx:
            mappings = service.group_check(tx, self.identity, group)
        self.assertEqual([item.ordinal for item in mappings], [0, 1])
        self.assertEqual([item.provider_call_id for item in mappings], [self.provider_call_id, "provider_second"])
        self.assertEqual([item.invocation["arguments"]["path"] for item in mappings], ["README.md", "OTHER.md"])
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "ROLE_TOOL_MAPPING_MISMATCH"):
            service.group_check(tx, self.identity, replace(group, call_ids=tuple(reversed(group.call_ids))))

    async def test_adopted_retry_uses_actual_attempt_version_and_original_source(self):
        original_handler = self.http_handler
        attempts = 0

        async def limited(request):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return httpx.Response(429, json={"error": {"message": "fixture rate limit", "type": "rate_limit_error"}})
            return await original_handler(request)

        self.http_handler = limited
        await self.checkpointed()
        retry = await self.gateway.request_once(self.identity, self.prepared_step)
        self.assertEqual(retry.kind, "retry_wait")
        with self.db.snapshot() as db:
            retry_at = db.execute("SELECT retry_at FROM model_attempts WHERE id=?", (retry.attempt_id,)).fetchone()[0]
        self.now = datetime.fromisoformat(retry_at.replace("Z", "+00:00"))
        outcome = await self.gateway.request_once(self.identity, self.prepared_step)
        self.assertEqual(outcome.kind, "accepted", outcome.error_code)
        self.role_context = RoleCandidateContext(self.basis, frozenset())
        decision = await self.role_service().load_role_decision(self.identity, outcome)
        self.assertEqual(decision.source.attempt_id, outcome.attempt_id)
        self.assertNotEqual(decision.source.attempt_id, retry.attempt_id)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM role_tool_mappings").fetchone()[0], 1)

    async def test_competing_publications_commit_one_original_mapping(self):
        outcome = await self.adopt()
        service = self.role_service()
        first, second = service.prepare(self.identity, outcome), service.prepare(self.identity, outcome)
        self.assertNotEqual(first.group.reference, second.group.reference)
        with self.db.transaction() as tx:
            original = service.register(tx, self.identity, first)
            tx.commit()
        with self.db.transaction() as tx:
            self.assertEqual(service.register(tx, self.identity, second), original)
            tx.commit()
        self.assertIsNone(service.registry.get_artifact(second.group.reference.artifact_id))
        self.assertIsNone(service.registry.get_artifact(second.candidate.reference.artifact_id))

    async def test_partial_mapping_failure_rolls_back_and_reuses_original_publication(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        with self.db.transaction() as tx:
            tx.execute("CREATE TRIGGER role_mapping_failure BEFORE INSERT ON role_tool_mappings "
                       "BEGIN SELECT RAISE(ABORT,'injected mapping failure'); END")
            tx.commit()
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "injected mapping failure"):
                service.register(tx, self.identity, prepared)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assert_empty_candidates()
        self.assertIsNone(service.registry.get_artifact(prepared.candidate.reference.artifact_id))
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER role_mapping_failure")
            decision = service.register(tx, self.identity, prepared)
            tx.commit()
        self.assertEqual(decision.group_ref, prepared.group.reference.artifact_id)

    async def test_real_model_graph_validates_registered_role_after_restart(self):
        outcome = await self.adopt()
        self.driver = self.make_driver()
        position = await self.driver.inspect()
        position = await self.driver.advance(position)
        self.assertEqual(position.kind, "completion_candidate")
        with self.db.snapshot() as db:
            row = db.execute("SELECT decision FROM role_candidates").fetchone()
        decision = decode_agent_document(row[0].encode())
        self.assertEqual(decision.source.attempt_id, outcome.attempt_id)
        self.assertEqual(await self.load_role_decision(self.identity, outcome), decision)
        self.assertEqual(len(self.http_calls), 1)

    async def test_publication_proof_and_transaction_poisoning(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        mutations = (
            replace(prepared, adoption_hash="0" * 64),
            replace(prepared, output=replace(prepared.output, content=prepared.output.content + b" ")),
            replace(prepared, trusted_context=b"{}"),
            replace(prepared, group_document=prepared.group_document + b" "),
            replace(prepared, decision_document=b"{}"),
        )
        for changed in mutations:
            with self.db.transaction() as tx:
                with self.assertRaises(ArtifactIntegrityError):
                    service.register(tx, self.identity, changed)
                with self.assertRaises(StorageError):
                    tx.commit()
        with self.db.transaction() as tx, self.assertRaises(ArtifactIntegrityError):
            self.role_service().register(tx, self.identity, prepared)
        self.assert_empty_candidates()

    async def test_pending_input_between_publication_and_registration_rejects(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        InputService(self.scheduler, self.store).guidance(self.run["id"],
            {"kind": "guidance", "text": "Use the updated acceptance criterion"}, idempotency_key="role-guidance")
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "ROLE_CONTEXT_SUPERSEDED"):
            service.register(tx, self.identity, prepared)
        self.assert_empty_candidates()

    async def test_source_revocation_blocks_authority_but_preserves_original_readback(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        decision = await service.load_role_decision(self.identity, outcome)
        group = await service.load_tool_group(self.identity, decision.group_ref)
        with self.db.snapshot() as db:
            trigger = db.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()[0]
        with self.db.transaction() as tx:
            self.sources.invalidate(tx, run_id=self.run["id"], source_id=trigger,
                expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
            tx.commit()
        with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            service.register(tx, self.identity, prepared)
        await self.assert_readback(outcome, decision, group)
        with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            service.decision_check(tx, self.identity, decision)
        with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            service.group_check(tx, self.identity, group)

    async def assert_readback(self, outcome, decision, group):
        with self.db.snapshot() as db:
            before = {name: [tuple(row) for row in db.execute(f"SELECT * FROM {name} ORDER BY rowid")]
                      for name in ("role_candidates", "role_tool_groups", "role_tool_mappings", "model_attempts")}
        service = self.role_service()
        with patch.object(service, "_context", side_effect=AssertionError("fresh context read")), \
                patch.object(service, "_sources", side_effect=AssertionError("fresh source read")), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("publication")), \
                patch.object(self.store, "read_internal", side_effect=AssertionError("artifact read")):
            self.assertEqual(await service.load_role_decision(self.identity, outcome), decision)
            self.assertEqual(await service.load_tool_group(self.identity, group.group_ref), group)
            self.assertEqual(decode_agent_document(service.prepare(self.identity, outcome).decision_document), decision)
            with self.db.transaction() as tx:
                mappings = service.original_group(tx, self.identity, group)
            self.assertEqual(tuple(item.call_id for item in mappings), group.call_ids)
            self.assertTrue(all(item.source == decision.source for item in mappings))
        with self.db.snapshot() as db:
            for name, rows in before.items():
                self.assertEqual([tuple(row) for row in db.execute(f"SELECT * FROM {name} ORDER BY rowid")], rows)
        for wrong in (replace(outcome, attempt_id="other"), replace(outcome, response_ref="other"),
                      ModelOutcome(outcome.model_step_id, "fault", error_code="FAILED")):
            with self.assertRaises(AdmissionDenied):
                await service.load_role_decision(self.identity, wrong)
        for identity in (replace(self.identity, execution_epoch=self.identity.execution_epoch + 1),
                         replace(self.identity, graph_thread_id="foreign"),
                         replace(self.identity, graph_version="other"),
                         replace(self.identity, state_schema_version=self.identity.state_schema_version + 1)):
            with self.assertRaisesRegex(AdmissionDenied, "ROLE_IDENTITY_CONFLICT"):
                await service.load_role_decision(identity, outcome)
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "ROLE_TOOL_MAPPING_MISMATCH"):
                service.original_group(tx, self.identity, ToolGroup(group.group_ref, ("invented",)))
            tx.store_receipt("role-readback-test", "settlement", {}, 200,
                {"adopted": False}, self.now.isoformat())
            tx.commit()
        with self.db.snapshot() as db:
            self.assertEqual(loads(db.execute("SELECT response_body FROM command_receipts "
                "WHERE scope='role-readback-test' AND idempotency_key='settlement'").fetchone()[0]),
                {"adopted": False})
        with patch.object(self.scheduler, 'worker_id', 'foreign-worker'):
            with self.assertRaisesRegex(AdmissionDenied, "ROLE_IDENTITY_CONFLICT"):
                await service.load_role_decision(self.identity, outcome)

    async def test_pending_input_preserves_original_group_without_new_authority(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        decision = await service.load_role_decision(self.identity, outcome)
        group = await service.load_tool_group(self.identity, decision.group_ref)
        InputService(self.scheduler, self.store).guidance(self.run["id"],
            {"kind": "guidance", "text": "Replace the earlier task"}, idempotency_key="readback-input")
        await self.assert_readback(outcome, decision, group)
        with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            service.register(tx, self.identity, prepared)
        with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            service.group_check(tx, self.identity, group)

    async def test_pause_preserves_original_group_but_blocks_fresh_checks(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        decision = await service.load_role_decision(self.identity, outcome)
        group = await service.load_tool_group(self.identity, decision.group_ref)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "readback-pause", "pause"))
        await self.assert_readback(outcome, decision, group)
        with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            service.register(tx, self.identity, prepared)
        with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            service.decision_check(tx, self.identity, decision)

    async def test_new_plan_context_does_not_replace_committed_candidate_context(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        decision = await service.load_role_decision(self.identity, outcome)
        group = await service.load_tool_group(self.identity, decision.group_ref)
        # The resolver boundary remains a fixture; actual plan ledger integration
        # separately verifies this head transition against its persisted record.
        self.role_context = replace(self.role_context,
            current_basis=replace(self.role_context.current_basis, plan=PlanPointer("accepted", 1)))
        await self.assert_readback(outcome, decision, group)
        with self.db.transaction() as tx, self.assertRaisesRegex(DecisionError, "STALE_DECISION_BASIS"):
            service.register(tx, self.identity, prepared)
        with self.db.transaction() as tx, self.assertRaisesRegex(DecisionError, "STALE_DECISION_BASIS"):
            service.group_check(tx, self.identity, group)

    async def test_trusted_context_changed_after_parse_never_registers(self):
        outcome = await self.adopt()
        service = self.role_service()
        prepared = service.prepare(self.identity, outcome)
        self.role_context = replace(self.role_context, known_evidence_ids=frozenset({"changed-trusted-fact"}))
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "ROLE_CANDIDATE_BINDING_MISMATCH"):
            service.register(tx, self.identity, prepared)
        self.assert_empty_candidates()

    async def test_ref_only_forged_decision_and_same_size_group_are_rejected(self):
        outcome = await self.adopt()
        service = self.role_service()
        decision = await service.load_role_decision(self.identity, outcome)
        group = await service.load_tool_group(self.identity, decision.group_ref)
        for forged in (replace(decision, group_ref=outcome.response_ref),
                       replace(decision, source=replace(decision.source, attempt_id="invented"))):
            with self.db.transaction() as tx, self.assertRaises(AdmissionDenied):
                service.decision_check(tx, self.identity, forged)
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "ROLE_TOOL_MAPPING_MISMATCH"):
            service.group_check(tx, self.identity, ToolGroup(group.group_ref, ("invented-call",)))
        for sql in ("UPDATE role_candidates SET kind='step_candidate'", "DELETE FROM role_candidates",
                    "UPDATE role_tool_groups SET document='{}'", "DELETE FROM role_tool_groups",
                    "UPDATE role_tool_mappings SET provider_call_id='replacement'", "DELETE FROM role_tool_mappings"):
            with self.subTest(sql=sql), self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                tx.execute(sql)

    async def test_unaccepted_or_foreign_outcome_cannot_create_candidate(self):
        outcome = await self.adopt()
        service = self.role_service()
        for wrong in (replace(outcome, attempt_id="other"), replace(outcome, response_ref="other"),
                      ModelOutcome(outcome.model_step_id, "fault", error_code="FAILED")):
            with self.assertRaises(AdmissionDenied):
                service.prepare(self.identity, wrong)
        self.assert_empty_candidates()

    async def test_actual_text_response_uses_role_parser_without_tool_mapping(self):
        text = canonical_bytes({"kind": "step_candidate", "rationale": "Ready for independent validation", "evidence_ids": []}).decode()

        async def text_response(request):
            self.http_calls.append(request)
            if self.provider_id == "openai":
                body = {"status": "completed", "output": [{"type": "message", "role": "assistant",
                    "status": "completed", "content": [{"type": "output_text", "text": text}]}],
                    "usage": {"input_tokens": 13, "output_tokens": 7}}
            else:
                body = {"choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": text, "reasoning_content": "fixture reasoning"}}],
                    "usage": {"prompt_tokens": 13, "completion_tokens": 7}}
            return httpx.Response(200, json=body)

        self.http_handler = text_response
        outcome = await self.adopt()
        service = self.role_service()
        decision = await service.load_role_decision(self.identity, outcome)
        self.assertIsInstance(decision, StepCandidate)
        with self.db.transaction() as tx:
            service.decision_check(tx, self.identity, decision)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM role_tool_groups").fetchone()[0], 0)
            row = db.execute("SELECT candidate_document,decision FROM role_candidates").fetchone()
        self.assertEqual(loads(row["candidate_document"])["evidence_ids"], [])
        self.assertEqual(decode_agent_document(row["decision"].encode()), decision)


class OpenAIRoleCandidateTests(RoleCandidateChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekRoleCandidateTests(RoleCandidateChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


class LegacyRoleCandidateTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    setUp = legacy.ModelGatewayTests.setUp
    make_gateway = legacy.ModelGatewayTests.make_gateway
    factory = legacy.ModelGatewayTests.factory
    publish = legacy.ModelGatewayTests.publish
    prepare = legacy.ModelGatewayTests.prepare

    async def test_frozen_v2_adoption_is_explicitly_rejected(self):
        outcome = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(outcome.kind, "accepted")
        service = RoleCandidateService(self.scheduler, self.store,
            context=lambda *_: self.fail("Legacy protocol must fail before context resolution"),
            source_check=self.source_check)
        with self.assertRaisesRegex(AdmissionDenied, "ROLE_MODEL_PROTOCOL_UNSUPPORTED"):
            service.prepare(self.identity, outcome)


if __name__ == "__main__":
    unittest.main()
