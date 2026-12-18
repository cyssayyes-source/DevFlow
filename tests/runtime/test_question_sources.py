"""Actual adopted questions recheck source authority at every publication boundary."""

from dataclasses import asdict
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.human import HumanWaitService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.runtime.role_candidates import RoleCandidateService
from tests.agent.test_human import compile_root
from tests.runtime import test_agent_sources as source_support


class QuestionSourceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture = source_support.AgentSourceTests("test_four_actual_roles_keep_original_plan_and_current_evidence")
        f = self.fixture
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        f.setUp()
        f.roles = RoleCandidateService(f.scheduler, f.store, context=f.sources.role_context,
            source_check=f.sources.source_check, question_source_check=f.sources.question_source_check)
        self.human = HumanWaitService(f.scheduler, f.store, question_source_check=f.roles.question_check)
        self.serial = 0

    async def asyncSetUp(self):
        await self.fixture.asyncSetUp()
        self.decision = await self.fixture.adopt_role("planner", {"kind": "ask_question",
            "prompt": "Choose the target", "response_schema": {"type": "object", "additionalProperties": False,
                "required": ["target"], "properties": {"target": {"type": "string", "title": "Target",
                    "minLength": 1, "maxLength": 40}}}, "allow_skip": True})

    def stage(self, **changes):
        f = self.fixture
        with f.db.transaction() as tx:
            content = f.roles.question_content(tx, f.identity, self.decision)
        kwargs = {key: content[key] for key in ("question_key", "prompt", "response_schema", "allow_skip")}
        kwargs.update(request_id="registered_question", based_input_seq=0, context_revision=0, source=self.decision)
        kwargs.update(changes)
        return self.human.stage_question(f.identity, **kwargs)

    def revoke(self):
        f = self.fixture
        source = self.decision.source.basis.sources.sources[-1]
        with f.db.transaction() as tx:
            f.sources.invalidate(tx, run_id=f.identity.run_id, source_id=source.source_id,
                expected_validity_version=source.validity_version, status="stale", reason="source_revoked",
                actor="runtime", server_now=f.now)
            tx.commit()

    def count(self, table):
        with self.fixture.db.snapshot() as db:
            return db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def event_count(self):
        with self.fixture.db.snapshot() as db:
            return db.execute("SELECT count(*) FROM run_events WHERE type='question.requested'").fetchone()[0]

    async def open_question(self):
        f = self.fixture
        request = self.stage()
        saver = await self.enterAsyncContext(open_checkpoint_store(f.root / "question.sqlite3"))
        self.coordinator = GraphCoordinator(f.scheduler, lambda identity:
            DurableGraphAdapter(compile_root(saver, self.human), saver, identity), human=self.human)
        position = await self.coordinator.start(f.identity, "question_start", {
            "identity": asdict(f.identity), "wait_request": asdict(request),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        return await self.advance(position)

    async def advance(self, position):
        self.serial += 1
        return await self.coordinator.advance(position, "question_segment_" + str(self.serial))

    async def pending(self):
        position = await self.open_question()
        waiting = await self.advance(position)
        self.assertEqual(waiting.kind, "human_wait")
        self.binding = waiting.waits[0].binding
        self.assertEqual(self.human.get(self.fixture.identity, self.binding)["status"], "pending")
        return waiting

    def answer(self):
        document = self.human.get(self.fixture.identity, self.binding)
        return {"question_revision": self.binding.revision, "expected_question_version": document["version"],
                "disposition": "submitted", "values": {"target": "chosen"}}

    async def test_exact_candidate_and_publication_recheck(self):
        with self.assertRaisesRegex(AdmissionDenied, "QUESTION_SOURCE_MISMATCH"):
            self.stage(prompt="Changed after model adoption")
        self.assertEqual(self.count("question_proposals"), 0)
        original = self.fixture.store.publish_raw

        def revoke_before_registration(*args, **kwargs):
            record = original(*args, **kwargs)
            self.revoke()
            return record
        with patch.object(self.fixture.store, "publish_raw", side_effect=revoke_before_registration):
            with self.assertRaises(AdmissionDenied):
                self.stage()
        self.assertEqual(self.count("question_proposals"), 0)
        self.assertEqual(self.count("question_candidate_sources"), 0)

    async def test_rebuild_requires_original_verifier_and_preparation_rechecks(self):
        f = self.fixture
        request = self.stage()
        self.assertEqual(self.stage(), request)
        with self.assertRaisesRegex(AdmissionDenied, "QUESTION_SOURCE_VERIFIER_REQUIRED"):
            await HumanWaitService(f.scheduler, f.store).prepare_wait(f.identity, request)
        self.revoke()
        rebuilt = HumanWaitService(f.scheduler, f.store, question_source_check=f.roles.question_check)
        with self.assertRaises(AdmissionDenied):
            await rebuilt.prepare_wait(f.identity, request)
        self.assertEqual(self.count("questions"), 0)

    async def test_revocation_before_entry_uses_real_unentered_retirement(self):
        prepared = await self.open_question()
        self.revoke()
        position = await self.advance(prepared)
        with self.fixture.db.snapshot() as db:
            row = db.execute("SELECT status,entry_outcome,settled FROM questions").fetchone()
            self.assertEqual((row["status"], row["entry_outcome"]), ("withdrawn", "withdrawn_unentered"))
        self.assertFalse(position.waits)
        self.assertEqual(self.event_count(), 0)
        for _ in range(3):
            with self.fixture.db.snapshot() as db:
                if db.execute("SELECT settled FROM questions").fetchone()[0]:
                    break
            position = await self.advance(position)
        with self.fixture.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT settled FROM questions").fetchone()[0], 1)
            self.assertIsNone(db.execute("SELECT blocking_question_id FROM runs").fetchone()[0])

    async def test_revocation_after_real_interrupt_prevents_pending_publication(self):
        prepared = await self.open_question()
        confirm = self.human.confirm_wait

        def revoke_then_confirm(*args, **kwargs):
            self.revoke()
            confirm(*args, **kwargs)
        with patch.object(self.human, "confirm_wait", side_effect=revoke_then_confirm):
            waiting = await self.advance(prepared)
        binding = waiting.waits[0].binding
        self.assertEqual(self.human.get(self.fixture.identity, binding)["status"], "withdrawn")
        self.assertEqual(self.human.pending_intent(self.fixture.identity, binding).kind, "withdraw")
        self.assertEqual(self.event_count(), 0)

    async def test_answer_rechecks_and_keeps_withdrawal_and_denial_receipt_atomic(self):
        await self.pending()
        command = self.answer()
        self.revoke()
        for _ in range(2):
            with self.assertRaises(AdmissionDenied):
                self.human.answer(self.fixture.identity, self.binding, command, idempotency_key="answer")
            self.human = HumanWaitService(self.fixture.scheduler, self.fixture.store,
                question_source_check=self.fixture.roles.question_check)
        self.assertEqual(self.count("run_input_entries"), 0)
        self.assertEqual(self.human.get(self.fixture.identity, self.binding)["status"], "withdrawn")
        self.assertEqual(self.count("question_resume_intents"), 1)

    async def test_pause_allows_answer_and_committed_receipt_survives_later_revocation(self):
        await self.pending()
        f = self.fixture
        f.scheduler.set_pause(PauseCommand(f.identity.run_id, 0, "question_pause", "pause"))
        command = self.answer()
        result = self.human.answer(f.identity, self.binding, command, idempotency_key="answer")
        self.revoke()
        self.assertEqual(self.human.answer(f.identity, self.binding, command, idempotency_key="answer"), result)
        self.assertEqual(self.count("run_input_entries"), 1)
        self.assertEqual(self.count("question_resume_intents"), 1)
