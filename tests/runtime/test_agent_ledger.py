"""Plan acceptance and loop CAS against real SQLite model-adoption facts."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import sqlite3
import threading
import unittest

from contracts.validation import ContractError
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.decisions import (
    AcceptanceCriterion, AcceptStep, DecisionBasis, DecisionSource, FinalReport,
    LoopEvent, LoopPolicy, PlanDocument, PlanPointer, PlanProposal, PlanRequirements,
    PlanStep, ReplanRequest, StepCandidate, record_loop_event, validate_plan,
)
from devflow.agent.role_output import bind_role_output, prepare_role_output, role_output_schema
from devflow.runtime.agent_ledger import AgentLedger
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_models as model_tests


class AgentLedgerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.model = model_tests.ModelGatewayTests('test_completed_response_reused_after_restart_without_second_request')
        self.model.addCleanup = self.addCleanup
        self.model.setUp()
        self.db, self.identity, self.scheduler = self.model.db, self.model.identity, self.model.scheduler
        self.current = self.model.basis
        self.decisions = {}
        self.revoked = False
        self.serial = 0
        criterion_kind = 'machine' if self._testMethodName == 'test_machine_claim_cannot_become_acceptance' else 'semantic'
        self.criterion = AcceptanceCriterion('readable', criterion_kind, 'original_requirement')
        self.requirements = PlanRequirements(frozenset({'goal'}), (self.criterion,), frozenset({'preserve'}), frozenset(), 3)
        self.policy = LoopPolicy('fixed', 1, 20, 3, 3, 3, 3, 3, 3)

        def current(tx, identity):
            row = tx.execute('SELECT applied_input_seq,context_revision FROM runs WHERE id=?', (identity.run_id,)).fetchone()
            return replace(self.current, applied_input_seq=row[0], context_revision=row[1])

        def source(tx, basis, now):
            tx.execute('SELECT 1')
            if self.revoked:
                raise AdmissionDenied('SOURCE_REVOKED')

        def decision(tx, identity, value):
            if self.decisions.get(value.source.model_step_id) != value:
                raise AdmissionDenied('CANDIDATE_NOT_PARSED_FROM_ADOPTED_RESPONSE')

        self.current_callback, self.source_callback, self.decision_callback = current, source, decision
        self.ledger = self.restart()
        self.ledger.configure(self.identity, self.requirements, self.policy)

    def restart(self):
        return AgentLedger(self.scheduler, self.model.store, current_basis=self.current_callback,
                           source_check=self.source_callback, decision_check=self.decision_callback)

    async def adopt(self, role, payload, *, pointer=None):
        self.serial += 1
        identifier = f'agent_{self.serial}'
        request = dict(self.model.request, model_step_id=identifier)
        self.model.response_text = canonical_bytes(payload).decode()
        prepared = self.model.gateway.register_step(self.identity, 'request_' + identifier, request, role=role,
            expected_output_schema=role_output_schema(role), basis=self.current, input_token_bound=50, counter_version='bytes-v1')
        outcome = await self.model.gateway.request_once(self.identity, prepared)
        self.assertEqual(outcome.kind, 'accepted')
        source = DecisionSource(self.current, identifier, outcome.attempt_id, outcome.response_ref)
        from devflow.application.common.artifacts import ArtifactRef
        with self.db.snapshot() as connection:
            artifact = connection.execute('SELECT * FROM artifacts WHERE id=?', (outcome.response_ref,)).fetchone()
        reference = {'artifact_id': artifact['id'], 'sha256': artifact['content_hash'], 'size_bytes': artifact['size'],
                     'classification': artifact['classification']}
        content = self.model.store.read_internal(ArtifactRef(**reference), run_id=self.identity.run_id)
        result = prepare_role_output(role=role, expected_schema=role_output_schema(role), source=source,
            current_basis=self.current, request=self.model.providers[-1].calls[-1], response_ref=reference, response_bytes=content,
            known_evidence_ids=frozenset(), current_criteria=(self.criterion,), plan_pointer=pointer,
            plan_requirements=self.requirements if role == 'planner' else None)
        candidate = self.model.publish(result.content)
        decision = bind_role_output(result, registered_ref=candidate, source=source)
        self.decisions[identifier] = decision
        self.ledger.register_decision(self.identity, decision, role=role)
        return decision

    async def plan(self):
        pointer = PlanPointer('plan', 1)
        decision = await self.adopt('planner', {'kind': 'plan_proposal', 'steps': [{
            'step_id': 'inspect', 'ordinal': 1, 'objective': 'Inspect result', 'goal_ids': ['goal'], 'depends_on': [],
            'required': True, 'acceptance': [{'criterion_id': self.criterion.criterion_id, 'kind': self.criterion.kind,
                                           'requirement_ref': self.criterion.requirement_ref}],
            'constraints': ['preserve'], 'capabilities': []}]}, pointer=pointer)
        proposal = await self.ledger.load_plan_proposal(self.identity, decision)
        await self.ledger.accept_plan(self.identity, decision, proposal)
        self.current = replace(self.current, plan=pointer, step_id='inspect')
        return decision, proposal

    async def acceptance(self):
        return await self.adopt('evaluator', {'kind': 'accept_step', 'rationale': 'The requested semantics are satisfied.',
                                            'criterion_ids': ['readable'], 'evidence_ids': []})

    async def test_semantic_plan_acceptance_restart_and_candidate_never_terminalize(self):
        decision, proposal = await self.plan()
        self.ledger = self.restart()
        self.assertEqual(await self.ledger.accept_plan(self.identity, decision, proposal), decision.proposal_ref)
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertEqual(snapshot.plan.pointer, proposal.pointer)
        self.assertEqual(snapshot.accepted_step_ids, frozenset())
        acceptance = await self.acceptance()
        proof = await self.ledger.acceptance_evidence(self.identity, acceptance)
        self.assertEqual([(item.kind, item.status, item.current) for item in proof], [('semantic', 'passed', True)])
        receipt = await self.ledger.accept_step(self.identity, acceptance)
        self.assertEqual(await self.ledger.accept_step(self.identity, acceptance), receipt)
        self.assertTrue(await self.ledger.completion_ready(self.identity))
        self.current = replace(self.current, step_id=None)
        report = await self.adopt('reporter', {'kind': 'final_report', 'report': 'Requested inspection completed.', 'evidence_ids': []})
        candidate = await self.ledger.stage_completion(self.identity, report)
        self.assertEqual(await self.ledger.stage_completion(self.identity, report), candidate)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT status FROM runs WHERE id=?', (self.identity.run_id,)).fetchone()[0], 'running')
            self.assertEqual(connection.execute('SELECT count(*) FROM workspace_claims WHERE run_id=?', (self.identity.run_id,)).fetchone()[0], 1)

    async def test_planner_answer_stages_without_plan_and_keeps_runtime_ownership(self):
        report = await self.adopt('planner', {'kind': 'final_report', 'report': 'Direct answer.', 'evidence_ids': []})
        self.assertTrue(await self.ledger.completion_ready(self.identity))
        candidate = await self.ledger.stage_completion(self.identity, report)
        self.assertEqual(await self.restart().stage_completion(self.identity, report), candidate)
        with self.db.snapshot() as db:
            row = db.execute('SELECT plan_id,plan_version FROM agent_completion_candidates WHERE id=?', (candidate,)).fetchone()
            self.assertEqual(tuple(row), (None, None))
            self.assertEqual(db.execute('SELECT count(*) FROM agent_plans').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT status FROM runs WHERE id=?', (self.identity.run_id,)).fetchone()[0], 'running')

    async def test_planner_answer_cannot_skip_existing_unaccepted_plan(self):
        await self.plan()
        self.current = replace(self.current, step_id=None)
        report = await self.adopt('planner', {'kind': 'final_report', 'report': 'Premature answer.', 'evidence_ids': []})
        self.assertFalse(await self.ledger.completion_ready(self.identity))
        with self.assertRaisesRegex(AdmissionDenied, 'AGENT_COMPLETION_NOT_READY'):
            await self.ledger.stage_completion(self.identity, report)

    async def test_machine_claim_cannot_become_acceptance(self):
        weakened = AcceptanceCriterion('readable', 'semantic', 'original_requirement')
        with self.assertRaises(IdempotencyConflict):
            self.ledger.configure(self.identity, replace(self.requirements, acceptance=(weakened,)), self.policy)
        await self.plan()
        acceptance = await self.acceptance()
        with self.assertRaisesRegex(AdmissionDenied, 'AGENT_AUTHORITATIVE_EVIDENCE_UNAVAILABLE'):
            await self.ledger.accept_step(self.identity, acceptance)
        self.assertFalse(await self.ledger.completion_ready(self.identity))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_step_acceptances').fetchone()[0], 0)

    async def test_committed_plan_can_reload_before_graph_checkpoint_saved(self):
        decision, original = await self.plan()
        self.current = replace(self.current, sources=replace(self.current.sources, assembly_id='next_role'))
        self.ledger = self.restart()
        with self.db.snapshot() as connection:
            before = [tuple(row) for row in connection.execute('SELECT * FROM agent_plans')]
            head = tuple(connection.execute('SELECT * FROM agent_plan_heads').fetchone())
        restored = await self.ledger.load_plan_proposal(self.identity, decision)
        self.assertEqual(encode_agent_document(restored), encode_agent_document(original))
        self.assertEqual(await self.ledger.accept_plan(self.identity, decision, restored), decision.proposal_ref)
        with self.db.snapshot() as connection:
            self.assertEqual([tuple(row) for row in connection.execute('SELECT * FROM agent_plans')], before)
            self.assertEqual(tuple(connection.execute('SELECT * FROM agent_plan_heads').fetchone()), head)
        with self.assertRaisesRegex(AdmissionDenied, 'AGENT_REGISTERED_DECISION_REQUIRED'):
            await self.ledger.load_plan_proposal(self.identity,
                replace(decision, source=replace(decision.source, attempt_id='different_attempt')))

    async def test_original_plan_basis_survives_new_assemblies_and_fresh_evidence(self):
        _, original = await self.plan()
        original_bytes = encode_agent_document(original)
        self.current = replace(self.current, sources=replace(self.current.sources, assembly_id='evaluator_assembly'),
                               evidence_digest='b' * 64)
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertEqual(encode_agent_document(snapshot.plan), original_bytes)
        self.assertEqual(snapshot.current_basis, original.basis)
        self.assertEqual(validate_plan(snapshot.plan, snapshot.requirements, snapshot.current_basis), ('inspect',))
        accepted = await self.acceptance()
        await self.ledger.accept_step(self.identity, accepted)
        self.assertTrue(await self.ledger.completion_ready(self.identity))
        self.current = replace(self.current, sources=replace(self.current.sources, assembly_id='reporter_assembly'), step_id=None)
        self.ledger = self.restart()
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertEqual(encode_agent_document(snapshot.plan), original_bytes)
        self.assertEqual(snapshot.accepted_step_ids, frozenset({'inspect'}))
        report = await self.adopt('reporter', {'kind': 'final_report', 'report': 'Verified semantics.', 'evidence_ids': []})
        self.assertTrue(await self.ledger.stage_completion(self.identity, report))
        self.current = replace(self.current, evidence_digest='c' * 64)
        self.assertFalse(await self.ledger.completion_ready(self.identity))
        self.assertEqual((await self.ledger.plan_snapshot(self.identity)).accepted_step_ids, frozenset())

    async def test_only_original_plan_source_revocation_invalidates_active_plan(self):
        _, original = await self.plan()
        self.current = replace(self.current, sources=replace(self.current.sources, assembly_id='actor_assembly'))
        def source(tx, basis, now):
            if basis.sources.assembly_id == original.basis.sources.assembly_id:
                raise AdmissionDenied('ORIGINAL_PLAN_SOURCE_REVOKED')
        self.ledger = AgentLedger(self.scheduler, self.model.store, current_basis=self.current_callback,
                                 source_check=source, decision_check=self.decision_callback)
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertIsNone(snapshot.plan)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_plan_invalidations').fetchone()[0], 1)

    async def test_unadopted_or_unparsed_candidate_is_rejected(self):
        decision, plan = await self.plan()
        with self.assertRaises(IdempotencyConflict):
            self.ledger.register_decision(self.identity, replace(decision, source=replace(decision.source, attempt_id='unadopted')), role='planner')
        self.current = replace(self.current, step_id='inspect')
        evaluator = await self.acceptance()
        with self.assertRaises(ContractError):
            self.ledger.register_decision(self.identity, replace(evaluator, acceptance_ref=decision.proposal_ref), role='evaluator')
        receipt = await self.ledger.accept_step(self.identity, evaluator)
        with self.assertRaisesRegex(AdmissionDenied, 'AGENT_REGISTERED_DECISION_REQUIRED'):
            await self.ledger.accept_step(self.identity, replace(evaluator, source=replace(evaluator.source, attempt_id='wrong')))
        self.assertEqual(await self.ledger.accept_step(self.identity, evaluator), receipt)
        fake = replace(evaluator, source=replace(evaluator.source, model_step_id='not_adopted'))
        self.decisions['not_adopted'] = fake
        with self.assertRaisesRegex(AdmissionDenied, 'AGENT_MODEL_ADOPTION_REQUIRED'):
            self.ledger.register_decision(self.identity, fake, role='evaluator')

    async def test_loop_cas_duplicate_and_restart_keep_original_counts(self):
        await self.plan()
        actor = await self.adopt('actor', {'kind': 'step_candidate', 'rationale': 'Ready for evaluation', 'evidence_ids': []})
        event = LoopEvent(actor.source.model_step_id + ':actor', 'actor_round', 'inspect',
                          hashlib.sha256(actor.source.response_ref.encode()).hexdigest(),
                          self.current.sources.source_validity_digest, self.current.evidence_digest)
        previous, policy = await self.ledger.loop_snapshot(self.identity)
        update = record_loop_event(previous, event, policy)
        await self.ledger.persist_loop_update(self.identity, previous, update)
        await self.ledger.persist_loop_update(self.identity, previous, update)
        self.ledger = self.restart()
        restored, _ = await self.ledger.loop_snapshot(self.identity)
        self.assertEqual(restored.events, (event,))
        await self.ledger.persist_loop_update(self.identity, restored, record_loop_event(restored, event, policy))
        with self.assertRaises(ValueError):
            await self.ledger.persist_loop_update(self.identity, restored, replace(update, replayed=True, limits_reached=frozenset({'replans'})))
        with self.assertRaises(AdmissionDenied):
            changed = replace(event, event_id='unknown:actor')
            await self.ledger.persist_loop_update(self.identity, restored, record_loop_event(restored, changed, policy))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_loop_events').fetchone()[0], 1)

    async def test_replan_invalidates_acceptance_without_erasing_history_or_loop(self):
        await self.plan()
        await self.ledger.accept_step(self.identity, await self.acceptance())
        replan = await self.adopt('actor', {'kind': 'replan_request', 'rationale': 'The requested order changed.', 'evidence_ids': []})
        await self.ledger.record_replan(self.identity, replan)
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertIsNone(snapshot.plan)
        self.assertFalse(await self.ledger.completion_ready(self.identity))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_step_acceptances').fetchone()[0], 1)
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_acceptance_invalidations').fetchone()[0], 1)

    async def test_source_revocation_rejects_acceptance_without_partial_insert(self):
        await self.plan()
        acceptance = await self.acceptance()
        self.revoked = True
        with self.assertRaisesRegex(AdmissionDenied, 'SOURCE_REVOKED'):
            await self.ledger.accept_step(self.identity, acceptance)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_step_acceptances').fetchone()[0], 0)

    async def test_replan_receipt_requires_exact_identity_and_original_decision(self):
        await self.plan()
        decision = await self.adopt('actor', {'kind': 'replan_request', 'rationale': 'Reorder original work.', 'evidence_ids': []})
        with self.db.snapshot() as connection:
            row = connection.execute('SELECT * FROM model_steps WHERE id=?', (decision.source.model_step_id,)).fetchone()
        step = self.model.gateway._prepared(row)
        self.assertIsNone(await self.ledger.committed_replan(self.identity, step, decision))
        await self.ledger.record_replan(self.identity, decision)
        self.ledger = self.restart()
        with self.db.snapshot() as connection:
            before = tuple(connection.iterdump())
        self.assertEqual(await self.ledger.committed_replan(self.identity, step, decision), decision.reason_ref)
        self.assertEqual(await self.ledger.record_replan(self.identity, decision), decision.reason_ref)
        for altered in (replace(decision, reason_ref='foreign'),
                        replace(decision, source=replace(decision.source, attempt_id='foreign')),
                        replace(decision, source=replace(decision.source, response_ref='foreign')),
                        replace(decision, source=replace(decision.source, basis=replace(decision.source.basis, execution_epoch=2)))):
            with self.subTest(altered=altered), self.assertRaises(AdmissionDenied):
                await self.ledger.committed_replan(self.identity, step, altered)
        for altered_identity in (replace(self.identity, run_id='foreign'), replace(self.identity, execution_epoch=2),
                                 replace(self.identity, graph_thread_id='foreign'), replace(self.identity, graph_version='foreign')):
            with self.subTest(identity=altered_identity), self.assertRaises(AdmissionDenied):
                await self.ledger.committed_replan(altered_identity, step, decision)
        for field, value in (('request_id', 'foreign'), ('model_step_id', 'foreign'), ('role', 'evaluator'),
                             ('input_ref', 'foreign'), ('input_sha256', 'f' * 64)):
            with self.subTest(field=field), self.assertRaisesRegex(AdmissionDenied, 'AGENT_ROLE_MODEL_MISMATCH'):
                await self.ledger.committed_replan(self.identity, replace(step, **{field: value}), decision)
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.iterdump()), before)
        # Historical receipt replay does not grant permission to begin new work.
        self.revoked = True
        self.assertEqual(await self.ledger.committed_replan(self.identity, step, decision), decision.reason_ref)
        with self.assertRaisesRegex(AdmissionDenied, 'SOURCE_REVOKED'):
            await self.ledger.plan_snapshot(self.identity)

    async def test_applied_input_supersedes_plan_and_acceptances_but_preserves_history(self):
        await self.plan()
        await self.ledger.accept_step(self.identity, await self.acceptance())
        InputService(self.scheduler, self.model.store).guidance(self.identity.run_id,
            {'kind': 'guidance', 'text': 'Reconsider the original requirement'}, idempotency_key='input')
        # This unit owns no graph coordinator. Fixture advances only the business
        # watermarks to exercise the ledger's independently refreshed snapshot.
        with self.db.transaction() as tx:
            tx.execute('UPDATE runs SET applied_input_seq=1,context_revision=1 WHERE id=?', (self.identity.run_id,))
            tx.commit()
        snapshot = await self.ledger.plan_snapshot(self.identity)
        self.assertIsNone(snapshot.plan)
        self.assertFalse(snapshot.accepted_step_ids)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_plans').fetchone()[0], 1)
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_plan_invalidations').fetchone()[0], 1)
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_acceptance_invalidations').fetchone()[0], 1)

    async def test_concurrent_loop_updates_use_one_cas_and_keep_replay_after_other_event(self):
        await self.plan()
        actors = [await self.adopt('actor', {'kind': 'step_candidate', 'rationale': f'Observation {i}', 'evidence_ids': []})
                  for i in range(2)]
        previous, policy = await self.ledger.loop_snapshot(self.identity)
        events = [LoopEvent(actor.source.model_step_id + ':actor', 'actor_round', 'inspect',
                            hashlib.sha256(actor.source.response_ref.encode()).hexdigest(),
                            self.current.sources.source_validity_digest, self.current.evidence_digest) for actor in actors]
        barrier = threading.Barrier(2)

        def write(event):
            barrier.wait(timeout=5)
            try:
                asyncio.run(self.ledger.persist_loop_update(self.identity, previous, record_loop_event(previous, event, policy)))
                return 'accepted'
            except AdmissionDenied as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, events))
        self.assertCountEqual(results, ['accepted', 'AGENT_LOOP_VERSION_CONFLICT'])
        current, _ = await self.ledger.loop_snapshot(self.identity)
        remaining = next(event for event in events if event not in current.events)
        await self.ledger.persist_loop_update(self.identity, current, record_loop_event(current, remaining, policy))
        current, _ = await self.ledger.loop_snapshot(self.identity)
        self.assertEqual(len(current.events), 2)
        await self.ledger.persist_loop_update(self.identity, current, record_loop_event(current, current.events[0], policy))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_loop_events').fetchone()[0], 2)

    async def test_unknown_observation_cannot_supply_loop_progress(self):
        await self.plan()
        with self.assertRaisesRegex(AdmissionDenied, 'AGENT_TOOL_GROUP_LEDGER_REQUIRED'):
            await self.ledger.observation_progress(self.identity, 'unknown_group', 'unknown_evidence')
        previous, policy = await self.ledger.loop_snapshot(self.identity)
        event = LoopEvent('unknown_evidence', 'observation', 'inspect', 'a' * 64, 'b' * 64, 'c' * 64)
        with self.assertRaisesRegex(AdmissionDenied, 'AGENT_LOOP_SOURCE_UNAVAILABLE'):
            await self.ledger.persist_loop_update(self.identity, previous, record_loop_event(previous, event, policy))

    async def test_sql_rejects_history_edits_and_unrecorded_counter_updates(self):
        await self.plan()
        for statement in ('DELETE FROM agent_plans', 'UPDATE agent_configurations SET created_at=created_at',
                          'DELETE FROM agent_plan_heads', 'UPDATE agent_loop_states SET version=version+1'):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as tx:
                    tx.execute(statement)
                    tx.commit()

    async def test_plan_registration_and_acceptance_race_preserves_single_head(self):
        decision, plan = await self.plan()
        # Exact replay is still valid when a later thread tries the same receipt;
        # stale alternate plans cannot replace the fixed current pointer.
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(asyncio.run, self.ledger.accept_plan(self.identity, decision, plan)) for _ in range(2)]
            self.assertEqual([future.result() for future in futures], [decision.proposal_ref] * 2)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM agent_plans').fetchone()[0], 1)
            self.assertEqual(connection.execute('SELECT generation FROM agent_plan_heads').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
