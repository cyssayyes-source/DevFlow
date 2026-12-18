"""Original persisted compaction inputs; no fake request, step or send authority."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from hashlib import sha256
import sqlite3
from threading import Barrier
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import ContextError, canonical_bytes
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.compaction_instruction import compaction_instruction
from devflow.context.compaction_input import CompactionInputError
from devflow.conversations.messages import MessageRepository
from devflow.context.documents_v2 import validate_prepared_context
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.compaction_context import CompactionContextService
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, GenericModelDispatch, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.runtime.ports.context import CapacityPolicy, InputMeasurement, PreparedContext, ToolExposureSnapshot
from devflow.application.common.errors import StorageError
from tests.runtime.test_compaction_preparation import _HistoricalContextFixture


class CompactionContextTests(_HistoricalContextFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.request, self.original, self.units, self.position = await self.prepare_history()
        self.contexts = CompactionContextService(self.f.runtime)

    def prepare(self):
        return self.contexts.prepare(self.f.identity, self.request, unit_ids=self.units)

    def rows(self, *tables):
        with self.f.db.snapshot() as connection:
            return {table: [tuple(row) for row in connection.execute(f"SELECT rowid,* FROM {table} ORDER BY rowid")]
                    for table in tables}

    def unchanged_tables(self):
        return self.rows("runs", "workspace_claims", "model_steps", "model_attempts", "run_events",
                         "agent_role_requests", "agent_context_snapshots", "agent_context_bindings")

    def read_prepared(self, result):
        registered = result.context
        raw = [self.f.store.read_internal(ref, run_id=self.f.identity.run_id) for ref in
               (registered.input_ref, registered.manifest_ref, registered.assembly_ref, registered.exposure_ref)]
        manifest = loads(raw[1])
        prepared = PreparedContext(raw[0], registered.input_ref.sha256, raw[1], registered.manifest_ref.sha256,
            registered.guard, InputMeasurement(**manifest["measurement"]),
            ToolExposureSnapshot(raw[3], registered.exposure_ref.sha256), raw[2], registered.assembly_ref.sha256)
        validate_prepared_context(prepared)
        return prepared

    async def test_complete_measured_input_reenters_without_republishing_or_execution(self):
        before = self.unchanged_tables()
        result = self.prepare()
        prepared = self.read_prepared(result)
        bundle, manifest = loads(prepared.input_bytes), loads(prepared.manifest_bytes)
        self.assertEqual(bundle["role"], "compactor")
        self.assertEqual([item["message"]["role"] for item in bundle["messages"]], ["system", "user"])
        self.assertEqual(bundle["messages"][0]["message"]["content"].encode(), compaction_instruction().content)
        selected = self.service.prepare_material(self.f.identity, self.request, unit_ids=self.units)
        self.assertEqual(bundle["messages"][1]["message"]["content"].encode(), selected.data.content)
        self.assertEqual([loads(fact.content)["result"]["source_run_status"] for fact in selected.facts], ["failed", "cancelled"])
        self.assertTrue(all(item["selected"] and item["mandatory"] for item in manifest["units"]))
        self.assertEqual(loads(prepared.exposure.document_bytes)["entries"], [])
        tools = self.f.sources.load_tool_material(self.f.identity.run_id, result.context.exposure_ref)
        self.assertEqual(measure_dispatch(result.dispatch, bundle, tools), prepared.measurement)
        self.assertEqual(replace(result.basis, sources=self.original.guard), selected.original.basis)
        with self.f.db.snapshot() as connection:
            binding = connection.execute("SELECT * FROM compaction_contexts").fetchone()
            self.assertEqual(sha256(binding["binding"].encode()).hexdigest(), result.binding_sha256)
            self.assertNotIn(self.f.history_bytes[0].decode(), binding["binding"])
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        after = self.rows("artifacts", "context_tool_exposures", "context_source_versions", "generic_context_assemblies",
                          "command_receipts", "compaction_contexts")
        self.contexts = CompactionContextService(self.f.runtime)
        with patch.object(self.f.store, "publish_raw", side_effect=AssertionError("republished")):
            self.assertEqual(self.prepare(), result)
        self.assertEqual(self.rows(*after), after)
        self.assertEqual(self.unchanged_tables(), before)
        self.assertEqual(await self.f.driver.inspect(), self.position)
        self.assertEqual((self.f.requests, self.f.credential_reads, self.f.transports), ([], [], []))

    async def test_explicit_preparation_version_cannot_enter_ordinary_registration_or_send(self):
        result = self.prepare()
        prepared = self.read_prepared(result)
        value = result.dispatch.document()
        self.assertEqual(value["version"], 2)
        with self.assertRaisesRegex(AdmissionDenied, "SPEC_INVALID"):
            FrozenModelDispatchSpec(canonical_bytes({key: item for key, item in
                {**value, "version": 1}.items() if key != "instruction_binding"})).document()
        with self.assertRaisesRegex(AdmissionDenied, "SPEC_INVALID"):
            FrozenModelDispatchSpec(canonical_bytes({**value, "instruction_binding": {}})).document()
        with self.assertRaisesRegex(AdmissionDenied, "DISPATCH_NOT_ENABLED"):
            result.dispatch.check_step({})
        def forbidden(*args):
            raise AssertionError("execution resource allocated")
        dispatcher = GenericModelDispatch(self.f.sources, artifacts_factory=forbidden,
            credentials_factory=forbidden, http_transport_factory=forbidden)
        with patch.object(self.f.sources, "load_dispatch", return_value=(result.dispatch, {}, {}, {}, prepared.measurement)):
            with self.assertRaisesRegex(AdmissionDenied, "DISPATCH_NOT_ENABLED"):
                dispatcher.factory({})
        publication = self.f.sources.prepare_context(self.f.identity.run_id, prepared, dispatch=result.dispatch)
        with self.f.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "SNAPSHOT_REQUIRED"):
            self.f.sources.register_context(tx, self.f.identity, publication, server_now=self.f.now)
        with self.f.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_REQUIRED"):
            self.f.sources.basis_for(tx, result.context.guard.assembly_id, self.f.identity)
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_concurrent_readers_converge_on_one_seed_and_atomic_binding(self):
        barrier = Barrier(2)
        publish = self.f.sources.prepare_context
        def together(*args, **kwargs):
            publication = publish(*args, **kwargs)
            barrier.wait(timeout=30)
            return publication
        with patch.object(self.f.sources, "prepare_context", side_effect=together), ThreadPoolExecutor(2) as workers:
            first, second = [workers.submit(self.prepare) for _ in range(2)]
            results = first.result(timeout=40), second.result(timeout=40)
        self.assertEqual(*results)
        with self.f.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_contexts").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM generic_context_assemblies").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT count(*) FROM context_tool_exposures WHERE json_extract(exposure,'$.role')='compactor'").fetchone()[0], 1)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_source_invalidated_after_publication_prevents_final_registration(self):
        publish = self.f.sources.prepare_context
        def invalidate(*args, **kwargs):
            publication = publish(*args, **kwargs)
            with self.f.db.transaction() as tx:
                self.f.sources.invalidate(tx, run_id=self.f.identity.run_id, source_id=self.f.history_ids[0],
                    expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.f.now)
                tx.commit()
            return publication
        with patch.object(self.f.sources, "prepare_context", side_effect=invalidate), self.assertRaises(AdmissionDenied):
            self.prepare()
        with self.f.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_contexts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM generic_context_assemblies").fetchone()[0], 1)
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_pause_during_registered_input_read_refuses_reentry(self):
        result = self.prepare()
        original = self.f.store.read_internal
        def paused(reference, *, run_id):
            content = original(reference, run_id=run_id)
            if reference == result.context.input_ref:
                with self.f.db.transaction() as tx:
                    tx.execute("UPDATE runs SET pause_status='requested' WHERE id=?", (run_id,))
                    tx.commit()
            return content
        before = self.rows("generic_context_assemblies", "compaction_contexts")
        with patch.object(self.f.store, "read_internal", side_effect=paused), self.assertRaises(AdmissionDenied):
            self.prepare()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_corrupt_binding_is_storage_fault_not_a_new_context(self):
        self.prepare()
        with self.f.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_compaction_context")
            tx.execute("UPDATE compaction_contexts SET binding='[]'")
            tx.commit()
        before = self.rows("generic_context_assemblies", "compaction_contexts")
        with self.assertRaisesRegex(StorageError, "COMPACTION_CONTEXT_CORRUPT"):
            self.prepare()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")

    async def test_corrupt_original_input_faults_shared_owner(self):
        result = self.prepare()
        original = self.f.store.read_internal
        def changed(reference, *, run_id):
            content = original(reference, run_id=run_id)
            return content + b" " if reference == result.context.input_ref else content
        with patch.object(self.f.store, "read_internal", side_effect=changed), self.assertRaises(ArtifactIntegrityError):
            self.prepare()
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")

    async def test_binding_insert_failure_rolls_back_context_and_artifact_registration(self):
        execute = SqliteUnitOfWork.execute
        before = self.unchanged_tables()
        def fail(tx, statement, *args):
            if statement.startswith("INSERT INTO compaction_contexts"):
                return execute(tx, "INSERT INTO missing_compaction_binding VALUES(1)")
            return execute(tx, statement, *args)
        with patch.object(SqliteUnitOfWork, "execute", new=fail), self.assertRaises(sqlite3.DatabaseError):
            self.prepare()
        with self.f.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_contexts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM generic_context_assemblies").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM artifacts WHERE kind='generic_context_input'").fetchone()[0], 1)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.unchanged_tables(), before)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")

    async def test_mandatory_capacity_refuses_without_clipping_or_counting(self):
        build = GenericContextBuilder.build
        def small(builder, **kwargs):
            return build(builder, **{**kwargs, "capacity": CapacityPolicy(2000, 100, 1000, 100)})
        before = self.unchanged_tables()
        with patch.object(GenericContextBuilder, "build", new=small), self.assertRaises(ContextError) as caught:
            self.prepare()
        self.assertEqual(caught.exception.code, "CONTEXT_LIMIT_EXCEEDED")
        self.assertEqual(self.unchanged_tables(), before)
        self.assertEqual(self.rows("compaction_contexts"), {"compaction_contexts": []})
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_immutable_table_and_wrong_run_binding_reject_without_source_changes(self):
        self.prepare()
        before = self.rows("compaction_contexts")
        for statement in ("UPDATE compaction_contexts SET binding_hash='" + "0" * 64 + "'",
                          "DELETE FROM compaction_contexts"):
            with self.f.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                tx.execute(statement)
        with self.f.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
            row = tx.execute("SELECT * FROM compaction_contexts").fetchone()
            tx.execute("INSERT INTO compaction_contexts VALUES(?,?,?,?,?,?,?,?)", (
                self.request.request_id, self.f.identity.run_id, row["task_request_id"], row["task_context_id"],
                row["instruction_ref"], row["binding"], row["binding_hash"], row["created_at"]))
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_invalid_selection_does_not_fault_health(self):
        with self.assertRaises(ValueError):
            self.contexts.prepare(self.f.identity, self.request, unit_ids=())
        self.assertEqual(self.f.health.snapshot().status, "healthy")


class CompactionDataCapacityTests(_HistoricalContextFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        create = MessageRepository.create
        def large(repository, tx, message):
            if message["id"] == "formal_0":
                message = dict(message, content="Original failed result " + "\U00020000" * 16_000)
                message["content_offset"] = len(message["content"])
            return create(repository, tx, message)
        with patch.object(MessageRepository, "create", new=large):
            super().setUp()

    async def test_complete_data_over_64k_is_healthy_refusal_at_new_entry(self):
        request, _, units, position = await self.prepare_history()
        contexts = CompactionContextService(self.f.runtime)
        before = self.f.facts()
        with self.assertRaises(CompactionInputError):
            contexts.prepare(self.f.identity, request, unit_ids=units)
        self.assertEqual(self.f.facts(), before)
        with self.f.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_contexts").fetchone()[0], 0)
        self.assertEqual(await self.f.driver.inspect(), position)
        self.assertEqual(self.f.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
