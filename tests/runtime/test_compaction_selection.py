"""Original role/context/source receipts, without a compactor or model request."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import sqlite3
from threading import Barrier
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.compaction_selection import CompactionSelectionService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.sources import ContextSourceService
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class CompactionSelectionTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setup_runtime(self):
        super().setup_runtime()
        self.history_ids, self.history_bytes = [], []
        now = datetime.now(timezone.utc).isoformat()
        for index, status in enumerate(("failed", "cancelled")):
            request = {"text": "Earlier task", "execution_mode": "controlled_local",
                "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
                "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                    "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                    "deadline_seconds": 600, "max_graph_steps": 30}}
            prepared = self.service.prepare("first", request, binding=self.binding, catalog=self.catalog,
                graph_version="runtime-fixture-v1", state_schema_version=1, capabilities=frozenset())
            origin = self.service.create("first", request, idempotency_key=f"origin_{index}", prepared=prepared)
            message_id = f"formal_{index}"
            content = (f"{status}: unresolved work\r\n" + "\u4e2d\u6587 exact quote").encode()
            raw = self.store.publish_raw(origin["id"], content)
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, raw, kind="test_origin", created_at=now)
                tx.commit()
            projection = self.store.publish_projection(origin["id"], content, projection_rule_version=1,
                                                        source_artifact_id=raw.reference.artifact_id)
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, projection, kind="message_projection", created_at=now)
                tx.execute("UPDATE runs SET status=?,finished_at=? WHERE id=?", (status, now, origin["id"]))
                message = {"id": message_id, "session_id": "first", "run_id": origin["id"], "role": "assistant",
                    "status": "final", "version": 1, "content_offset": len(content.decode()), "created_at": now,
                    "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                    "based_input_seq": 0, "context_revision": 0, "usage_class": "run_result", "superseded_reason": None}
                if index == 0:
                    message["content"] = content.decode()
                else:
                    message.update(content_ref=projection.reference.artifact_id, content_hash=sha256(content).hexdigest())
                MessageRepository(self.db).create(tx, message)
                tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, origin["id"]))
                tx.commit()
            self.history_ids.append(message_id)
            self.history_bytes.append(content)
        original = self.service.prepare

        def with_history(session, request, **kwargs):
            request["source_message_ids"] = list(self.history_ids)
            return original(session, request, **kwargs)

        self.service.prepare = with_history

    def setUp(self):
        self.setup_agent()
        self.selections = CompactionSelectionService(self.scheduler, self.sources)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        acquire_many = ContextSourceService.acquire_many
        self.expiry = self.now + timedelta(seconds=120)

        def with_expiry(service, run_id, sources, **kwargs):
            if sources and all(kind == "formal_result" for _, kind in sources):
                kwargs["expires_at"] = self.expiry.isoformat()
            return acquire_many(service, run_id, sources, **kwargs)

        with patch.object(ContextSourceService, "acquire_many", new=with_expiry):
            self.request, self.step = await self.prepare_first_request()
        with self.db.snapshot() as db:
            self.manifest = loads(db.execute("SELECT manifest FROM generic_context_assemblies WHERE assembly_id=?",
                                             (self.request.request_id,)).fetchone()[0])
        self.unit_ids = tuple(unit["unit_id"] for unit in self.manifest["units"]
                              if len(unit["source_ids"]) == 1 and unit["source_ids"][0] in self.history_ids)
        self.assertEqual(len(self.unit_ids), 2)

    def select(self, unit_ids=None):
        return self.selections.select(self.identity, self.request, unit_ids=self.unit_ids if unit_ids is None else unit_ids)

    def facts(self):
        with self.db.snapshot() as db:
            return {table: [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                    for table in ("runs", "workspace_claims", "model_steps", "model_attempts", "run_events",
                                  "context_source_versions", "generic_context_assemblies", "artifacts")}

    def receipt_count(self):
        with self.db.snapshot() as db:
            return db.execute("SELECT count(*) FROM command_receipts WHERE scope=?",
                              ("compaction_selection:" + self.run["id"],)).fetchone()[0]

    async def test_exact_sources_reenter_and_reopen_without_execution_or_other_writes(self):
        before = self.facts()
        first = self.select()
        self.assertEqual([item.origin_status for item in first.selection.units], ["failed", "cancelled"])
        self.assertEqual([item.original for item in first.originals], self.history_bytes)
        self.assertEqual(first.selection.requested_role, self.request)
        self.assertEqual(first.selection.input_ref.artifact_id, self.step.input_ref)
        self.assertIsNone(first.selection.units[0].original_ref)
        self.assertEqual(first.selection.units[1].original_ref.classification, "redacted_projection")
        self.selections = CompactionSelectionService(self.scheduler, self.sources)
        self.assertEqual(self.select(), first)
        self.assertEqual(self.receipt_count(), 1)
        self.assertEqual(self.facts(), before)
        self.assertFalse(self.requests)
        self.assertFalse(self.credential_reads)
        with self.assertRaises(IdempotencyConflict):
            self.select(self.unit_ids[:1])
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_only_ordered_selected_optional_formal_units_are_supported(self):
        other = next(unit["unit_id"] for unit in self.manifest["units"] if unit["mandatory"])
        for units, error in ((tuple(reversed(self.unit_ids)), AdmissionDenied), ((other,), AdmissionDenied),
                             (("missing",), AdmissionDenied), ((self.unit_ids[0],) * 2, ValueError), ((), ValueError)):
            with self.subTest(units=units), self.assertRaises(error):
                self.select(units)
        with self.assertRaises(AdmissionDenied):
            self.selections.select(replace(self.identity, execution_epoch=self.identity.execution_epoch + 1),
                                   self.request, unit_ids=self.unit_ids)
        with self.assertRaisesRegex(AdmissionDenied, "ROLE_REQUEST_MISMATCH"):
            self.selections.select(self.identity, replace(self.request, purpose_ref="unrelated"), unit_ids=self.unit_ids)
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_current_invalidation_rejects_reentry_without_replacing_original_receipt(self):
        original = self.select()
        with self.db.transaction() as tx:
            self.sources.invalidate(tx, run_id=self.run["id"], source_id=self.history_ids[0],
                expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
            tx.commit()
        with self.assertRaises(AdmissionDenied):
            self.select()
        with self.db.snapshot() as db:
            body = loads(db.execute("SELECT response_body FROM command_receipts WHERE scope=?",
                                   ("compaction_selection:" + self.run["id"],)).fetchone()[0])
        self.assertEqual(body["sha256"], original.sha256)
        self.assertEqual(self.receipt_count(), 1)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_pause_during_original_read_rejects_before_receipt(self):
        read = self.store.read_internal
        changed = False

        def paused(reference, *, run_id):
            nonlocal changed
            content = read(reference, run_id=run_id)
            if not changed:
                changed = True
                with self.db.transaction() as tx:
                    tx.execute("UPDATE runs SET pause_status='requested' WHERE id=?", (self.run["id"],))
                    tx.commit()
            return content

        with patch.object(self.store, "read_internal", side_effect=paused), self.assertRaisesRegex(AdmissionDenied, "PAUS"):
            self.select()
        self.assertTrue(changed)
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_expired_original_and_changed_message_version_cannot_be_selected(self):
        with patch.object(self.scheduler, "clock", return_value=self.expiry + timedelta(seconds=1)), \
                self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_EXPIRED"):
            self.select()
        with self.db.transaction() as tx:
            tx.execute("UPDATE messages SET version=version+1 WHERE id=?", (self.history_ids[0],))
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "HISTORY_NOT_FORMAL"):
            self.select()
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_original_pending_graph_reservation_is_not_a_settled_boundary(self):
        with self.db.snapshot() as db:
            expected = loads(db.execute("SELECT position FROM graph_segments WHERE run_id=? "
                "AND status='settled' ORDER BY rowid DESC LIMIT 1", (self.run["id"],)).fetchone()[0])
        self.scheduler.reserve(self.identity, segment_id="selection_competing_segment", operation="advance",
                               request={"expected": expected})
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_UNSETTLED_HISTORY"):
            self.select()
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_source_change_during_read_does_not_commit_selection(self):
        read = self.store.read_internal
        changed = False

        def invalidated(reference, *, run_id):
            nonlocal changed
            content = read(reference, run_id=run_id)
            if not changed:
                changed = True
                with self.db.transaction() as tx:
                    self.sources.invalidate(tx, run_id=self.run["id"], source_id=self.history_ids[1],
                        expected_validity_version=1, status="deleted", reason="withdrawn", actor="runtime", server_now=self.now)
                    tx.commit()
            return content

        with patch.object(self.store, "read_internal", side_effect=invalidated), self.assertRaises(AdmissionDenied):
            self.select()
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_damaged_original_manifest_is_a_shared_storage_fault(self):
        with self.db.snapshot() as db:
            reference = db.execute("SELECT manifest_ref FROM generic_context_assemblies WHERE assembly_id=?",
                                   (self.request.request_id,)).fetchone()[0]
        read = self.store.read_internal

        def damaged(value, *, run_id):
            content = read(value, run_id=run_id)
            return content + b" " if value.artifact_id == reference else content

        with patch.object(self.store, "read_internal", side_effect=damaged), self.assertRaises(ArtifactIntegrityError):
            self.select()
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    async def test_corrupt_receipt_is_not_reinterpreted_as_new_selection(self):
        self.select()
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=?",
                       ("compaction_selection:" + self.run["id"],))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "COMPACTION_SELECTION_CORRUPT"):
            self.select()
        self.assertEqual(self.receipt_count(), 1)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    async def test_receipt_write_failure_rolls_back_without_touching_sources(self):
        before = self.facts()
        original = SqliteUnitOfWork.store_receipt

        def fail(tx, scope, *args, **kwargs):
            result = original(tx, scope, *args, **kwargs)
            if scope.startswith("compaction_selection:"):
                tx.execute("SELECT * FROM missing_compaction_receipt_commit")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", new=fail), self.assertRaises(sqlite3.DatabaseError):
            self.select()
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    async def test_concurrent_reads_converge_on_one_original_receipt(self):
        read, barrier = self.store.read_internal, Barrier(2)

        def together(reference, *, run_id):
            content = read(reference, run_id=run_id)
            if reference.artifact_id == self.step.input_ref:
                barrier.wait(timeout=10)
            return content

        before = self.facts()
        with patch.object(self.store, "read_internal", side_effect=together), ThreadPoolExecutor(max_workers=2) as executor:
            left = executor.submit(self.select)
            right = executor.submit(self.select)
            first, second = left.result(timeout=20), right.result(timeout=20)
        self.assertEqual(first, second)
        self.assertEqual(self.receipt_count(), 1)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_persisted_registration_hash_corruption_broadcasts_fault(self):
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_generic_context_assembly")
            tx.execute("UPDATE generic_context_assemblies SET input_hash=? WHERE assembly_id=?",
                       ("0" * 64, self.request.request_id))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "COMPACTION_SELECTION_CORRUPT"):
            self.select()
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    async def test_original_projection_is_read_as_its_original_run_and_rejects_changed_bytes(self):
        read = self.store.read_internal
        with self.db.snapshot() as db:
            row = db.execute("SELECT run_id,content_ref FROM messages WHERE id=?", (self.history_ids[1],)).fetchone()
            owner, reference = row["run_id"], row["content_ref"]
        observed = []

        def damaged(value, *, run_id):
            content = read(value, run_id=run_id)
            if value.artifact_id == reference:
                observed.append(run_id)
                return content.replace(b"cancelled", b"succeeded")
            return content

        with patch.object(self.store, "read_internal", side_effect=damaged), self.assertRaises(ArtifactIntegrityError):
            self.select()
        self.assertEqual(observed, [owner])
        self.assertNotEqual(owner, self.run["id"])
        self.assertEqual(self.receipt_count(), 0)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
