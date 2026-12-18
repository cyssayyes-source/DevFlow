"""Historical preparation checks share the original receipt validator, not admission."""

from copy import deepcopy
import unittest

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.runtime.logical_steps import LogicalModelSteps
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.logical_model import ModelLoopLimit
from devflow.application.common.errors import StorageError
from tests.runtime import test_logical_preparation as support
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class HistoricalPreparationReceiptTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    setUp = support.LogicalPreparationTests.setUp
    asyncSetUp = support.LogicalPreparationTests.asyncSetUp
    role_request = support.LogicalPreparationTests.role_request
    prepare = support.LogicalPreparationTests.prepare

    async def original(self):
        request = self.role_request("historical_preparation")
        prepared = await self.prepare(request)
        with self.db.transaction() as tx:
            document, maximum = self.gateway.logical_steps._request(tx, self.identity, request)
        return request, prepared, document, maximum

    async def test_original_receipt_can_be_read_after_owner_changes_without_authorizing_replay(self):
        request, prepared, document, maximum = await self.original()
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET worker_id='different_owner' WHERE id=?", (self.identity.run_id,))
            tx.commit()
        try:
            with self.db.transaction() as tx:
                before = tuple(tx.execute("SELECT * FROM command_receipts ORDER BY rowid").fetchall())
                self.assertEqual(LogicalModelSteps.read_receipt(tx, self.identity, request,
                    document=document, maximum=maximum), prepared)
                with self.assertRaisesRegex(AdmissionDenied, "LOGICAL_MODEL_IDENTITY_CONFLICT"):
                    self.gateway.logical_steps.prior(tx, self.identity, request)
                self.assertEqual(tuple(tx.execute("SELECT * FROM command_receipts ORDER BY rowid").fetchall()), before)
        finally:
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET worker_id=? WHERE id=?", (self.scheduler.worker_id, self.identity.run_id))
                tx.commit()
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))

    async def test_missing_or_changed_original_receipt_is_never_reconstructed(self):
        request, prepared, document, maximum = await self.original()
        scope = "logical_step:" + self.identity.run_id
        with self.db.snapshot() as connection:
            original = connection.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                (scope, request.request_id)).fetchone()[0]
        body = loads(original)
        variants = [None, {"response_body": "[]"}, {"response_status": 200},
                    {"request_hash": "0" * 64}, {"scope": "logical_step:foreign"}]
        for field, value in (("ordinal", 2), ("max_loops", 3), ("decision_ref", "other_receipt"), ("limits_ref", "0" * 64)):
            changed = deepcopy(body)
            changed["preparation"][field] = value
            variants.append({"response_body": canonical_bytes(changed).decode()})
        changed = deepcopy(body)
        changed["step_request_hash"] = "0" * 64
        variants.append({"response_body": canonical_bytes(changed).decode()})
        for changed in variants:
            with self.subTest(value=changed), self.db.transaction() as tx:
                if changed is None:
                    tx.execute("DELETE FROM command_receipts WHERE scope=? AND idempotency_key=?", (scope, request.request_id))
                else:
                    field, value = next(iter(changed.items()))
                    tx.execute(f"UPDATE command_receipts SET {field}=? WHERE scope=? AND idempotency_key=?",
                               (value, scope, request.request_id))
                before = tx._connection.total_changes
                with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
                    LogicalModelSteps.read_receipt(tx, self.identity, request, document=document, maximum=maximum)
                self.assertEqual(tx._connection.total_changes, before)
        with self.db.transaction() as tx:
            self.assertEqual(tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                (scope, request.request_id)).fetchone()[0], original)
            self.assertEqual(LogicalModelSteps.read_receipt(tx, self.identity, request,
                document=document, maximum=maximum), prepared)
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))

    async def test_original_limit_remains_read_only_and_cannot_become_a_preparation(self):
        await self.prepare(self.role_request("first"))
        await self.prepare(self.role_request("second"))
        request = self.role_request("at_limit")
        limit = await self.prepare(request)
        self.assertIsInstance(limit, ModelLoopLimit)
        with self.db.transaction() as tx:
            document, maximum = self.gateway.logical_steps._request(tx, self.identity, request)
            before = tuple(tx.execute("SELECT * FROM command_receipts ORDER BY rowid").fetchall())
            steps = tuple(tx.execute("SELECT * FROM model_steps ORDER BY rowid").fetchall())
            for _ in range(2):
                self.assertEqual(LogicalModelSteps.read_receipt(tx, self.identity, request,
                    document=document, maximum=maximum), limit)
            self.assertEqual(tuple(tx.execute("SELECT * FROM command_receipts ORDER BY rowid").fetchall()), before)
            self.assertEqual(tuple(tx.execute("SELECT * FROM model_steps ORDER BY rowid").fetchall()), steps)
            tx.execute("UPDATE command_receipts SET response_status=201 WHERE scope=? AND idempotency_key=?",
                       ("logical_step:" + self.identity.run_id, request.request_id))
            with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
                LogicalModelSteps.read_receipt(tx, self.identity, request, document=document, maximum=maximum)
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))


if __name__ == "__main__":
    unittest.main()
