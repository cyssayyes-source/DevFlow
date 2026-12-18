"""Application catalog artifacts share real Run storage without sharing authority."""

from dataclasses import asdict, replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement, SqliteCatalogArtifactRegistry
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.artifacts import (
    ArtifactAccessDenied, ArtifactIntegrityError, ArtifactLimitExceeded, ArtifactRecord,
)
from devflow.application.common.errors import StorageError
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes, digest


NOW = "2026-12-06T00:00:00Z"


class CatalogArtifactTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.blobs = self.root / "artifacts"
        self.blobs.mkdir()
        self.db = SqliteDatabase(self.root / "business.sqlite3")
        self.db.initialize()
        self.run_registry = SqliteArtifactRegistry(self.db)
        self.catalog_registry = SqliteCatalogArtifactRegistry(self.db)
        self.store = LocalArtifactStore(self.blobs, self.run_registry, catalog_registry=self.catalog_registry)
        self.management = CatalogArtifactManagement(self.db, self.store, owner_id="native_catalog")

    def path(self, record):
        return self.blobs / (record.reference.artifact_id + ".blob")

    def publish(self, content=b"catalog bytes"):
        prepared = self.management.prepare(content)
        with self.db.transaction() as tx:
            reference = self.management.register(tx, prepared, created_at=NOW)
            tx.commit()
        return prepared.record, reference

    def create_run(self):
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace', 'one', 'C:/one', 'volume:one', ?)", (NOW,))
            tx.execute("INSERT INTO sessions VALUES ('session', 'workspace', 'one', NULL, ?)", (NOW,))
            tx.execute("""INSERT INTO runs (id, session_id, workspace_id, status, graph_thread_id, created_at)
                          VALUES ('run_one', 'session', 'workspace', 'running', 'devflow:run:run_one', ?)""", (NOW,))
            tx.commit()

    def test_publish_is_unreadable_until_commit_and_restarts_without_run(self):
        prepared = self.management.prepare(b"schema bytes")
        ref = asdict(prepared.record.reference)
        for read in (lambda: self.management.metadata.read_artifact(ref, 1024),
                     lambda: self.store.read_catalog(prepared.record.reference, owner_id="native_catalog")):
            with self.assertRaises((StorageError, ArtifactAccessDenied)):
                read()
        with self.db.transaction() as tx:
            self.management.register(tx, prepared, created_at=NOW)
            with self.assertRaises(ArtifactAccessDenied):
                self.store.read_catalog(prepared.record.reference, owner_id="native_catalog")
            tx.commit()
        store = LocalArtifactStore(self.blobs, self.run_registry, catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        restarted = CatalogArtifactManagement(self.db, store, owner_id="native_catalog")
        self.assertEqual(restarted.metadata.read_artifact(ref, 1024), b"schema bytes")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_registration_rollback_and_idempotency_do_not_publish_partial_facts(self):
        prepared = self.management.prepare(b"uncommitted")
        with self.db.transaction() as tx:
            self.management.register(tx, prepared, created_at=NOW)
        self.assertIsNone(self.catalog_registry.get_catalog_artifact(prepared.record.reference.artifact_id))
        with self.db.transaction() as tx:
            first = self.management.register(tx, prepared, created_at=NOW)
            second = self.management.register(tx, prepared, created_at=NOW)
            self.assertEqual(first, second)
            tx.commit()
        self.assertEqual(self.store.read_catalog(prepared.record.reference, owner_id="native_catalog"), b"uncommitted")

    def test_registration_has_no_filesystem_io(self):
        prepared = self.management.prepare(b"already verified")
        with patch.object(self.store, "_read_verified", side_effect=AssertionError("I/O inside UoW")):
            with self.db.transaction() as tx:
                self.management.register(tx, prepared, created_at=NOW)
                tx.commit()

    def test_cross_owner_cross_store_and_changed_publication_are_rejected(self):
        publication = self.store.publish_catalog_raw("native_catalog", b"secret schema")
        other_store = LocalArtifactStore(self.blobs, self.run_registry, catalog_registry=self.catalog_registry)
        with self.assertRaises(ArtifactAccessDenied):
            other_store.verify_catalog_publication(publication)
        altered = replace(publication, record=replace(publication.record, owner_id="other_catalog"))
        with self.assertRaises(ArtifactAccessDenied):
            self.store.verify_catalog_publication(altered)
        other = CatalogArtifactManagement(self.db, self.store, owner_id="other_catalog")
        with self.assertRaises(StorageError):
            other.metadata.prepare_publication(publication, verify=self.store.verify_catalog_publication)
        prepared = self.management.prepare(b"owner proof")
        with self.db.transaction() as tx:
            with self.assertRaises(ArtifactAccessDenied):
                other.register(tx, prepared, created_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()

    def test_run_and_display_readers_cannot_read_catalog_material(self):
        record, ref = self.publish()
        for read in (
            lambda: self.store.read_catalog(record.reference, owner_id="other_catalog"),
            lambda: self.store.read_internal(record.reference, run_id="native_catalog"),
            lambda: self.store.read_projection(ref["artifact_id"], run_id="native_catalog"),
            lambda: self.store.read_catalog(replace(record.reference, sha256="0" * 64), owner_id="native_catalog"),
        ):
            with self.assertRaises(ArtifactAccessDenied):
                read()

    def test_tampered_size_and_hash_are_rejected_on_actual_read(self):
        for content in (b"different bytes", b"x"):
            with self.subTest(content=content):
                record, ref = self.publish(b"original bytes")
                self.path(record).write_bytes(content)
                with self.assertRaises(ArtifactIntegrityError):
                    self.management.metadata.read_artifact(ref, 1024)

    def test_catalog_limits_and_mutable_bytes_are_rejected(self):
        with self.assertRaises(ArtifactLimitExceeded):
            self.management.prepare(b"x" * (1048576 + 1))
        with self.assertRaises(TypeError):
            self.management.prepare(bytearray(b"mutable"))
        _, ref = self.publish(b"bounded")
        with self.assertRaises(ContractError):
            self.management.metadata.read_artifact(ref, 1)
        self.assertEqual(len(list(self.blobs.iterdir())), 1)

    def test_hardlink_and_blob_reparse_metadata_reject_before_read(self):
        record, ref = self.publish()
        extra = self.blobs / "unexpected-link"
        os.link(self.path(record), extra)
        with self.assertRaises(ArtifactIntegrityError):
            self.management.metadata.read_artifact(ref, 1024)
        extra.unlink()
        original = self.path(record).lstat()
        with patch("devflow.infrastructure.artifacts.store._is_link", side_effect=lambda info: info.st_ino == original.st_ino):
            with self.assertRaises(ArtifactIntegrityError):
                self.management.metadata.read_artifact(ref, 1024)
        self.assertEqual(self.path(record).lstat().st_ino, original.st_ino)

    def test_run_registration_prevents_catalog_claiming_same_identity(self):
        self.create_run()
        publication = self.store.publish_catalog_raw("native_catalog", b"collision")
        prepared = self.management.metadata.prepare_publication(publication, verify=self.store.verify_catalog_publication)
        run_record = ArtifactRecord("run_one", publication.record.reference)
        with self.db.transaction() as tx:
            self.run_registry.register(tx, run_record, kind="test", created_at=NOW)
            tx.commit()
        with self.db.transaction() as tx:
            with self.assertRaises(StorageError):
                self.management.metadata.register_artifact(tx, prepared, created_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()

    def test_catalog_registration_prevents_run_claiming_same_identity(self):
        self.create_run()
        record, _ = self.publish(b"catalog only")
        with self.db.transaction() as tx:
            with self.assertRaises(StorageError):
                self.run_registry.register(tx, ArtifactRecord("run_one", record.reference), kind="test", created_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertIsNone(self.run_registry.get_artifact(record.reference.artifact_id))

    def test_changed_catalog_registration_is_denied_after_byte_read(self):
        record, _ = self.publish(b"immutable metadata")
        with patch.object(self.catalog_registry, "get_catalog_artifact", side_effect=[record, replace(record, owner_id="other")]):
            with self.assertRaises(ArtifactAccessDenied):
                self.store.read_catalog(record.reference, owner_id="native_catalog")

    def test_direct_sql_dual_ownership_is_rejected_by_both_read_paths(self):
        self.create_run()
        record, reference = self.publish(b"must remain private")
        with self.db.transaction() as tx:
            tx.execute("""INSERT INTO artifacts
                (id, run_id, kind, content_hash, size, created_at, classification)
                VALUES (?, 'run_one', 'test', ?, ?, ?, 'restricted_raw')""",
                (reference["artifact_id"], reference["sha256"], reference["size_bytes"], NOW))
            tx.commit()
        for read in (lambda: self.store.read_internal(record.reference, run_id="run_one"),
                     lambda: self.store.read_catalog(record.reference, owner_id="native_catalog")):
            with self.assertRaises(ArtifactAccessDenied):
                read()

    def test_real_c_registry_consumes_committed_catalog_definitions(self):
        def put(value):
            return self.publish(canonical_bytes(value))[1]
        evidence = put({"source": "trusted native catalog"})
        schema = {"$id": "urn:devflow:catalog:test", "type": "object", "additionalProperties": False,
                  "required": ["text"], "properties": {"text": {"type": "string", "maxLength": 32}}}
        schema_ref = put(schema)
        definition = {
            "tool_id": "native.test", "version": 1,
            "origin": {"kind": "native", "handler_key": "test", "implementation_digest": "a" * 64},
            "description_ref": evidence,
            "input_schema": {"schema_id": schema["$id"], "sha256": schema_ref["sha256"], "document_ref": schema_ref},
            "output_schema": {"schema_id": schema["$id"], "sha256": schema_ref["sha256"], "document_ref": schema_ref},
            "required_capabilities": ["test_read"], "effect_profile_ref": evidence, "permission_profile_ref": evidence,
            "recovery_class": "read_only", "verifier_profile_ref": None, "execution_modes": ["controlled_local"],
            "cancellation": "cooperative", "limits": {"timeout_ms": 1000, "max_argument_bytes": 1024,
            "max_result_bytes": 1024, "max_artifact_bytes": 4096, "max_items": 10},
        }
        tool = {"tool_id": "native.test", "version": 1, "definition_digest": digest(definition),
                "definition_ref": put(definition)}
        verified = self.management.metadata.prepare_registration(tool)
        with self.db.transaction() as tx:
            self.management.metadata.register(tx, verified, evidence_ref=evidence, created_at=NOW)
            tx.commit()
        registry = ToolRegistry(self.management.metadata.read_artifact, self.management.metadata.availability)
        registry.register(tool)
        self.assertEqual(registry.definition(tool), definition)
        self.assertEqual(registry.availability(tool)["status"], "disabled")


if __name__ == "__main__":
    unittest.main()
