"""Production role/source/plan composition with actual SDK HTTP and checkpoint I/O."""

from copy import deepcopy
from dataclasses import asdict, replace
import unittest

import httpx

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.agent.role_output import role_output_schema
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.run_graph import compile_run_graph
from devflow.agent.decisions import DecisionError, validate_role_decision
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite.repositories import skill_catalogs
from devflow.infrastructure.models.generic_providers import GenericOpenAIProvider
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.agent_ledger import AgentLedger
from devflow.runtime.agent_sources import AgentSourceService, _PREFIX
from devflow.runtime.inputs import InputService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.human import HumanWaitService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelOutcome, ModelRoleRequest
from devflow.runtime.role_candidates import RoleCandidateService
from devflow.runtime.scheduler import _stamp
from devflow.skills.run_catalog import RunSkillCatalog
from devflow.tools.validation import canonical_bytes
from tests.models.test_generic_source_sdk import GenericSourceSDKChecks
from tests.runtime.support import RuntimeFixture
from tests.integration.test_input_application import application_graph


class AgentSourceTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"
    provider_name = "read_workspace_exact"
    provider_call_id = "provider_native_read_1"
    arguments = GenericSourceSDKChecks.arguments
    asyncSetUp = GenericSourceSDKChecks.asyncSetUp
    register_artifact = GenericSourceSDKChecks.register_artifact
    dispatch_spec = GenericSourceSDKChecks.dispatch_spec
    artifacts_factory = GenericSourceSDKChecks.artifacts_factory
    credentials_factory = GenericSourceSDKChecks.credentials_factory
    http_transport_factory = GenericSourceSDKChecks.http_transport_factory
    make_gateway = GenericSourceSDKChecks.make_gateway
    drain_gateway = GenericSourceSDKChecks.drain_gateway
    make_driver = GenericSourceSDKChecks.make_driver
    stop_driver = GenericSourceSDKChecks.stop_driver
    checkpoint_check = GenericSourceSDKChecks.checkpoint_check
    request_model_once = GenericSourceSDKChecks.request_model_once
    model_retry_ready = GenericSourceSDKChecks.model_retry_ready

    def setUp(self):
        GenericSourceSDKChecks.setUp(self)
        self.sources = AgentSourceService(self.scheduler, self.store,
            skill_sources=skill_registry(self.scheduler.database), catalog=self.native.metadata)
        self.roles = RoleCandidateService(self.scheduler, self.store,
            context=self.sources.role_context, source_check=self.sources.source_check)
        self.ledger = AgentLedger(self.scheduler, self.store, current_basis=self.sources.current_basis,
            source_check=self.sources.ledger_source_check, decision_check=self.roles.decision_check,
            acceptance_check=self.sources.acceptance_check)
        self.criterion = AcceptanceCriterion("coherent", "semantic", "original_request")
        self.requirements = PlanRequirements(frozenset({"explain"}), (self.criterion,), frozenset(), frozenset(), 3)
        self.ledger.configure(self.identity, self.requirements, LoopPolicy("basic", 1, 20, 3, 3, 3, 3, 3, 3))
        self.serial, self.payload = 0, {}

    async def test_run_skill_catalog_is_persisted_and_reused(self):
        first = self.sources.prepare_run_skill_catalog(self.identity, server_now=self.now)
        restarted = AgentSourceService(self.scheduler, self.store,
            skill_sources=skill_registry(self.scheduler.database), catalog=self.native.metadata)
        second = restarted.prepare_run_skill_catalog(self.identity, server_now=self.now)

        self.assertEqual(first.source, second.source)
        self.assertEqual(first.content, second.content)
        self.assertEqual(restarted.load_run_skill_catalog(self.identity), RunSkillCatalog.decode(first.content))
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_IDENTITY_CONFLICT"):
            restarted.current_skill_source(replace(self.identity, execution_epoch=self.identity.execution_epoch + 1))
        self.assertIsNone(restarted.current_skill_source(self.identity)("absent"))
        with self.db.transaction() as tx:
            rows = skill_catalogs.matching_sources(tx, self.identity.run_id, ("other", first.source.source_id))
            self.assertEqual([row.verified_id(first.source.workspace_id) for row in rows], [first.source.source_id])
            self.assertEqual(skill_catalogs.matching_sources(tx, self.identity.run_id, ("other",)), [])

    async def http_handler(self, request):
        self.http_calls.append(request)
        return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
            "role": "assistant", "status": "completed", "content": [{"type": "output_text",
            "text": canonical_bytes(self.payload).decode()}]}], "usage": {"input_tokens": 13, "output_tokens": 7}})

    async def prepare_role(self, role, step_id=None):
        self.serial += 1
        self.role = role
        self.role_request_id = f"role_{self.serial}"
        state = self.sources.prepare_role_state(self.identity, self.role_request_id, role=role, step_id=step_id)
        publication = self.sources.prepare_exposure(self.run["id"], model_profile=self.profile, role=role, tools=())
        with self.db.transaction() as tx:
            exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        material = self.sources.load_tool_material(self.run["id"], exposure.reference)
        provider = GenericOpenAIProvider(self.model, artifacts=self.artifacts, credentials=self.credentials,
            tool_artifacts=material, transport=OpenAISDKTransport(http_transport=httpx.MockTransport(self.http_handler)))
        self.addAsyncCleanup(provider.aclose)
        with self.db.snapshot() as db:
            trigger_id = db.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()[0]
        trigger = self.sources.acquire(self.run["id"], trigger_id, kind="trigger", server_now=self.now)
        units = tuple(self.sources.prepare_unit(value, unit_id=name, ordinal=ordinal, mandatory=True, server_now=self.now)
            for ordinal, (name, value) in enumerate((("trigger", trigger), ("agent_state", state))))
        self.spec = self.dispatch_spec(exposure, role=role)
        meter = GenericRequestMeter(provider, model_profile=self.profile, role=role, tool_catalog=self.catalog,
            tool_exposure_ref=asdict(exposure.reference), tool_exposure_digest=exposure.snapshot.sha256,
            max_output_tokens=100, thinking=False, streaming=False, artifacts={}, policy=self.estimate_policy)
        prepared = GenericContextBuilder(meter, tool_exposure_ref=asdict(exposure.reference)).build(
            assembly_id=self.role_request_id, context=self.context, model_profile=self.profile, role=role,
            units=units, sources=(trigger.source, state.source), exposure=exposure.snapshot,
            capacity=self.capacity, server_now=self.now)
        publication = self.sources.prepare_context(self.run["id"], prepared, dispatch=self.spec)
        with self.db.transaction() as tx:
            registered = self.sources.register_context(tx, self.identity, publication, server_now=self.now)
            self.basis = self.sources.basis_for(tx, prepared.source_guard.assembly_id, self.identity)
            tx.commit()
        bundle = loads(prepared.input_bytes)
        self.step_request = {key: deepcopy(bundle[key]) for key in ("contract_version", "context", "model_profile", "role",
            "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")}
        self.step_request.update(model_step_id=self.role_request_id, expected_step_version=1,
            input_ref=asdict(registered.input_ref), input_hash=registered.input_ref.sha256, max_output_tokens=100, timeout_seconds=10)
        self.prepared_context, self.gateway = prepared, self.make_gateway()
        self.prepared_step = self.gateway.register_step(self.identity, self.role_request_id, self.step_request, role=role,
            expected_output_schema=role_output_schema(role), basis=self.basis,
            input_token_bound=prepared.measurement.input_tokens, counter_version=prepared.measurement.counter_version)
        return state

    async def prepare_model_step(self, identity, request):
        self.assertEqual((identity, request.request_id, request.role), (self.identity, self.prepared_step.request_id, self.role))
        return self.prepared_step

    def working_memory(self):
        message = loads(self.prepared_context.input_bytes)["messages"][-1]["message"]["content"]
        self.assertTrue(message.startswith(_PREFIX))
        return loads(message.removeprefix(_PREFIX))

    async def adopt_role(self, role, payload, step_id=None):
        await self.prepare_role(role, step_id)
        self.payload = payload
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / f"checkpoint_{self.serial}.sqlite3"))
        self.driver = self.make_driver()
        position = await self.driver.start({"identity": asdict(self.identity), "input_cursor": {
            "applied_input_seq": 0, "context_revision": 0},
            "model_request": asdict(ModelRoleRequest(self.prepared_step.request_id, role, "original_trigger"))})
        position = await self.driver.advance(position)
        await self.driver.advance(position)
        outcome = await self.gateway.request_once(self.identity, self.prepared_step)
        self.assertEqual(outcome.kind, "accepted", outcome.error_code)
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).driver_stopped)
        decision = await self.roles.load_role_decision(self.identity, outcome)
        self.ledger.register_decision(self.identity, decision, role=role)
        return decision

    async def plan(self):
        proposal = await self.adopt_role("planner", {"kind": "plan_proposal", "steps": [{"step_id": "explain",
            "ordinal": 1, "objective": "Explain the request", "goal_ids": ["explain"], "depends_on": [],
            "required": True, "acceptance": [asdict(self.criterion)], "constraints": [], "capabilities": []}]})
        plan = await self.ledger.load_plan_proposal(self.identity, proposal)
        await self.ledger.accept_plan(self.identity, proposal, plan)
        return proposal, plan

    async def test_four_actual_roles_keep_original_plan_and_current_evidence(self):
        _, original = await self.plan()
        actor = await self.adopt_role("actor", {"kind": "step_candidate", "rationale": "Ready to evaluate", "evidence_ids": []}, "explain")
        self.assertEqual((await self.ledger.plan_snapshot(self.identity)).plan, original)
        evaluator = await self.adopt_role("evaluator", {"kind": "accept_step", "rationale": "Semantics checked",
            "criterion_ids": ["coherent"], "evidence_ids": [actor.candidate_ref]}, "explain")
        self.assertNotEqual(evaluator.source.basis.evidence_digest, actor.source.basis.evidence_digest)
        memory = self.working_memory()
        self.assertEqual(memory["plan"]["value"]["steps"][0]["acceptance_status"], "pending")
        self.assertEqual(memory["evidence"][0]["evidence_id"], actor.candidate_ref)
        receipt = await self.ledger.accept_step(self.identity, evaluator)
        reporter = await self.adopt_role("reporter", {"kind": "final_report", "report": "Explanation complete",
            "evidence_ids": [actor.candidate_ref]})
        memory = self.working_memory()
        self.assertEqual(memory["plan"]["value"]["steps"][0]["acceptance_ref"], receipt)
        self.assertNotIn("basis", memory["plan"]["value"])
        restarted = AgentSourceService(self.scheduler, self.store,
            skill_sources=skill_registry(self.scheduler.database), catalog=self.native.metadata)
        state = restarted.prepare_role_state(self.identity, self.role_request_id, role="reporter")
        unit = restarted.prepare_unit(state, unit_id="agent_state", ordinal=1, mandatory=True, server_now=self.now)
        self.assertEqual(loads(unit.messages[0]["message"]["content"].removeprefix(_PREFIX)), memory)
        completion = await self.ledger.stage_completion(self.identity, reporter)
        self.assertTrue(completion)
        self.assertEqual((await self.ledger.plan_snapshot(self.identity)).plan, original)
        self.assertEqual(len(self.http_calls), 4)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT status FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], "running")
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_context_bindings").fetchone()[0], 4)

    async def test_dependent_steps_keep_prior_acceptance_when_other_step_evidence_grows(self):
        steps = [{"step_id": step_id, "ordinal": ordinal, "objective": "Explain " + step_id,
            "goal_ids": ["explain"], "depends_on": dependencies, "required": True,
            "acceptance": [asdict(self.criterion)], "constraints": [], "capabilities": []}
            for step_id, ordinal, dependencies in (("explain", 1, []), ("followup", 2, ["explain"]))]
        proposal = await self.adopt_role("planner", {"kind": "plan_proposal", "steps": steps})
        plan = await self.ledger.load_plan_proposal(self.identity, proposal)
        await self.ledger.accept_plan(self.identity, proposal, plan)
        actors, acceptances, receipts = [], [], []
        for step_id in ("explain", "followup"):
            actor = await self.adopt_role("actor", {"kind": "step_candidate", "rationale": step_id,
                "evidence_ids": []}, step_id)
            actors.append(actor)
            if receipts:
                memory = self.working_memory()
                dependency, focus = memory["plan"]["value"]["steps"]
                self.assertEqual(dependency["acceptance_ref"], receipts[0])
                self.assertNotIn("acceptance", dependency)
                self.assertEqual(focus["acceptance"][0]["criterion_id"], self.criterion.criterion_id)
                self.assertIn("candidate", memory["evidence"][0])
            decision = await self.adopt_role("evaluator", {"kind": "accept_step", "rationale": "Checked " + step_id,
                "criterion_ids": ["coherent"], "evidence_ids": [actor.candidate_ref]}, step_id)
            acceptances.append(decision)
            receipts.append(await self.ledger.accept_step(self.identity, decision))
            self.assertEqual((await self.ledger.plan_snapshot(self.identity)).accepted_step_ids,
                frozenset(item.source.basis.step_id for item in acceptances))
        self.assertNotEqual(acceptances[0].source.basis.evidence_digest, acceptances[1].source.basis.evidence_digest)
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_EVIDENCE_SUPERSEDED"):
                self.sources.source_check(tx, acceptances[0].source.basis, self.now)
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_BASIS_MISMATCH"):
                self.sources.acceptance_check(tx, acceptances[0].source.basis,
                    replace(acceptances[1].source.basis, evidence_digest="0" * 64), self.now)
            tx.commit()
        reporter = await self.adopt_role("reporter", {"kind": "final_report", "report": "Both steps complete",
            "evidence_ids": [actor.candidate_ref for actor in actors]})
        completion = await self.ledger.stage_completion(self.identity, reporter)
        self.assertEqual(await self.ledger.stage_completion(self.identity, reporter), completion)
        for decision, receipt in zip(acceptances, receipts, strict=True):
            self.assertEqual(await self.ledger.accept_step(self.identity, decision), receipt)
        self.assertTrue(await self.ledger.completion_ready(self.identity))
        self.assertEqual((await self.ledger.plan_snapshot(self.identity)).plan, plan)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_step_acceptances").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_acceptance_invalidations").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_completion_candidates").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT status FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], "running")
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_revoked_original_evidence_invalidates_acceptance_after_control_refresh(self):
        await self.plan()
        actor = await self.adopt_role("actor", {"kind": "step_candidate", "rationale": "Original observation",
            "evidence_ids": []}, "explain")
        evaluator = await self.adopt_role("evaluator", {"kind": "accept_step", "rationale": "Checked",
            "criterion_ids": ["coherent"], "evidence_ids": [actor.candidate_ref]}, "explain")
        await self.ledger.accept_step(self.identity, evaluator)
        with self.db.snapshot() as db:
            source_ref = db.execute("SELECT source_ref FROM agent_context_bindings WHERE assembly_id=?",
                (actor.source.basis.sources.assembly_id,)).fetchone()[0]
        original = next(item for item in actor.source.basis.sources.sources if item.source_id == source_ref)
        with self.db.transaction() as tx:
            self.sources.invalidate(tx, run_id=self.run["id"], source_id=original.source_id,
                expected_validity_version=original.validity_version, status="stale", reason="revoked",
                actor="runtime", server_now=self.now)
            tx.commit()
        publication = self.sources.prepare_exposure(self.run["id"], model_profile=self.profile, role="planner", tools=())
        with self.db.transaction() as tx:
            exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        self.sources.refresh_control_context(self.identity, "after_evidence_revoke",
            dispatch=self.dispatch_spec(exposure, role="planner"))
        state = self.sources.prepare_role_state(self.identity, "after_evidence_revoke", role="planner")
        self.assertEqual(loads(state.content)["step_acceptances"], [])
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_acceptance_invalidations").fetchone()[0], 0)
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertIsNotNone(snapshot.plan)
        self.assertEqual(snapshot.accepted_step_ids, frozenset())
        self.assertFalse(await self.ledger.completion_ready(self.identity))
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_step_acceptances").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_acceptance_invalidations").fetchone()[0], 1)

    async def test_new_candidate_for_same_step_invalidates_prior_acceptance(self):
        await self.plan()
        actor = await self.adopt_role("actor", {"kind": "step_candidate", "rationale": "Original observation",
            "evidence_ids": []}, "explain")
        evaluator = await self.adopt_role("evaluator", {"kind": "accept_step", "rationale": "Checked",
            "criterion_ids": ["coherent"], "evidence_ids": [actor.candidate_ref]}, "explain")
        await self.ledger.accept_step(self.identity, evaluator)
        await self.adopt_role("actor", {"kind": "step_candidate", "rationale": "Changed observation",
            "evidence_ids": []}, "explain")
        self.assertFalse((await self.ledger.plan_snapshot(self.identity)).accepted_step_ids)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_acceptance_invalidations").fetchone()[0], 1)

    async def test_original_planner_source_revocation_blocks_new_role(self):
        _, plan = await self.plan()
        with self.db.snapshot() as db:
            source_ref = db.execute("SELECT source_ref FROM agent_context_bindings WHERE assembly_id=?",
                                    (plan.basis.sources.assembly_id,)).fetchone()[0]
        source = next(value for value in plan.basis.sources.sources if value.source_id == source_ref)
        with self.db.transaction() as tx:
            self.sources.invalidate(tx, run_id=self.run["id"], source_id=source.source_id,
                expected_validity_version=source.validity_version, status="stale", reason="revoked", actor="runtime", server_now=self.now)
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "STEP_REQUIRED|INVALIDATED"):
            await self.prepare_role("actor", "explain")
        self.assertEqual(len(self.http_calls), 1)

    async def test_new_input_rejects_prepared_role_state_without_partial_assembly(self):
        state = self.sources.prepare_role_state(self.identity, "pending", role="planner")
        InputService(self.scheduler, self.store).guidance(self.run["id"],
            {"kind": "guidance", "text": "Changed goal"}, idempotency_key="changed")
        with self.assertRaises(AdmissionDenied):
            self.sources.prepare_role_state(self.identity, "pending", role="planner")
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_context_snapshots").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_context_bindings").fetchone()[0], 0)
        self.assertTrue(state.source.source_id)

    async def test_existing_v1_snapshot_reuses_original_model_message(self):
        request_id = "legacy_role"
        with self.db.transaction() as tx:
            document = self.sources._state(tx, self.identity, request_id, "planner", None, self.now,
                                           state_format="devflow.agent-state.v1")
        content = canonical_bytes(document)
        record = self.store.publish_raw(self.run["id"], content)
        with self.db.transaction() as tx:
            self.sources.registry.register(tx, record, kind="agent_context_snapshot", created_at=_stamp(self.now))
            tx.execute("INSERT INTO agent_context_snapshots VALUES (?,?,?,?,?,?,?,?)", (
                record.reference.artifact_id, self.run["id"], request_id, canonical_bytes(asdict(self.identity)).decode(),
                "planner", content.decode(), record.reference.sha256, _stamp(self.now)))
            tx.commit()
        state = self.sources.prepare_role_state(self.identity, request_id, role="planner")
        unit = self.sources.prepare_unit(state, unit_id="agent_state", ordinal=0, mandatory=True, server_now=self.now)
        self.assertEqual(state.source.source_id, record.reference.artifact_id)
        self.assertEqual(unit.messages[0]["message"]["content"], _PREFIX + content.decode())

    async def test_scope_cannot_be_swapped_after_registration(self):
        await self.prepare_role("planner")
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "BASIS_MISMATCH"):
            self.sources.source_check(tx, replace(self.basis, evidence_digest="a" * 64), self.now)
        self.assertFalse(self.http_calls)

    async def test_real_control_context_precedes_first_graph_plan_selection(self):
        publication = self.sources.prepare_exposure(self.run["id"], model_profile=self.profile, role="planner", tools=())
        with self.db.transaction() as tx:
            exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        spec = self.dispatch_spec(exposure, role="planner")
        basis = self.sources.refresh_control_context(self.identity, "initial_control", dispatch=spec)
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertIsNone(snapshot.plan)
        self.assertEqual(snapshot.current_basis, basis)
        self.assertFalse(self.http_calls)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        class SelectionRuntime:
            plan_snapshot = self.ledger.plan_snapshot
            require_confirmed_inputs = InputService(self.scheduler, self.store).require_confirmed_inputs
        async with open_checkpoint_store(self.root / "initial_plan_route.sqlite3") as saver:
            graph = compile_run_graph(SelectionRuntime(), saver, max_tool_calls=1)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start({"identity": asdict(self.identity), "trigger_ref": "original_trigger",
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            await driver.advance(position)
            result = (await graph.aget_state(driver.config)).values
            self.assertTrue((await driver.stop_and_drain(timeout=5)).driver_stopped)
        self.assertEqual((result["route"], result["role"]), ("role", "planner"))

    async def test_planner_committed_effect_yields_comparable_current_basis(self):
        proposal, original = await self.plan()
        current = await self.sources.current_decision_basis(self.identity, self.prepared_step)
        self.assertEqual(current.plan, original.pointer)
        self.assertEqual(current.sources, proposal.source.basis.sources)
        with self.assertRaisesRegex(DecisionError, "STALE_DECISION_BASIS"):
            validate_role_decision("planner", proposal, current)
        self.assertEqual(await self.roles.load_role_decision(self.identity,
            ModelOutcome(proposal.source.model_step_id, "accepted", proposal.source.attempt_id,
                         proposal.source.response_ref)), proposal)

    async def test_confirmed_real_input_gets_new_control_basis_and_invalidates_old_plan(self):
        _, original = await self.plan()
        inputs, human = InputService(self.scheduler, self.store), HumanWaitService(self.scheduler, self.store)
        inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Reconsider explanation"}, idempotency_key="guidance")
        async with open_checkpoint_store(self.root / "input_apply.sqlite3") as saver:
            coordinator = GraphCoordinator(self.scheduler, lambda identity: DurableGraphAdapter(
                application_graph(saver, human, inputs), saver, identity), human=human, inputs=inputs)
            origin = await coordinator.start(self.identity, "input_start", {"identity": asdict(self.identity),
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            batch = inputs.prepare_application(self.identity, origin)
            await coordinator.apply_inputs(origin, "apply_guidance", batch)
        publication = self.sources.prepare_exposure(self.run["id"], model_profile=self.profile, role="planner", tools=())
        with self.db.transaction() as tx:
            exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        basis = self.sources.refresh_control_context(self.identity, "after_guidance",
            dispatch=self.dispatch_spec(exposure, role="planner"))
        self.assertEqual((basis.applied_input_seq, basis.context_revision), (1, 1))
        self.assertIsNone(basis.plan)
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertIsNone(snapshot.plan)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_plan_invalidations WHERE plan_id=?",
                                       (original.pointer.plan_id,)).fetchone()[0], 1)
        with self.db.transaction() as tx:
            original_row = tx.execute("SELECT s.document FROM agent_context_snapshots s JOIN agent_context_bindings b "
                "ON b.source_ref=s.source_ref WHERE b.assembly_id=?", (original.basis.sources.assembly_id,)).fetchone()
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SUPERSEDED"):
                self.sources._current_snapshot(tx, self.run["id"], loads(original_row[0]), self.now)
        self.assertEqual(len(self.http_calls), 1)

    async def test_replan_invalidates_prepared_actor_but_original_lineage_remains_readable(self):
        _, original = await self.plan()
        await self.prepare_role("actor", "explain")
        pending_basis, pending_gateway, pending_step = self.basis, self.gateway, self.prepared_step
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "pending_actor.sqlite3"))
        self.driver = self.make_driver()
        pending_driver = self.driver
        position = await pending_driver.start({"identity": asdict(self.identity), "input_cursor": {
            "applied_input_seq": 0, "context_revision": 0}, "model_request": asdict(
                ModelRoleRequest(pending_step.request_id, "actor", "original_trigger"))})
        await pending_driver.advance(position)
        await pending_driver.stop_and_drain(timeout=5)
        replan = await self.adopt_role("actor", {"kind": "replan_request", "rationale": "Change ordering",
            "evidence_ids": []}, "explain")
        await self.ledger.record_replan(self.identity, replan)
        with self.db.transaction() as tx:
            self.sources.ledger_source_check(tx, original.basis, self.now)
            with self.assertRaisesRegex(AdmissionDenied, "PLAN_SUPERSEDED"):
                self.sources.source_check(tx, pending_basis, self.now)
        with self.assertRaisesRegex(AdmissionDenied, "PLAN_SUPERSEDED"):
            self.driver = pending_driver
            await pending_gateway.request_once(self.identity, pending_step)
        self.assertEqual(len(self.http_calls), 2)


if __name__ == "__main__":
    unittest.main()
