"""Actual SQLite and filesystem coverage for committed artifact registrations."""

from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.artifacts import ArtifactAccessDenied, ArtifactRecord, ArtifactRef
from devflow.application.common.errors import StorageError


NOW = "2026-12-05T02:00:00Z"


class ArtifactRegistryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.db = SqliteDatabase(self.root / "business.sqlite3")
        self.db.initialize()
        self.registry = SqliteArtifactRegistry(self.db)
        self.blobs = self.root / "blobs"
        self.blobs.mkdir()
        self.store = LocalArtifactStore(self.blobs, self.registry)
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace', 'one', 'C:/one', 'volume:one', ?)", (NOW,))
            for suffix in ("one", "two"):
                tx.execute("INSERT INTO sessions VALUES (?, 'workspace', ?, NULL, ?)", (f"session_{suffix}", suffix, NOW))
                tx.execute(
                    """INSERT INTO runs (id, session_id, workspace_id, status, graph_thread_id, created_at)
                       VALUES (?, ?, 'workspace', 'queued', ?, ?)""",
                    (f"run_{suffix}", f"session_{suffix}", f"devflow:run:run_{suffix}", NOW),
                )
            tx.commit()

    def register(self, record, *, kind="evidence"):
        with self.db.transaction() as tx:
            self.registry.register(tx, record, kind=kind, created_at=NOW)
            tx.commit()

    def test_publication_is_unreadable_until_transaction_commits(self):
        raw = self.store.publish_raw("run_one", b"raw evidence")
        with self.db.transaction() as tx:
            self.registry.register(tx, raw, kind="evidence", created_at=NOW)
            self.assertIsNone(self.registry.get_artifact(raw.reference.artifact_id))
            with self.assertRaises(ArtifactAccessDenied):
                self.store.read_internal(raw.reference, run_id="run_one")
            tx.commit()
        self.assertEqual(self.registry.get_artifact(raw.reference.artifact_id), raw)
        self.assertEqual(self.store.read_internal(raw.reference, run_id="run_one"), b"raw evidence")

    def test_registration_rolls_back_with_other_business_facts(self):
        raw = self.store.publish_raw("run_one", b"orphaned bytes")
        with self.db.transaction() as tx:
            self.registry.register(tx, raw, kind="evidence", created_at=NOW)
            tx.store_receipt("register", "key", {}, 201, {"artifact_id": raw.reference.artifact_id}, NOW)
        self.assertIsNone(self.registry.get_artifact(raw.reference.artifact_id))
        with self.db.transaction() as tx:
            self.assertIsNone(tx.find_receipt("register", "key", {}))
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(raw.reference, run_id="run_one")

    def test_restart_preserves_raw_and_projection_access_boundaries(self):
        raw = self.store.publish_raw("run_one", b"private-test-value")
        self.register(raw)
        projection = self.store.publish_projection(
            "run_one", b"[redacted]", source_artifact_id=raw.reference.artifact_id,
            projection_rule_version=1,
        )
        self.register(projection, kind="display")
        restarted = LocalArtifactStore(self.blobs, SqliteArtifactRegistry(SqliteDatabase(self.db.path)))
        self.assertEqual(restarted.read_internal(raw.reference, run_id="run_one"), b"private-test-value")
        self.assertEqual(restarted.read_projection(projection.reference.artifact_id, run_id="run_one"), b"[redacted]")
        with self.assertRaises(ArtifactAccessDenied):
            restarted.read_projection(raw.reference.artifact_id, run_id="run_one")
        with self.assertRaises(ArtifactAccessDenied):
            restarted.read_internal(raw.reference, run_id="run_two")

    def test_duplicate_registration_is_idempotent_and_cannot_replace_metadata(self):
        raw = self.store.publish_raw("run_one", b"original")
        self.register(raw)
        self.register(raw)
        changed = replace(raw, reference=replace(raw.reference, sha256="0" * 64))
        with self.db.transaction() as tx:
            tx.store_receipt("unrelated", "key", {}, 201, {}, NOW)
            with self.assertRaises(StorageError):
                self.registry.register(tx, changed, kind="evidence", created_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.registry.get_artifact(raw.reference.artifact_id), raw)
        with self.db.transaction() as tx:
            self.assertIsNone(tx.find_receipt("unrelated", "key", {}))
        with self.db.transaction() as tx:
            with self.assertRaises(StorageError):
                self.registry.register(tx, raw, kind="different", created_at=NOW)

    def test_projection_rejects_absent_cross_run_or_projection_source(self):
        raw = self.store.publish_raw("run_one", b"source")
        self.register(raw)
        projection = self.store.publish_projection(
            "run_one", b"public", source_artifact_id=raw.reference.artifact_id,
            projection_rule_version=1,
        )
        self.register(projection)
        for source, run_id in (
            ("missing", "run_one"),
            (raw.reference.artifact_id, "run_two"),
            (projection.reference.artifact_id, "run_one"),
        ):
            with self.subTest(source=source, run_id=run_id):
                invalid = ArtifactRecord(
                    run_id, ArtifactRef("artifact_invalid", "0" * 64, 0, "redacted_projection"), source, 1,
                )
                with self.db.transaction() as tx:
                    with self.assertRaises(sqlite3.IntegrityError):
                        self.registry.register(tx, invalid, kind="display", created_at=NOW)
                    with self.assertRaises(StorageError):
                        tx.commit()
                self.assertIsNone(self.registry.get_artifact("artifact_invalid"))

    def test_database_enforces_registration_immutability_and_source_retention(self):
        raw = self.store.publish_raw("run_one", b"source")
        self.register(raw)
        projection = self.store.publish_projection(
            "run_one", b"display", source_artifact_id=raw.reference.artifact_id,
            projection_rule_version=1,
        )
        self.register(projection)
        for sql in (
            "UPDATE artifacts SET size=1 WHERE id=?",
            "UPDATE artifacts SET run_id='run_two' WHERE id=?",
            "DELETE FROM artifacts WHERE id=?",
        ):
            with self.subTest(sql=sql):
                with self.db.transaction() as tx:
                    with self.assertRaises(sqlite3.IntegrityError):
                        tx.execute(sql, (raw.reference.artifact_id,))
        self.assertEqual(self.registry.get_artifact(raw.reference.artifact_id), raw)

    def test_unknown_run_cannot_register_artifact(self):
        record = self.store.publish_raw("run_missing", b"content")
        with self.db.transaction() as tx:
            with self.assertRaises(sqlite3.IntegrityError):
                self.registry.register(tx, record, kind="evidence", created_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()


if __name__ == "__main__":
    unittest.main()
