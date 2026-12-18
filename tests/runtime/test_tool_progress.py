"""Real source/SDK/mapping/read facts authorize one transactional observation."""

from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import os
from types import MethodType
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.agent.decisions import AcceptanceCriterion, LoopEvent, LoopPolicy, PlanRequirements, record_loop_event
from devflow.agent.role_output import role_output_schema
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.models.generic_providers import GenericOpenAIProvider
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.agent_ledger import AgentLedger
from devflow.runtime.agent_sources import AgentSourceService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.role_candidates import RoleCandidateService
from devflow.tools.readonly import ReadOnlyTools
from devflow.tools.validation import canonical_bytes
from tests.models.generic_fixtures import tool_response
from tests.integration import test_mapped_tool_cycle as patch_support
from tests.integration import test_process_gateway as process_support
from devflow.runtime.tool_cycle import ToolCycleService
from tests.runtime import test_agent_sources as source_support
from tests.runtime import test_tool_cycle as tool_support


async def prepare_role(f, role, step_id=None):
    f.serial += 1
    f.role, f.role_request_id = role, f"progress_{f.serial}"
    state = f.sources.prepare_role_state(f.identity, f.role_request_id, role=role, step_id=step_id)
    publication = f.sources.prepare_exposure(f.run["id"], model_profile=f.profile, role=role,
        tools=((f.provider_name, f.tool),) if role == "actor" else ())
    with f.db.transaction() as tx:
        exposure = f.sources.register_exposure(tx, f.identity, publication, server_now=f.now)
        tx.commit()
    material = f.sources.load_tool_material(f.run["id"], exposure.reference)
    provider = GenericOpenAIProvider(f.model, artifacts=f.artifacts, credentials=f.credentials,
        tool_artifacts=material, transport=OpenAISDKTransport(http_transport=httpx.MockTransport(f.http_handler)))
    f.addAsyncCleanup(provider.aclose)
    with f.db.snapshot() as db:
        trigger_id = db.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (f.run["id"],)).fetchone()[0]
    trigger = f.sources.acquire(f.run["id"], trigger_id, kind="trigger", server_now=f.now)
    units = tuple(f.sources.prepare_unit(value, unit_id=name, ordinal=ordinal, mandatory=True, server_now=f.now)
        for ordinal, (name, value) in enumerate((("trigger", trigger), ("agent_state", state))))
    f.spec = f.dispatch_spec(exposure, role=role)
    meter = GenericRequestMeter(provider, model_profile=f.profile, role=role, tool_catalog=f.catalog,
        tool_exposure_ref=asdict(exposure.reference), tool_exposure_digest=exposure.snapshot.sha256,
        max_output_tokens=100, thinking=False, streaming=False, artifacts={}, policy=f.estimate_policy)
    prepared = GenericContextBuilder(meter, tool_exposure_ref=asdict(exposure.reference)).build(
        assembly_id=f.role_request_id, context=f.context, model_profile=f.profile, role=role, units=units,
        sources=(trigger.source, state.source), exposure=exposure.snapshot, capacity=f.capacity, server_now=f.now)
    publication = f.sources.prepare_context(f.run["id"], prepared, dispatch=f.spec)
    with f.db.transaction() as tx:
        registered = f.sources.register_context(tx, f.identity, publication, server_now=f.now)
        f.basis = f.sources.basis_for(tx, prepared.source_guard.assembly_id, f.identity)
        tx.commit()
    bundle = loads(prepared.input_bytes)
    f.step_request = {key: deepcopy(bundle[key]) for key in ("contract_version", "context", "model_profile", "role",
        "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")}
    f.step_request.update(model_step_id=f.role_request_id, expected_step_version=1,
        input_ref=asdict(registered.input_ref), input_hash=registered.input_ref.sha256,
        max_output_tokens=100, timeout_seconds=10)
    f.prepared_context, f.gateway = prepared, f.make_gateway()
    f.prepared_step = f.gateway.register_step(f.identity, f.role_request_id, f.step_request, role=role,
        expected_output_schema=role_output_schema(role), basis=f.basis,
        input_token_bound=prepared.measurement.input_tokens, counter_version=prepared.measurement.counter_version)
    return state


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class ToolProgressTests(tool_support.ToolCycleFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        f = self.fixture
        f.sources = AgentSourceService(f.scheduler, f.store,
            skill_sources=skill_registry(f.scheduler.database), catalog=f.native.metadata)
        f.roles = RoleCandidateService(f.scheduler, f.store,
            context=f.sources.role_context, source_check=f.sources.source_check)
        f.ledger = AgentLedger(f.scheduler, f.store, current_basis=f.sources.current_basis,
            source_check=f.sources.ledger_source_check, decision_check=f.roles.decision_check,
            acceptance_check=f.sources.acceptance_check)
        f.criterion = AcceptanceCriterion("coherent", "semantic", "original_request")
        f.requirements = PlanRequirements(frozenset({"explain"}), (f.criterion,), frozenset(), frozenset(), 3)
        f.ledger.configure(f.identity, f.requirements, LoopPolicy("basic", 1, 20, 3, 1, 3, 3, 3, 3))
        f.serial, f.payload = 0, {}
        f.prepare_role = MethodType(prepare_role, f)
        for name in ("prepare_model_step", "adopt_role", "plan"):
            setattr(f, name, MethodType(getattr(source_support.AgentSourceTests, name), f))

        async def response(request):
            f.http_calls.append(request)
            if f.role == "actor":
                return httpx.Response(200, json=tool_response("openai", name=f.provider_name,
                    arguments=f.arguments, call_id=f.provider_call_id))
            return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
                "role": "assistant", "status": "completed", "content": [{"type": "output_text",
                "text": canonical_bytes(f.payload).decode()}]}], "usage": {"input_tokens": 13, "output_tokens": 7}})
        f.http_handler = response

    async def setup_progress(self):
        f = self.fixture
        await f.plan()
        self.decision = await f.adopt_role("actor", {}, "explain")
        self.roles = f.roles
        self.bind_cycle()
        self.ledger = self.reopen_ledger()
        self.group = await self.cycle.load_tool_group(f.identity, self.decision.group_ref)
        self.call_id = self.group.call_ids[0]
        return await self.cycle.inspect_tool_call(f.identity, self.group, self.call_id)

    def reopen_ledger(self, *, enabled=True):
        f = self.fixture
        return AgentLedger(f.scheduler, f.store, current_basis=f.sources.current_basis,
            source_check=f.sources.ledger_source_check, decision_check=f.roles.decision_check,
            acceptance_check=f.sources.acceptance_check,
            tool_progress_check=self.cycle.progress_check if enabled else None,
            tool_progress_prepare=self.cycle.progress_prepare if enabled else None)

    async def complete(self, call):
        f = self.fixture
        self.assertEqual((await self.cycle.execute_tool_once(f.identity, self.group, call)).kind, "known")
        return await self.cycle.verify_tool_group(f.identity, self.group)

    def event(self, progress):
        return LoopEvent(self.group.group_ref + ":observation", "observation", "explain",
            progress.action_digest, progress.preconditions_digest, progress.evidence_digest)

    def assert_no_count(self):
        with self.fixture.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_loop_events").fetchone()[0], 0)

    async def test_actual_sdk_read_result_count_and_replay_use_original_decision(self):
        call = await self.setup_progress()
        f = self.fixture
        evidence = await self.complete(call)
        with self.cycle.progress_prepare(f.identity, self.group.group_ref, evidence), \
                patch.object(f.store, "read_internal", side_effect=AssertionError("DB-only callback")), \
                patch.object(f.store, "publish_raw", side_effect=AssertionError("DB-only callback")), f.db.transaction() as tx:
            progress = self.ledger._observation(tx, f.identity, self.group.group_ref, evidence)[2]
        with f.db.transaction() as tx:
            content = self.cycle._group_document(tx, f.identity, self.group)
            mappings = self.verifier.mappings(tx, f.identity, self.group)
        actions = [{**{key: item.invocation["tool"][key] for key in ("tool_id", "version", "definition_digest")},
                    "arguments": item.invocation["arguments"]} for item in mappings]
        self.assertEqual(progress.action_digest, sha256(canonical_bytes(actions)).hexdigest())
        self.assertNotEqual(progress.preconditions_digest, self.decision.source.basis.sources.source_validity_digest)
        self.assertNotEqual(progress.evidence_digest, sha256(content).hexdigest())
        event = self.event(progress)
        previous, policy = await self.ledger.loop_snapshot(f.identity)
        update = record_loop_event(previous, event, policy)
        await self.ledger.persist_loop_update(f.identity, previous, update)
        self.ledger = self.reopen_ledger()
        await self.ledger.persist_loop_update(f.identity, previous, update)
        current, _ = await self.ledger.loop_snapshot(f.identity)
        await self.ledger.persist_loop_update(f.identity, current, record_loop_event(current, event, policy))
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_loop_events").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT model_step_id FROM agent_loop_events").fetchone()[0],
                self.decision.source.model_step_id)
        self.revoke()
        await self.ledger.persist_loop_update(f.identity, previous, update)
        with self.assertRaises(AdmissionDenied):
            await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        self.assertEqual(len(f.http_calls), 2)

    async def test_forged_event_or_result_and_disabled_callback_reject_without_count(self):
        call = await self.setup_progress()
        f = self.fixture
        evidence = await self.complete(call)
        progress = await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        with patch.object(f.store, "read_internal", return_value=b"{}"), \
                self.assertRaisesRegex(AdmissionDenied, "AGENT_TOOL_PROGRESS_MATERIAL_REQUIRED"):
            await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        previous, policy = await self.ledger.loop_snapshot(f.identity)
        event = self.event(progress)
        for changes in ({"action_digest": "0" * 64}, {"preconditions_digest": "0" * 64},
                        {"evidence_digest": "0" * 64}, {"step_id": "other"}, {"kind": "actor_round"},
                        {"event_id": evidence}):
            with self.subTest(changes=changes), self.assertRaises(AdmissionDenied):
                forged = replace(event, **changes)
                await self.ledger.persist_loop_update(f.identity, previous, record_loop_event(previous, forged, policy))
        for group_ref, evidence_ref in ((self.group.group_ref, self.group.group_ref), ("absent_group", evidence)):
            with self.subTest(group_ref=group_ref), self.assertRaises(AdmissionDenied):
                await self.ledger.observation_progress(f.identity, group_ref, evidence_ref)
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_TOOL_GROUP_LEDGER_REQUIRED"):
            await self.reopen_ledger(enabled=False).observation_progress(f.identity, self.group.group_ref, evidence)
        self.assert_no_count()
        update = record_loop_event(previous, event, policy)
        await self.ledger.persist_loop_update(f.identity, previous, update)
        conflicting = replace(event, evidence_digest="0" * 64)
        with self.assertRaises(IdempotencyConflict):
            await self.ledger.persist_loop_update(f.identity, previous, record_loop_event(previous, conflicting, policy))

    async def test_revocation_after_progress_before_counter_commit_rejects(self):
        call = await self.setup_progress()
        f = self.fixture
        evidence = await self.complete(call)
        progress = await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        previous, policy = await self.ledger.loop_snapshot(f.identity)
        self.revoke()
        with self.assertRaises(AdmissionDenied):
            await self.ledger.persist_loop_update(f.identity, previous, record_loop_event(previous, self.event(progress), policy))
        self.assert_no_count()

    async def test_missing_registered_group_result_rejects_complete_physical_call(self):
        call = await self.setup_progress()
        f = self.fixture
        await self.cycle.execute_tool_once(f.identity, self.group, call)
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_TOOL_GROUP_RESULT_REQUIRED"):
            await self.ledger.observation_progress(f.identity, self.group.group_ref, self.group.group_ref)
        self.assert_no_count()

    async def test_unknown_physical_result_cannot_authorize_observation(self):
        call = await self.setup_progress()
        f = self.fixture
        with patch.object(ReadOnlyTools, "read_file", side_effect=RuntimeError("lost result")):
            self.assertEqual((await self.cycle.execute_tool_once(f.identity, self.group, call)).kind, "unknown")
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_GROUP_RESULT_INCOMPLETE"):
            await self.ledger.observation_progress(f.identity, self.group.group_ref, self.group.group_ref)
        self.assert_no_count()

    async def test_success_not_adopted_after_source_revocation_remains_physical_only(self):
        call = await self.setup_progress()
        f = self.fixture
        read = ReadOnlyTools.read_file
        def revoke_after_read(native, arguments):
            result = read(native, arguments)
            self.revoke()
            return result
        with patch.object(ReadOnlyTools, "read_file", revoke_after_read):
            self.assertEqual((await self.cycle.execute_tool_once(f.identity, self.group, call)).kind, "stale")
        evidence = await self.cycle.verify_tool_group(f.identity, self.group)
        result = self.gateway.result(f.identity, self.call_id)
        self.assertEqual((result.status, result.adopted), ("succeeded", False))
        with self.assertRaises(AdmissionDenied):
            await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        self.assert_no_count()

    async def test_health_recovery_does_not_adopt_prior_physical_result(self):
        call = await self.setup_progress()
        f = self.fixture
        read = ReadOnlyTools.read_file
        def fault_after_read(native, arguments):
            result = read(native, arguments)
            f.health.storage_fault("INJECTED_POST_READ_FAULT")
            return result
        with patch.object(ReadOnlyTools, "read_file", fault_after_read):
            self.assertEqual((await self.cycle.execute_tool_once(f.identity, self.group, call)).kind, "stale")
        result = self.gateway.result(f.identity, self.call_id)
        self.assertEqual((result.status, result.adopted), ("succeeded", False))
        self.assertTrue(f.health.finish_reconcile(f.health.begin_reconcile()))
        evidence = await self.cycle.verify_tool_group(f.identity, self.group)
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_TOOL_GROUP_NOT_CURRENT"):
            await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        self.assert_no_count()

    async def test_all_original_invocations_are_required_in_original_order(self):
        f = self.fixture
        original = f.http_handler
        async def multiple(request):
            response = await original(request)
            if f.role != "actor":
                return response
            body = response.json()
            second = deepcopy(body["output"][0])
            second.update(call_id="second_provider_call", arguments=canonical_bytes({
                **f.arguments, "start_line": 2}).decode())
            body["output"].append(second)
            return httpx.Response(200, json=body)
        f.http_handler = multiple
        first = await self.setup_progress()
        self.assertEqual(len(self.group.call_ids), 2)
        await self.cycle.execute_tool_once(f.identity, self.group, first)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_GROUP_RESULT_INCOMPLETE"):
            await self.ledger.observation_progress(f.identity, self.group.group_ref, self.group.group_ref)
        second = await self.cycle.inspect_tool_call(f.identity, self.group, self.group.call_ids[1])
        evidence = await self.complete(second)
        progress = await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        with f.db.transaction() as tx:
            mappings = self.verifier.mappings(tx, f.identity, self.group)
        invocations = [{**{key: mapping.invocation["tool"][key] for key in ("tool_id", "version", "definition_digest")},
                        "arguments": mapping.invocation["arguments"]} for mapping in mappings]
        self.assertEqual([item["arguments"]["start_line"] for item in invocations], [1, 2])
        self.assertEqual(progress.action_digest, sha256(canonical_bytes(invocations)).hexdigest())
        self.assertNotEqual(progress.action_digest, sha256(canonical_bytes(list(reversed(invocations)))).hexdigest())
        previous, policy = await self.ledger.loop_snapshot(f.identity)
        await self.ledger.persist_loop_update(f.identity, previous, record_loop_event(previous, self.event(progress), policy))
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls WHERE status='succeeded' AND adopted=1").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_loop_events").fetchone()[0], 1)

    async def test_new_sdk_assembly_and_call_for_identical_read_reaches_no_progress_limit(self):
        first_call = await self.setup_progress()
        f = self.fixture
        first_group, first_decision = self.group, self.decision
        first_evidence = await self.complete(first_call)
        first = await self.ledger.observation_progress(f.identity, self.group.group_ref, first_evidence)
        previous, policy = await self.ledger.loop_snapshot(f.identity)
        update = record_loop_event(previous, self.event(first), policy)
        self.assertNotIn("no_progress", update.limits_reached)
        await self.ledger.persist_loop_update(f.identity, previous, update)
        first_event = self.event(first)
        f.provider_call_id = "new_provider_read"
        self.decision = await f.adopt_role("actor", {}, "explain")
        self.group = await self.cycle.load_tool_group(f.identity, self.decision.group_ref)
        self.call_id = self.group.call_ids[0]
        self.assertNotEqual(first_group.group_ref, self.group.group_ref)
        self.assertNotEqual(first_group.call_ids, self.group.call_ids)
        self.assertNotEqual(first_decision.source.basis.sources.assembly_id, self.decision.source.basis.sources.assembly_id)
        self.assertNotEqual(first_decision.source.basis.sources.source_validity_digest,
                            self.decision.source.basis.sources.source_validity_digest)
        call = await self.cycle.inspect_tool_call(f.identity, self.group, self.call_id)
        second_evidence = await self.complete(call)
        second = await self.ledger.observation_progress(f.identity, self.group.group_ref, second_evidence)
        self.assertNotEqual(first_evidence, second_evidence)
        self.assertEqual(first, second)
        state, policy = await self.ledger.loop_snapshot(f.identity)
        update = record_loop_event(state, self.event(second), policy)
        self.assertIn("no_progress", update.limits_reached)
        await self.ledger.persist_loop_update(f.identity, state, update)
        self.ledger = self.reopen_ledger()
        await self.ledger.persist_loop_update(f.identity, state, update)
        restored, _ = await self.ledger.loop_snapshot(f.identity)
        self.assertEqual(restored.events[0], first_event)
        self.assertEqual(len(restored.events), 2)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls WHERE status='succeeded' AND adopted=1").fetchone()[0], 2)
        self.assertEqual(len(f.http_calls), 3)

    async def test_actual_file_content_change_is_progress_under_same_arguments(self):
        first_call = await self.setup_progress()
        f = self.fixture
        evidence = await self.complete(first_call)
        first = await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        previous, policy = await self.ledger.loop_snapshot(f.identity)
        await self.ledger.persist_loop_update(f.identity, previous, record_loop_event(previous, self.event(first), policy))
        (f.repo / "hello.txt").write_text("first\nchanged content\n", encoding="utf-8")
        f.provider_call_id = "changed_file_read"
        self.decision = await f.adopt_role("actor", {}, "explain")
        self.group = await self.cycle.load_tool_group(f.identity, self.decision.group_ref)
        self.call_id = self.group.call_ids[0]
        call = await self.cycle.inspect_tool_call(f.identity, self.group, self.call_id)
        evidence = await self.complete(call)
        changed = await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
        self.assertEqual(first.action_digest, changed.action_digest)
        self.assertEqual(first.preconditions_digest, changed.preconditions_digest)
        self.assertNotEqual(first.evidence_digest, changed.evidence_digest)
        current, policy = await self.ledger.loop_snapshot(f.identity)
        update = record_loop_event(current, self.event(changed), policy)
        self.assertNotIn("no_progress", update.limits_reached)
        await self.ledger.persist_loop_update(f.identity, current, update)
        result = self.gateway.result(f.identity, self.call_id)
        data = loads(f.store.read_internal(tool_support.ArtifactRef(**result.result["data_ref"]), run_id=f.run["id"]))
        self.assertEqual(data["data"]["lines"], ["first", "changed content"])


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class PatchProgressNormalizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_approved_patch_retains_native_file_facts_without_journal_ids(self):
        fixture = patch_support.MappedPatchTests("test_real_approval_original_mapping_and_completed_reentry")
        fixture.addCleanup, fixture.addAsyncCleanup, fixture.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        fixture.setUp()
        await fixture.asyncSetUp()
        await fixture.test_real_approval_original_mapping_and_completed_reentry()
        f, cycle = fixture.fixture, fixture.cycle
        result = fixture.gateway.result(f.identity, fixture.call_id)
        with cycle.progress_prepare(f.identity, fixture.group.group_ref,
                await cycle.verify_tool_group(f.identity, fixture.group)), f.db.transaction() as tx:
            mapping = cycle._mapping(tx, f.identity, fixture.group, fixture.call_id)
            semantic = cycle._semantic_result(tx, f.identity, mapping, {
                "kind": "result", "status": result.status, "adopted": result.adopted, "result": result.result})
        self.assertEqual(semantic["status"], "succeeded")
        self.assertEqual(semantic["data"]["data"]["status"], "applied")
        self.assertEqual(semantic["data"]["data"], semantic["evidence"])
        for item in semantic["evidence"]["files"]:
            self.assertEqual(item["status"], "applied")
            self.assertNotIn("file_change_id", item["evidence"])
            self.assertEqual(item["evidence"]["result"]["observation"]["sha256"], item["plan"]["after_sha256"])
            self.assertEqual(item["evidence"]["result"]["observation"]["root_identity"], item["plan"]["expected"]["root_identity"])
        with f.db.snapshot() as db:
            allocated = [row[0] for row in db.execute("SELECT id FROM file_changes")]
            allocated.extend(row[0] for row in db.execute("SELECT id FROM change_sets"))
        encoded = canonical_bytes(semantic)
        self.assertTrue(all(value.encode() not in encoded for value in allocated))

    async def test_actual_approved_process_retains_output_and_stop_facts_without_launch_ids(self):
        f = process_support.ProcessGatewayTests("test_real_approval_spec_reservation_stop_and_restart_reuse")
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        f.setUp()
        await f.asyncSetUp()
        await f.test_real_approval_spec_reservation_stop_and_restart_reuse()
        result = f.gateway.result(f.identity, "process")
        data = loads(f.store.read_internal(tool_support.ArtifactRef(**result.result["data_ref"]), run_id=f.run["id"]))
        evidence = loads(f.store.read_internal(tool_support.ArtifactRef(**result.result["evidence_ref"]), run_id=f.run["id"]))
        with f.db.transaction() as tx:
            semantic_data, semantic_evidence = ToolCycleService._process_progress(tx, f.identity, "process", data, evidence)
        self.assertEqual(semantic_data["data"]["exit_code"], 0)
        self.assertEqual(semantic_evidence["output"]["stdout_ref"]["sha256"], sha256(b"verified\r\n").hexdigest())
        self.assertEqual(semantic_evidence["observation"]["state"], "stopped")
        self.assertTrue(semantic_evidence["observation"]["tree_stopped"])
        self.assertTrue(semantic_evidence["observation"]["writers_drained"])
        self.assertEqual(semantic_evidence["observation"]["active_processes"], 0)
        self.assertEqual(semantic_evidence["observation"]["backend_id"], evidence["observation"]["identity"]["backend_id"])
        self.assertEqual(semantic_evidence["truncated"], evidence["truncated"])
        self.assertEqual(semantic_evidence["error_code"], evidence["error_code"])
        self.assertNotIn("identity", semantic_evidence["observation"])
        self.assertNotIn("observed_at", semantic_evidence)
        self.assertNotIn("spec_digest", semantic_data)
        self.assertNotIn("spec_digest", semantic_evidence)


if __name__ == "__main__":
    unittest.main()
