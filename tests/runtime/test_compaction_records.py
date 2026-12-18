"""Committed compactor sources remain verifiable while their own work is active."""

from dataclasses import replace
from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.runtime.compaction_records import load_compaction_record, require_compaction_record
from devflow.runtime.compaction_selection import CompactionSelectionService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.application.common.errors import StorageError
from tests.runtime.test_stopped_compaction import _StoppedCompactionFixture


class CompactionRecordTests(_StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    async def registered(self):
        _, units = await self.original_units()
        request = await self.preparation.prepare_request(self.position, unit_ids=units)
        with self.db.transaction() as tx:
            record = require_compaction_record(tx, self.identity, request.summary_request)
        return record

    async def test_exact_chain_is_database_only_and_reentrant(self):
        record = await self.registered()
        before = self.rows("compaction_model_requests", "compaction_contexts", "generic_context_assemblies",
                           "command_receipts", "model_steps", "model_attempts")
        with patch.object(self.store, "read_internal", side_effect=AssertionError("source I/O")), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("source write")):
            with self.db.transaction() as tx:
                self.assertEqual(load_compaction_record(tx, self.identity, record.request.original_request), record)
                self.assertEqual(require_compaction_record(tx, self.identity, record.request.summary_request), record)
                self.sources.source_check(tx, record.basis, self.scheduler.clock())
                self.sources.source_check(tx, record.original_basis, self.scheduler.clock())
                tx.commit()
        self.assertEqual(before, self.rows(*before))
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_no_registered_request_is_distinct_from_missing_summary(self):
        with self.db.transaction() as tx:
            self.assertIsNone(load_compaction_record(tx, self.identity, ModelRoleRequest("not_registered", "planner", "original")))
            with self.assertRaisesRegex(StorageError, "COMPACTION_MODEL_REQUEST_CORRUPT"):
                require_compaction_record(tx, self.identity, ModelRoleRequest("not_registered", "compactor", "selection"))
        record = await self.registered()
        with self.db.transaction() as tx:
            with self.assertRaises(StorageError):
                require_compaction_record(tx, self.identity, replace(record.request.summary_request, purpose_ref="foreign"))

    async def test_active_graph_segment_does_not_invalidate_sources_or_relax_selection(self):
        record = await self.registered()
        with self.db.transaction() as tx:
            row = dict(tx.execute("SELECT * FROM graph_segments ORDER BY rowid DESC LIMIT 1").fetchone())
            tx.execute("DROP TRIGGER immutable_graph_segment_binding")
            tx.execute("UPDATE graph_segments SET status='reserved',finished_at=NULL WHERE id=?", (row["id"],))
            tx.commit()
        try:
            with self.db.transaction() as tx:
                self.sources.source_check(tx, record.basis, self.scheduler.clock())
                with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_UNSETTLED_HISTORY"):
                    self.contexts.preparation.selections._scope(tx, self.identity, record.request.original_request)
                tx.commit()
            with patch.object(CompactionSelectionService, "_scope", side_effect=AssertionError("own active work")):
                with self.db.transaction() as tx:
                    self.sources.source_check(tx, record.basis, self.scheduler.clock())
        finally:
            with self.db.transaction() as tx:
                tx.execute("UPDATE graph_segments SET status=?,finished_at=? WHERE id=?",
                           (row["status"], row["finished_at"], row["id"]))
                tx.commit()

    async def test_current_source_change_is_denial_without_poisoning_settlement(self):
        record = await self.registered()
        self.runtime.inputs.guidance(self.identity.run_id, {"kind": "guidance", "text": "Changed input"},
                                     idempotency_key="record_source_changed")
        with self.db.transaction() as tx:
            self.assertEqual(require_compaction_record(tx, self.identity, record.request.summary_request), record)
            with self.assertRaises(AdmissionDenied):
                self.sources.source_check(tx, record.basis, self.scheduler.clock())
            tx.execute("SELECT 1")
            tx.commit()
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_new_epoch_invalidates_source_without_reclassifying_original_record(self):
        record = await self.registered()
        with self.db.transaction() as tx:
            tx.execute("SAVEPOINT newer_epoch")
            tx.execute("UPDATE runs SET execution_epoch=execution_epoch+1 WHERE id=?", (self.identity.run_id,))
            self.assertEqual(require_compaction_record(tx, self.identity, record.request.summary_request), record)
            with self.assertRaises(AdmissionDenied):
                self.sources.source_check(tx, record.basis, self.scheduler.clock())
            tx.execute("ROLLBACK TO newer_epoch")
            tx.execute("RELEASE newer_epoch")
            tx.commit()
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_rehashed_binding_cannot_replace_original_receipt_or_number_type(self):
        record = await self.registered()
        with self.db.transaction() as tx:
            request_row = dict(tx.execute("SELECT * FROM compaction_model_requests").fetchone())
            context_row = dict(tx.execute("SELECT * FROM compaction_contexts").fetchone())
            tx.execute("DROP TRIGGER immutable_compaction_model_request")
            tx.execute("DROP TRIGGER immutable_compaction_context")
            tx.commit()
        for table, row, path, changed in (
                ("compaction_model_requests", request_row, ("boundary", "applied_input_seq"), False),
                ("compaction_model_requests", request_row, ("task_request_sha256",), "0" * 64),
                ("compaction_contexts", context_row, ("original", "units", 0, "message_version"), True),
                ("compaction_contexts", context_row, ("material_sha256",), "0" * 64)):
            with self.subTest(table=table, path=path):
                document = loads(row["binding"])
                item = document
                for key in path[:-1]:
                    item = item[key]
                item[path[-1]] = changed
                raw = canonical_bytes(document)
                with self.db.transaction() as tx:
                    tx.execute(f"UPDATE {table} SET binding=?,binding_hash=?", (raw.decode(), sha256(raw).hexdigest()))
                    tx.commit()
                try:
                    with self.db.transaction() as tx:
                        with self.assertRaises(StorageError):
                            require_compaction_record(tx, self.identity, record.request.summary_request)
                finally:
                    with self.db.transaction() as tx:
                        tx.execute(f"UPDATE {table} SET binding=?,binding_hash=?", (row["binding"], row["binding_hash"]))
                        tx.commit()
        with self.db.transaction() as tx:
            self.assertEqual(require_compaction_record(tx, self.identity, record.request.summary_request), record)

    async def test_persistent_receipt_conflict_and_dispatch_decode_are_storage_faults(self):
        record = await self.registered()
        with self.db.transaction() as tx:
            receipt = dict(tx.execute("SELECT * FROM command_receipts WHERE scope=? AND idempotency_key=?",
                ("compaction_selection:" + self.identity.run_id, record.request.original_request.request_id)).fetchone())
            tx.execute("UPDATE command_receipts SET request_hash=? WHERE scope=? AND idempotency_key=?",
                ("0" * 64, receipt["scope"], receipt["idempotency_key"]))
            tx.commit()
        try:
            with self.db.transaction() as tx:
                with self.assertRaisesRegex(StorageError, "COMPACTION_MODEL_REQUEST_CORRUPT") as caught:
                    require_compaction_record(tx, self.identity, record.request.summary_request)
                self.assertIs(type(caught.exception), StorageError)
        finally:
            with self.db.transaction() as tx:
                tx.execute("UPDATE command_receipts SET request_hash=? WHERE scope=? AND idempotency_key=?",
                    (receipt["request_hash"], receipt["scope"], receipt["idempotency_key"]))
                tx.commit()
        for code in ("MODEL_DISPATCH_SPEC_INVALID", "COMPACTION_DISPATCH_NOT_ENABLED"):
            with self.subTest(code=code), patch(
                    "devflow.runtime.compaction_records.FrozenModelDispatchSpec.create_compaction",
                    side_effect=AdmissionDenied(code)):
                with self.db.transaction() as tx:
                    with self.assertRaisesRegex(StorageError, "COMPACTION_MODEL_REQUEST_CORRUPT"):
                        require_compaction_record(tx, self.identity, record.request.summary_request)


if __name__ == "__main__":
    unittest.main()
