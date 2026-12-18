from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import timedelta
import json
import threading
import unittest

from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.human import HumanWaitService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import DrainEvidence, GraphPosition, TaskPosition, WaitEvidence, WaitPosition
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.scheduler import _stamp
from devflow.tools.validation import canonical_bytes
from tests.runtime.support import RuntimeFixture


class HumanFixture(RuntimeFixture):
    def setup_human(self):
        self.setup_runtime()
        self.identity = self.scheduler.schedule(self.new_run()["id"])
        self.human = HumanWaitService(self.scheduler, self.store)
        content = canonical_bytes({"operations": [{"path": "example.txt", "operation": "create",
            "before": {"exists": False, "sha256": None},
            "patch": "--- /dev/null\n+++ b/example.txt\n@@ -0,0 +1 @@\n+example\n"}]})
        self.arguments = self.store.publish_raw(self.identity.run_id, content)
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, self.arguments, kind="tool_arguments", created_at=_stamp(self.scheduler.clock()))
            tx.commit()
        display = self.store.publish_projection(self.identity.run_id, content, projection_rule_version=1,
                                               source_artifact_id=self.arguments.reference.artifact_id)
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, display, kind="approval_review", created_at=_stamp(self.scheduler.clock()))
            tx.commit()
        self.review = {"tool_name": "apply_patch", "tool_version": 1,
                       "arguments_hash": self.arguments.reference.sha256,
                       "arguments_display": {"mode": "reference", "content_ref": asdict(display.reference)},
                       "cwd": ".", "execution_policy_digest": self.service.configuration(self.identity.run_id)["execution_policy_digest"],
                       "policy_summary": "Review a prepared change; execution is unavailable.",
                       "permissions": [{"capability": "filesystem_write", "scope": "paths", "paths": ["example.txt"], "description": "Prepared file change"}],
                       "redaction_policy_version": "review-v1"}
        self.request = self.stage()

    def stage(self, request_id="request", call_id="call"):
        return self.human.stage_approval(self.identity, request_id=request_id, call_id=call_id,
                                        arguments_ref=self.arguments.reference, review=self.review,
                                        based_input_seq=0, context_revision=0)

    def decision(self, binding, decision="approve"):
        approval = self.human.get(self.identity, binding)
        run = self.service.get(self.identity.run_id)
        return {"decision": decision, "approval_revision": binding.revision,
                "expected_approval_version": approval["version"], "expected_run_version": run["version"]}

    def reserve_resume_segment(self, expected, intent, segment_id):
        request = {"expected": json.loads(encode_graph_document(expected)),
                   "intent": json.loads(encode_graph_document(intent))}
        return self.scheduler.reserve(self.identity, segment_id=segment_id, operation="resume", request=request,
            reservation_check=lambda tx: self.human.reserve_resume(tx, self.identity, intent, expected, segment_id))


