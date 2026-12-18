"""Loop-only retry receipts; the focused graph positions are explicit fixtures."""

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.runtime.model_retry import ModelRetryService
from devflow.runtime.models import ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.application.runs.graph import DrainEvidence, GraphPosition, TaskPosition
from devflow.application.common.errors import StorageError
from tests.runtime import test_attempt_gateway as support


setUpModule = support.setUpModule


class LoopRetryReceiptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = support.AttemptGatewayTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.setUp()
        self.f, self.s = f, f.s
        f.seed_retired_history()
        # Focused receipt fixture; full AgentSourceService is exercised by the driver tests.
        self.sources = SimpleNamespace(scheduler=f.s.scheduler, source_check=f.s.sources.source_check)
        self.service = ModelRetryService(f.gateway, self.sources, checkpoint_check=self.checkpoint)
        self.number = 0

    async def asyncSetUp(self):
        await self.f.asyncSetUp()
        self.f.response_kind = "retry"
        self.outcome = await self.f.gateway.request_once(self.s.identity, self.f.step)
        self.assertEqual(self.outcome.kind, "retry_wait")
        self.position = GraphPosition(self.s.identity, "retry_root_0", ("model_call",),
            (TaskPosition("root_task", "model_call", "", "retry_root_0"),
             TaskPosition("model_task", "retry_gate", "model:root_task", "retry_child_0")), (), "boundary")
        reserved = self.s.scheduler.reserve(self.s.identity, segment_id="retry_start", operation="start", request={})
        self.settle(reserved)

    async def checkpoint(self, identity, step, outcome):
        self.assertEqual((identity, step, outcome), (self.s.identity, self.f.step, self.outcome))
        return self.position

    def settle(self, reserved):
        self.s.scheduler.settle(reserved, self.position, DrainEvidence(
            self.s.identity, True, True, 0, 0, self.position.checkpoint_id))

    def reserve(self):
        self.number += 1
        return self.s.scheduler.reserve(self.s.identity, segment_id=f"retry_advance_{self.number}",
            operation="advance", request={"expected": loads(encode_graph_document(self.position))})

    def receipts(self):
        with self.s.db.snapshot() as db:
            return [dict(row) for row in db.execute("SELECT * FROM command_receipts WHERE scope LIKE 'model_retry:%' ORDER BY rowid")]

    async def resolve(self):
        return await self.service.resolve_model_retry(self.s.identity, self.f.step, self.outcome)

    def poll(self):
        return self.service.should_advance(self.position, self.f.step, self.outcome)

    async def test_attempt_101_wait_ready_replay_reuses_step_and_original_preparation(self):
        self.assertTrue(self.poll())
        reserved = self.reserve()
        first = await self.resolve()
        self.assertEqual(first.disposition, "wait")
        before = self.f.facts()
        with patch.object(self.f.gateway, "clock", side_effect=AssertionError("Replayed decision read time")):
            self.assertEqual(await self.resolve(), first)
        self.assertEqual(self.f.facts(), before)
        self.position = replace(self.position, checkpoint_id="retry_root_1", tasks=(
            TaskPosition("root_task", "model_call", "", "retry_root_1"),
            TaskPosition("model_task", "retry_gate", "model:root_task", "retry_child_1")))
        self.settle(reserved)
        self.service = ModelRetryService(self.f.gateway, self.sources, checkpoint_check=self.checkpoint)
        before = self.f.facts()
        self.assertFalse(self.poll())
        self.assertFalse(self.poll())
        self.assertEqual(self.f.facts(), before)
        with self.s.db.snapshot() as db:
            original = dict(db.execute("SELECT * FROM model_attempts WHERE id=?", (self.outcome.attempt_id,)).fetchone())
        self.assertEqual(original["attempt_no"], 101)
        self.s.now = datetime.fromisoformat(original["retry_at"].replace("Z", "+00:00"))
        self.assertTrue(self.poll())
        self.reserve()
        ready = await self.resolve()
        self.assertEqual((ready.disposition, ready.original_outcome, ready.step), ("ready", self.outcome, self.f.step))
        self.f.response_kind = "complete"
        accepted = await self.f.gateway.request_once(self.s.identity, self.f.step)
        self.assertEqual(accepted.kind, "accepted")
        with self.s.db.snapshot() as db:
            self.assertEqual(dict(db.execute("SELECT * FROM model_attempts WHERE id=?", (self.outcome.attempt_id,)).fetchone()), original)
            self.assertEqual(db.execute("SELECT attempt_no FROM model_attempts WHERE id=?", (accepted.attempt_id,)).fetchone()[0], 102)
        self.assertEqual(self.f.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(self.f.accounting()["consumed"]["model_attempts"], 102)
        self.assertEqual([loads(row["response_body"])["resolution"]["disposition"] for row in self.receipts()], ["wait", "ready"])
        self.assertEqual((len(self.f.sent), len(self.f.f.credentials.bindings)), (2, 2))

    async def test_missing_original_preparation_faults_even_for_committed_retry_replay(self):
        self.reserve()
        await self.resolve()
        with self.s.db.transaction() as tx:
            tx.execute("DELETE FROM command_receipts WHERE scope=?", ("logical_step:" + self.s.identity.run_id,))
            tx.commit()
        before = self.receipts()
        with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
            await self.resolve()
        self.assertEqual(self.s.health.snapshot().status, "storage_fault")
        self.assertEqual(self.receipts(), before)
        self.assertEqual(len(self.f.sent), 1)

    async def test_missing_account_cannot_be_bypassed_by_input_supersession(self):
        self.reserve()
        with self.s.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.s.identity.run_id,))
            tx.execute("DELETE FROM budget_accounts WHERE run_id=?", (self.s.identity.run_id,))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "MODEL_RETRY_BUDGET_MISSING"):
            await self.resolve()
        self.assertEqual(self.s.health.snapshot().status, "storage_fault")
        self.assertEqual(self.receipts(), [])
        with self.s.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT status FROM model_steps WHERE id=?", (self.f.step.model_step_id,)).fetchone()[0], "retry_wait")
        self.assertEqual(len(self.f.sent), 1)

    async def test_explicit_mode_and_representation_bounds_remain_required(self):
        with patch.object(self.f.gateway, "protocol", ModelProtocol.GENERIC_V2):
            with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETRY_GRAPH_UNSUPPORTED"):
                self.poll()
        wrong = replace(self.position, identity=replace(self.s.identity,
            graph_version=CONTROLLED_RUN_GRAPH_VERSION, state_schema_version=CONTROLLED_RUN_STATE_VERSION))
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETRY_GRAPH_UNSUPPORTED"):
            self.service.should_advance(wrong, self.f.step, self.outcome)
        for column in ("model_attempts", "consumed_tokens", "active_seconds"):
            with self.subTest(column=column), self.s.db.transaction() as tx:
                # Rollback-only capacity probe, not a fabricated production bill.
                tx.execute(f"UPDATE budget_accounts SET {column}=? WHERE run_id=?", (9007199254740991, self.s.identity.run_id))
                step, attempt, _ = self.service._facts(tx, self.s.identity, self.f.step, self.outcome)
                with self.assertRaisesRegex(AdmissionDenied, "MODEL_ACCOUNTING_CAPACITY_EXCEEDED"):
                    self.service._decision(tx, self.s.identity, step, attempt)
        self.assertEqual(self.s.health.snapshot().status, "healthy")
        self.assertEqual(self.receipts(), [])
        self.assertEqual(len(self.f.sent), 1)
