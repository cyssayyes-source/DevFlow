"""Retry receipt transactions with real model attempts and an admitted graph fixture."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.model_retry import ModelRetryService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.application.runs.graph import DrainEvidence, GraphPosition, TaskPosition
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_models as fixture


class RetryReceiptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = fixture.ModelGatewayTests("test_completed_response_reused_after_restart_without_second_request")
        f = self.f
        f.addCleanup = self.addCleanup
        original_prepare = None

        def setup_runtime():
            nonlocal original_prepare
            fixture.RuntimeFixture.setup_runtime(f)
            original_prepare = f.service.prepare

            def prepare(*args, **kwargs):
                kwargs.update(graph_version=CONTROLLED_RUN_GRAPH_VERSION,
                              state_schema_version=CONTROLLED_RUN_STATE_VERSION)
                return original_prepare(*args, **kwargs)

            f.service.prepare = prepare

        f.setup_runtime = setup_runtime
        f.setUp()
        f.scheduler.clock = lambda: f.now
        self.sources = SimpleNamespace(scheduler=f.scheduler, source_check=f.source_check)
        self.service = ModelRetryService(f.gateway, self.sources, checkpoint_check=self.checkpoint)
        self.number = 0

    async def checkpoint(self, identity, step, outcome):
        # Unit-only graph proof; actual saver checks live in the agent tests.
        self.assertEqual((identity, step, outcome), (self.f.identity, self.f.prepared, self.outcome))
        return self.position

    async def asyncSetUp(self):
        self.f.error = "MODEL_RATE_LIMITED"
        self.outcome = await self.f.gateway.request_once(self.f.identity, self.f.prepared)
        self.assertEqual(self.outcome.kind, "retry_wait")
        self.position = GraphPosition(self.f.identity, "root_retry_0", ("model_call",),
            (TaskPosition("root_task", "model_call", "", "root_retry_0"),
             TaskPosition("model_task", "retry_gate", "model:root_task", "child_retry_0")), (), "boundary")
        start = self.f.scheduler.reserve(self.f.identity, segment_id="start_retry_fixture", operation="start", request={})
        self.settle(start, self.position)

    def settle(self, reservation, position):
        self.f.scheduler.settle(reservation, position, DrainEvidence(
            position.identity, True, True, 0, 0, position.checkpoint_id))

    def reserve(self):
        self.number += 1
        return self.f.scheduler.reserve(self.f.identity, segment_id="retry_fixture_" + str(self.number),
            operation="advance", request={"expected": loads(encode_graph_document(self.position))})

    def receipts(self):
        with self.f.db.snapshot() as db:
            return [dict(row) for row in db.execute("SELECT * FROM command_receipts WHERE scope LIKE 'model_retry:%'")]

    async def resolve(self):
        return await self.service.resolve_model_retry(self.f.identity, self.f.prepared, self.outcome)

    def facts(self, tx):
        return self.service._facts(tx, self.f.identity, self.f.prepared, self.outcome)

    def corrupt_storage(self, tx, table):
        # Bypass immutable guards only in this test's disposable fixture database.
        for row in tx.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name=?", (table,)).fetchall():
            tx.execute('DROP TRIGGER "' + row[0].replace('"', '""') + '"')

    async def test_retired_unknown_fallback_requires_exact_retirement(self):
        with self.f.db.transaction() as tx:
            _, attempt, _ = self.facts(tx)
            self.assertEqual(attempt["status"], "unknown")
            self.assertIsNotNone(attempt["local_retirement_ref"])
        for sql in (
            "UPDATE model_attempts SET local_retirement_ref=NULL",
            "UPDATE model_retirements SET worker_id='foreign_worker'",
            "UPDATE model_retirements SET execution_epoch=2",
        ):
            with self.subTest(sql=sql), self.f.db.transaction() as tx:
                self.corrupt_storage(tx, "model_retirements")
                tx.execute(sql)
                with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETIREMENT_UNVERIFIED"):
                    self.facts(tx)
        self.assertTrue(self.service.should_advance(self.position, self.f.prepared, self.outcome))
        self.assertEqual(self.receipts(), [])
        self.assertEqual(len(self.f.providers), 1)

    async def test_persisted_attempt_must_match_full_original_request_and_result(self):
        mutations = (
            ("request", lambda value: value["step"].update(max_output_tokens=99)),
            ("request", lambda value: value.update(request_id="foreign_request")),
            ("result", lambda value: value.update(attempt_no=2)),
            ("result", lambda value: value.update(status="failed")),
        )
        for column, mutate in mutations:
            with self.subTest(column=column, mutate=mutate), self.f.db.transaction() as tx:
                self.corrupt_storage(tx, "model_attempts")
                value = loads(tx.execute(f"SELECT {column} FROM model_attempts").fetchone()[0])
                mutate(value)
                tx.execute(f"UPDATE model_attempts SET {column}=?", (canonical_bytes(value).decode(),))
                with self.assertRaisesRegex(StorageError, "MODEL_RETRY_ATTEMPT_CORRUPT"):
                    self.facts(tx)
        with self.f.db.transaction() as tx:
            self.corrupt_storage(tx, "model_steps")
            tx.execute("UPDATE model_steps SET input_bound=input_bound+1")
            with self.assertRaisesRegex(StorageError, "MODEL_RETRY_ATTEMPT_CORRUPT"):
                self.facts(tx)
        self.assertEqual(self.receipts(), [])

    async def test_receipt_types_and_identity_are_strict(self):
        self.reserve()
        await self.resolve()
        original = loads(self.receipts()[0]["response_body"])
        mutations = (
            lambda body: body["request"]["identity"].update(execution_epoch=True),
            lambda body: body["facts"]["retirement"].update(provider_closed=True),
            lambda body: body["resolution"]["identity"].update(execution_epoch=True),
            lambda body: body["resolution"]["step"].update(input_ref="foreign_input"),
            lambda body: body["resolution"].update(disposition=[]),
            lambda body: body.update(reason="MODEL_CONTEXT_SUPERSEDED"),
        )
        for mutate in mutations:
            with self.subTest(mutate=mutate), self.f.db.transaction() as tx:
                body = deepcopy(original)
                mutate(body)
                tx.execute("UPDATE command_receipts SET response_body=? WHERE scope LIKE 'model_retry:%'",
                           (canonical_bytes(body).decode(),))
                _, _, facts = self.facts(tx)
                with self.assertRaisesRegex(StorageError, "MODEL_RETRY_RECEIPT_CORRUPT"):
                    self.service._prior(tx, original["request"], facts)

    async def test_internal_receipt_hash_mismatch_faults_during_replay(self):
        self.reserve()
        await self.resolve()
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET request_hash=? WHERE scope LIKE 'model_retry:%'", ("0" * 64,))
            tx.commit()
        before = self.receipts()
        with self.assertRaisesRegex(StorageError, "MODEL_RETRY_RECEIPT_CORRUPT") as raised:
            await self.resolve()
        self.assertNotIsInstance(raised.exception, IdempotencyConflict)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(self.receipts(), before)
        self.assertEqual(len(self.f.providers), 1)

    async def test_internal_receipt_hash_mismatch_faults_at_later_checkpoint(self):
        reservation = self.reserve()
        await self.resolve()
        self.position = replace(self.position, checkpoint_id="root_retry_1", tasks=(
            TaskPosition("root_task", "model_call", "", "root_retry_1"),
            TaskPosition("model_task", "retry_gate", "model:root_task", "child_retry_1")))
        self.settle(reservation, self.position)
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET request_hash=? WHERE scope LIKE 'model_retry:%'", ("0" * 64,))
            tx.commit()
        before = self.receipts()
        with self.assertRaisesRegex(StorageError, "MODEL_RETRY_RECEIPT_CORRUPT"):
            self.service.should_advance(self.position, self.f.prepared, self.outcome)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(self.receipts(), before)
        self.assertEqual(len(self.f.providers), 1)

    async def test_persisted_model_documents_reject_nonobject_and_invalid_schema(self):
        for table, column, code in (
            ("model_steps", "request", "MODEL_RETRY_STEP_CORRUPT"),
            ("model_attempts", "request", "MODEL_RETRY_ATTEMPT_CORRUPT"),
            ("model_attempts", "result", "MODEL_RETRY_ATTEMPT_CORRUPT"),
        ):
            for document in ("[]", "null", "{}"):
                with self.subTest(table=table, column=column, document=document), self.f.db.transaction() as tx:
                    self.corrupt_storage(tx, table)
                    tx.execute(f"UPDATE {table} SET {column}=?", (document,))
                    with self.assertRaisesRegex(StorageError, code):
                        self.facts(tx)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(len(self.f.providers), 1)

    async def test_corrupt_stored_step_faults_public_polling(self):
        with self.f.db.transaction() as tx:
            self.corrupt_storage(tx, "model_steps")
            tx.execute("UPDATE model_steps SET request='[]'")
            tx.commit()
        with self.assertRaisesRegex(StorageError, "MODEL_RETRY_STEP_CORRUPT"):
            self.service.should_advance(self.position, self.f.prepared, self.outcome)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(self.receipts(), [])
        self.assertEqual(len(self.f.providers), 1)

    async def test_corrupt_stored_attempt_faults_public_resolution(self):
        self.reserve()
        with self.f.db.transaction() as tx:
            self.corrupt_storage(tx, "model_attempts")
            tx.execute("UPDATE model_attempts SET result='[]'")
            tx.commit()
        with self.assertRaisesRegex(StorageError, "MODEL_RETRY_ATTEMPT_CORRUPT"):
            await self.resolve()
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(self.receipts(), [])
        self.assertEqual(len(self.f.providers), 1)

    async def test_invalid_caller_step_does_not_fault_storage(self):
        status = self.f.health.snapshot().status
        for prepared in (
            replace(self.f.prepared, model_step_id="missing_step"),
            replace(self.f.prepared, input_ref="foreign_input"),
        ):
            with self.subTest(prepared=prepared), self.assertRaisesRegex(AdmissionDenied, "MODEL_STEP_BINDING_MISMATCH"):
                self.service.should_advance(self.position, prepared, self.outcome)
            self.assertEqual(self.f.health.snapshot().status, status)
        self.assertTrue(self.service.should_advance(self.position, self.f.prepared, self.outcome))
        self.assertEqual(self.receipts(), [])
        self.assertEqual(len(self.f.providers), 1)

    async def test_later_checkpoint_rejects_corrupt_wait_receipt(self):
        reservation = self.reserve()
        await self.resolve()
        self.position = replace(self.position, checkpoint_id="root_retry_1", tasks=(
            TaskPosition("root_task", "model_call", "", "root_retry_1"),
            TaskPosition("model_task", "retry_gate", "model:root_task", "child_retry_1")))
        self.settle(reservation, self.position)
        with self.f.db.transaction() as tx:
            retry_at = tx.execute("SELECT retry_at FROM model_attempts").fetchone()[0]
            body = loads(self.receipts()[0]["response_body"])
            body["facts"]["retirement"]["provider_closed"] = True
            tx.execute("UPDATE command_receipts SET response_body=? WHERE scope LIKE 'model_retry:%'",
                       (canonical_bytes(body).decode(),))
            tx.commit()
        self.f.now = datetime.fromisoformat(retry_at.replace("Z", "+00:00"))
        with self.assertRaisesRegex(StorageError, "MODEL_RETRY_RECEIPT_CORRUPT"):
            self.service.should_advance(self.position, self.f.prepared, self.outcome)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(len(self.receipts()), 1)
        self.assertEqual(len(self.f.providers), 1)

    async def test_resolution_requires_original_active_proof_and_reserved_position(self):
        service = ModelRetryService(self.f.gateway, self.sources)
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETRY_VERIFIER_REQUIRED"):
            await service.resolve_model_retry(self.f.identity, self.f.prepared, self.outcome)
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETRY_GRAPH_ORIGIN_REQUIRED"):
            await self.resolve()
        self.reserve()
        other = replace(self.position, checkpoint_id="other", tasks=(
            TaskPosition("other_task", "retry_gate", "", "other"),))

        async def wrong_origin(*args):
            return other

        service = ModelRetryService(self.f.gateway, self.sources, checkpoint_check=wrong_origin)
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETRY_GRAPH_ORIGIN_REQUIRED"):
            await service.resolve_model_retry(self.f.identity, self.f.prepared, self.outcome)
        self.assertEqual(self.receipts(), [])

    async def test_exhausted_budget_precedes_input_or_source_supersession(self):
        with self.f.db.snapshot() as db:
            limits = loads(db.execute("SELECT budget_limits FROM run_configurations WHERE run_id=?",
                                     (self.f.run["id"],)).fetchone()[0])
        exhausted = (
            ("model_attempts", limits["max_model_attempts"]),
            ("consumed_tokens", limits["max_total_tokens"]),
            ("active_seconds", limits["max_active_seconds"]),
        )
        for change in ("input", "source"):
            for column, value in exhausted:
                with self.subTest(change=change, budget=column), self.f.db.transaction() as tx:
                    tx.execute(f"UPDATE budget_accounts SET {column}=? WHERE run_id=?", (value, self.f.run["id"]))
                    if change == "input":
                        tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.f.run["id"],))
                    step, attempt, _ = self.facts(tx)
                    with patch.object(self.sources, "source_check", side_effect=AdmissionDenied("CONTEXT_SOURCE_EXPIRED")):
                        with self.assertRaisesRegex(AdmissionDenied, "MODEL_BUDGET_EXHAUSTED"):
                            self.service._decision(tx, self.f.identity, step, attempt)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(len(self.f.providers), 1)

    async def test_missing_budget_during_input_change_faults_without_supersession(self):
        self.reserve()
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.f.run["id"],))
            tx.execute("DELETE FROM budget_accounts WHERE run_id=?", (self.f.run["id"],))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "MODEL_RETRY_BUDGET_MISSING"):
            await self.resolve()
        self.assertEqual(self.receipts(), [])
        with self.f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT status FROM model_steps").fetchone()[0], "retry_wait")
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(len(self.f.providers), 1)

    async def test_decision_commit_replay_ignores_later_control_and_preserves_retired_facts(self):
        self.reserve()
        decision = await self.resolve()
        self.assertEqual(decision.disposition, "wait")
        before = self.receipts()
        self.f.scheduler.set_pause(PauseCommand(self.f.run["id"], 0, "pause-after-receipt", "pause"))
        rebuilt = ModelRetryService(self.f.gateway, self.sources, checkpoint_check=self.checkpoint)
        with patch.object(self.f.gateway, "clock", side_effect=AssertionError("Replay read clock")), \
                patch.object(self.f.gateway, "_current", side_effect=AssertionError("Replay reauthorized")):
            self.assertEqual(await rebuilt.resolve_model_retry(self.f.identity, self.f.prepared, self.outcome), decision)
        self.assertEqual(self.receipts(), before)
        self.assertEqual(len(self.f.providers), 1)

    async def test_supersession_and_receipt_are_atomic_on_sql_failure(self):
        self.reserve()
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.f.run["id"],))
            tx.commit()
        original = SqliteUnitOfWork.execute

        def fail_update(tx, sql, parameters=()):
            if sql.startswith("UPDATE model_steps SET status='superseded'"):
                return original(tx, "INSERT INTO missing_retry_atomicity_table VALUES (1)")
            return original(tx, sql, parameters)

        with patch.object(SqliteUnitOfWork, "execute", fail_update), self.assertRaises(sqlite3.OperationalError):
            await self.resolve()
        self.assertEqual(self.receipts(), [])
        with self.f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT status FROM model_steps").fetchone()[0], "retry_wait")
            self.assertEqual(db.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")

    async def test_pause_retirement_and_receipt_corruption_never_authorize_retry(self):
        self.f.scheduler.set_pause(PauseCommand(self.f.run["id"], 0, "pause-before-receipt", "pause"))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            self.service.should_advance(self.position, self.f.prepared, self.outcome)
        self.assertEqual(self.receipts(), [])
        self.f.scheduler.set_pause(PauseCommand(self.f.run["id"], 1, "continue-before-receipt", "continue"))
        wrong = replace(self.outcome, retry_ref="foreign_retry")
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETRY_BINDING_MISMATCH"):
            self.service.should_advance(self.position, self.f.prepared, wrong)
        self.reserve()
        await self.resolve()
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope LIKE 'model_retry:%'")
            tx.commit()
        with self.assertRaisesRegex(StorageError, "MODEL_RETRY_RECEIPT_CORRUPT"):
            await self.resolve()
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(len(self.f.providers), 1)

    async def test_new_checkpoint_ready_receipt_does_not_bypass_send_source_check(self):
        reservation = self.reserve()
        waiting = await self.resolve()
        self.position = replace(self.position, checkpoint_id="root_retry_1", tasks=(
            TaskPosition("root_task", "model_call", "", "root_retry_1"),
            TaskPosition("model_task", "retry_gate", "model:root_task", "child_retry_1")))
        self.settle(reservation, self.position)
        with self.f.db.snapshot() as db:
            attempt = db.execute("SELECT retry_at FROM model_attempts").fetchone()
        self.f.now = datetime.fromisoformat(attempt[0].replace("Z", "+00:00"))
        self.assertTrue(self.service.should_advance(self.position, self.f.prepared, self.outcome))
        self.reserve()
        ready = await self.resolve()
        self.assertEqual(ready.disposition, "ready")
        self.assertNotEqual(ready.decision_ref, waiting.decision_ref)
        self.assertEqual([loads(row["response_body"])["resolution"]["disposition"] for row in self.receipts()], ["wait", "ready"])
        self.f.sources_valid = False
        with self.assertRaisesRegex(AdmissionDenied, "SOURCE_EXPIRED"):
            await self.f.gateway.request_once(self.f.identity, self.f.prepared)
        self.assertEqual(len(self.f.providers), 1)