class HumanTests(HumanFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_human()

    def boundary(self, checkpoint="root"):
        return GraphPosition(self.identity, checkpoint, ("human",),
                             (TaskPosition("task", "human", "", checkpoint),), (), "boundary")

    def record_segment(self, position, name, expected=None):
        request = {} if expected is None else {"expected": json.loads(encode_graph_document(expected))}
        reservation = self.scheduler.reserve(self.identity, segment_id=name,
                                             operation="start" if expected is None else "advance", request=request)
        self.scheduler.settle(reservation, position, DrainEvidence(self.identity, True, True, 0, 0, position.checkpoint_id))

    async def pending(self):
        binding = await self.human.prepare_wait(self.identity, self.request)
        origin = self.boundary()
        self.record_segment(origin, "origin")
        entry = await self.human.recheck_wait_entry(self.identity, self.request, binding, origin)
        target = WaitPosition(binding, "interrupt", "waiting", "", "task")
        waiting = GraphPosition(self.identity, "waiting", ("human",),
                                (TaskPosition("task", "human", "", "waiting"),), (target,), "human_wait")
        self.record_segment(waiting, "entered", origin)
        self.human.confirm_wait(self.identity, binding, WaitEvidence(binding, "entered", waiting, target), "entered")
        return binding, entry, waiting

    async def test_preparing_slot_idempotent_request_and_real_artifact(self):
        binding = await self.human.prepare_wait(self.identity, self.request)
        self.assertEqual(await self.human.prepare_wait(self.identity, self.request), binding)
        self.assertEqual(self.stage(), self.request)
        self.assertEqual(self.service.get(self.identity.run_id)["blocking_approval_id"], binding.wait_id)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_WAIT_SLOT_OCCUPIED"):
            await self.human.prepare_wait(self.identity, self.stage("request2", "call2"))
        with self.assertRaises(IdempotencyConflict):
            self.stage(call_id="other-call")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='approval.requested'").fetchone()[0], 0)
        self.assertEqual(self.human.get(self.identity, binding)["status"], "preparing")

    async def test_pending_requires_settled_exact_graph_evidence(self):
        binding = await self.human.prepare_wait(self.identity, self.request)
        origin = self.boundary()
        with self.assertRaisesRegex(AdmissionDenied, "WAIT_STOPPED_POSITION_REQUIRED"):
            await self.human.recheck_wait_entry(self.identity, self.request, binding, origin)
        with self.assertRaisesRegex(AdmissionDenied, "APPROVAL_NOT_PENDING"):
            self.human.decide(self.identity, binding, self.decision(binding), idempotency_key="early")

    async def test_decision_cas_race_receipt_and_one_intent(self):
        binding, _, _ = await self.pending()
        request = self.decision(binding)
        barrier = threading.Barrier(2)

        def decide(decision):
            barrier.wait(timeout=5)
            try:
                return self.human.decide(self.identity, binding, {**request, "decision": decision}, idempotency_key=decision)
            except AdmissionDenied as error:
                return error.code

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(decide, ("approve", "deny")))
        winner = next(item for item in results if isinstance(item, dict))
        decision = winner["approval"]["decision"]
        self.assertEqual(self.human.decide(self.identity, binding, {**request, "decision": decision}, idempotency_key=decision), winner)
        with self.assertRaises(IdempotencyConflict):
            self.human.decide(self.identity, binding, {**request, "decision": "deny" if decision == "approve" else "approve"}, idempotency_key=decision)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 1)
        self.assertEqual(self.service.get(self.identity.run_id)["blocking_approval_id"], binding.wait_id)

    async def test_public_decision_admission_is_only_required_for_new_receipts(self):
        binding, _, _ = await self.pending()
        request = self.decision(binding)

        def deny(tx):
            raise AdmissionDenied("CONTROL_DENIED")

        with self.assertRaisesRegex(AdmissionDenied, "CONTROL_DENIED"):
            self.human.decide(self.identity, binding, request, idempotency_key="decision", admit=deny)
        response = self.human.decide(self.identity, binding, request, idempotency_key="decision")
        self.assertEqual(self.human.decide(self.identity, binding, request, idempotency_key="decision", admit=deny),
                         response)

    async def test_paused_decision_persists_but_resume_rejected(self):
        binding, _, waiting = await self.pending()
        self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "pause", "pause"))
        self.human.decide(self.identity, binding, self.decision(binding), idempotency_key="decision")
        intent = self.human.pending_intent(self.identity, binding)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            self.reserve_resume_segment(waiting, intent, "resume")
        self.assertEqual(self.service.get(self.identity.run_id)["pause_status"], "requested")

    async def test_decision_receipt_survives_ownership_changes_and_terminal_claim_release(self):
        binding, _, _ = await self.pending()
        request = self.decision(binding)
        response = self.human.decide(self.identity, binding, request, idempotency_key="decision")
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='recovering',execution_epoch=execution_epoch+1,worker_id='replacement' WHERE id=?",
                       (self.identity.run_id,))
            tx.commit()
        self.assertEqual(self.human.decide(self.identity, binding, request, idempotency_key="decision"), response)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=? WHERE id=?",
                       (_stamp(self.scheduler.clock()), self.identity.run_id))
            tx.execute("DELETE FROM workspace_claims WHERE run_id=?", (self.identity.run_id,))
            tx.commit()
        self.health.storage_fault("TEST_STORAGE_FAULT")
        self.assertEqual(self.human.decide(self.identity, binding, request, idempotency_key="decision"), response)
        with self.assertRaises(IdempotencyConflict):
            self.human.decide(self.identity, binding, {**request, "decision": "deny"}, idempotency_key="decision")
        for identity, target in ((replace(self.identity, run_id="another"), binding),
                                 (replace(self.identity, graph_thread_id="another"), binding),
                                 (self.identity, replace(binding, kind="question")),
                                 (self.identity, replace(binding, revision=binding.revision + 1))):
            with self.subTest(identity=identity, binding=target), self.assertRaisesRegex(AdmissionDenied, "WAIT_BINDING_CONFLICT"):
                self.human.decide(identity, target, request, idempotency_key="decision")
        with self.assertRaises(AdmissionDenied):
            self.human.decide(self.identity, binding, request, idempotency_key="new")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 1)

    async def test_guidance_after_approval_preserves_original_decision_intent(self):
        binding, _, _ = await self.pending()
        self.human.decide(self.identity, binding, self.decision(binding), idempotency_key="decision")
        original = self.human.pending_intent(self.identity, binding)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.identity.run_id,))
            tx.commit()
        self.human.reconcile_control(self.identity, binding)
        projection = self.human.get(self.identity, binding)
        self.assertEqual((projection["status"], projection["decision"]), ("invalidated", "approve"))
        self.assertEqual(self.human.pending_intent(self.identity, binding), original)

    async def test_entered_withdrawal_is_not_reclassified_unentered(self):
        binding, entry, waiting = await self.pending()
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.identity.run_id,))
            tx.commit()
        self.human.reconcile_control(self.identity, binding)
        self.assertEqual(await self.human.inspect_wait_entry(self.identity, entry, waiting), entry)
        self.assertEqual(self.human.pending_intent(self.identity, binding).kind, "refresh")
        with self.assertRaises(AdmissionDenied):
            await self.human.settle_unentered_wait(self.identity, replace(entry, outcome="withdrawn_unentered"))

    async def test_recovering_rejects_decision_and_cancel_retains_slot(self):
        binding, _, _ = await self.pending()
        request = self.decision(binding)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='recovering' WHERE id=?", (self.identity.run_id,))
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "APPROVAL_NOT_PENDING"):
            self.human.decide(self.identity, binding, request, idempotency_key="decision")
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET cancel_requested_at=? WHERE id=?", (_stamp(self.scheduler.clock()), self.identity.run_id))
            tx.commit()
        self.human.reconcile_control(self.identity, binding)
        self.assertEqual(self.service.get(self.identity.run_id)["status"], "recovering")
        self.assertEqual(self.human.pending_intent(self.identity, binding).kind, "withdraw")
        self.assertEqual(self.service.get(self.identity.run_id)["blocking_approval_id"], binding.wait_id)

    async def test_integer_decision_and_argument_binding_rejected(self):
        binding, _, _ = await self.pending()
        with self.assertRaises(ValueError):
            self.human.decide(self.identity, binding, {**self.decision(binding), "approval_revision": 1.0}, idempotency_key="float")
        with self.assertRaisesRegex(AdmissionDenied, "APPROVAL_ARGUMENTS_MISMATCH"):
            self.human.stage_approval(self.identity, request_id="new", call_id="new", arguments_ref=self.arguments.reference,
                                     review={**self.review, "arguments_hash": "0" * 64}, based_input_seq=0, context_revision=0)

    async def test_expiry_is_durable_and_decision_never_reopens(self):
        deadline = self.scheduler.clock() + timedelta(seconds=5)
        request = self.human.stage_approval(self.identity, request_id="expiring", call_id="expiring",
            arguments_ref=self.arguments.reference, review=self.review, based_input_seq=0, context_revision=0,
            expires_at=_stamp(deadline))
        self.request = request
        binding, _, _ = await self.pending()
        self.scheduler.clock = lambda: deadline
        with self.assertRaisesRegex(AdmissionDenied, "APPROVAL_EXPIRED"):
            self.human.decide(self.identity, binding, self.decision(binding), idempotency_key="late")
        self.human.reconcile_control(self.identity, binding)
        self.assertEqual(self.human.get(self.identity, binding)["status"], "expired")
        self.assertEqual(self.human.pending_intent(self.identity, binding).kind, "refresh")

    async def test_wrong_original_entry_position_cannot_confirm_wait(self):
        binding = await self.human.prepare_wait(self.identity, self.request)
        origin = self.boundary()
        self.record_segment(origin, "origin")
        await self.human.recheck_wait_entry(self.identity, self.request, binding, origin)
        with self.assertRaisesRegex(AdmissionDenied, "WAIT_ORIGINAL_POSITION_REQUIRED"):
            await self.human.recheck_wait_entry(self.identity, self.request, binding, self.boundary("another"))

    async def test_new_input_in_confirmation_window_invalidates_original_approval(self):
        binding, _, waiting = await self.pending()
        self.human.decide(self.identity, binding, self.decision(binding), idempotency_key="decision")
        intent = self.human.pending_intent(self.identity, binding)
        reservation = self.reserve_resume_segment(waiting, intent, "resume")
        consumed = self.boundary("consumed")
        self.scheduler.settle(reservation, consumed, DrainEvidence(self.identity, True, True, 0, 0, "consumed"))
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.identity.run_id,))
            tx.commit()
        self.human.confirm_wait(self.identity, binding, WaitEvidence(binding, "consumed", consumed, intent_id=intent.intent_id), "resume")
        approval = self.human.get(self.identity, binding)
        self.assertEqual((approval["status"], approval["decision"]), ("invalidated", "approve"))
        self.assertIsNone(self.service.get(self.identity.run_id)["blocking_approval_id"])


if __name__ == "__main__":
    unittest.main()
