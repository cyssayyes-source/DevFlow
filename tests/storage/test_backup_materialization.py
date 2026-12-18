"""Registered raw/projection closure copied from actual standalone database images."""

from contextlib import closing
import shutil
import sqlite3
import time
import unittest
from unittest.mock import patch

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.backups import verify_backup
from devflow.infrastructure.backups.materialize import BackupMaterializationError, materialize_backup
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.artifacts import ArtifactError
from devflow.application.common.errors import StorageError
from tests.storage import test_backup_verification as fixtures


class BackupMaterializationTests(unittest.IsolatedAsyncioTestCase):
    write_manifest = fixtures.BackupVerificationTests.write_manifest

    async def asyncSetUp(self):
        await fixtures.BackupVerificationTests.asyncSetUp(self)
        self.stage = self.root / "stage"
        self.stage.mkdir()
        (self.stage / "artifacts").mkdir()
        for name in ("business.sqlite3", "checkpoints.sqlite3"):
            shutil.copyfile(self.package / name, self.stage / name)
        self.database = SqliteDatabase(self.source / "business.sqlite3")
        self.store = LocalArtifactStore(self.source / "artifacts", SqliteArtifactRegistry(self.database),
            catalog_registry=SqliteCatalogArtifactRegistry(self.database))

    def produce(self):
        return materialize_backup(self.stage, self.store, backup_id="produced_backup", created_at=fixtures.NOW,
                                  expires=time.monotonic() + 30)

    async def test_complete_raw_projection_catalog_and_nested_position_closure(self):
        orphan = self.store.publish_raw("run_one", b"unregistered evidence")
        before = {path.name: path.read_bytes() for path in (self.source / "artifacts").iterdir()}
        with patch.object(SqliteDatabase, "initialize", side_effect=AssertionError("No source or target migration")):
            manifest = self.produce()
            verified = verify_backup(self.stage)
        self.assertEqual(verified.manifest, manifest)
        self.assertEqual((verified.checkpoint_rows, verified.write_rows), (2, 1))
        self.assertEqual(manifest.runs, self.manifest.runs)
        self.assertEqual(set(manifest.artifacts), set(self.manifest.artifacts))
        self.assertNotIn(orphan.reference.artifact_id, {entry.artifact_id for entry in manifest.artifacts})
        for entry in manifest.artifacts:
            self.assertEqual((self.stage / entry.path).read_bytes(), (self.source / entry.path).read_bytes())
        self.assertEqual({path.name: path.read_bytes() for path in (self.source / "artifacts").iterdir()}, before)

    async def test_missing_registered_raw_never_finishes_manifest(self):
        (self.source / f"artifacts/{self.raw.reference.artifact_id}.blob").unlink()
        with self.assertRaises(ArtifactError):
            self.produce()
        self.assertFalse((self.stage / "manifest.json").exists())

    async def test_live_registry_failure_is_source_fault_for_both_artifact_owners(self):
        for method in ("read_internal", "read_catalog"):
            with self.subTest(method=method):
                for file in (self.stage / "artifacts").iterdir():
                    file.unlink()

                def fail_registry(*args, **kwargs):
                    with self.database.snapshot() as connection:
                        connection.execute("SELECT * FROM missing_live_registry")

                with patch.object(self.store, method, side_effect=fail_registry):
                    with self.assertRaisesRegex(StorageError, "BACKUP_SOURCE_ARTIFACT_READ_FAILED") as caught:
                        self.produce()
                self.assertIsInstance(caught.exception.__cause__, sqlite3.DatabaseError)
                self.assertFalse((self.stage / "manifest.json").exists())

    async def test_copied_registry_corruption_does_not_fault_live_source(self):
        copied = self.stage / "business.sqlite3"
        original = copied.read_bytes()
        with self.database.snapshot() as connection:
            source_before = tuple(connection.iterdump())
        for owner_kind in ("run", "catalog"):
            with self.subTest(owner_kind=owner_kind):
                for file in (self.stage / "artifacts").iterdir():
                    file.unlink()
                entry = next(item for item in self.manifest.artifacts if item.owner_kind == owner_kind)
                changed_hash = ("1" if entry.sha256[0] == "0" else "0") + entry.sha256[1:]
                self.assertIn(entry.sha256.encode(), original)
                copied.write_bytes(original.replace(entry.sha256.encode(), changed_hash.encode()))
                with closing(sqlite3.connect(copied)) as connection:
                    self.assertEqual(connection.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                with self.assertRaisesRegex(BackupMaterializationError, "BACKUP_COPIED_ARTIFACT_MISMATCH"):
                    self.produce()
                with self.database.snapshot() as connection:
                    self.assertEqual(tuple(connection.iterdump()), source_before)
                self.assertFalse((self.stage / "manifest.json").exists())

    async def test_existing_target_is_not_overwritten_or_classified_as_source_fault(self):
        target = self.stage / f"artifacts/{self.raw.reference.artifact_id}.blob"
        target.write_bytes(b"existing")
        with self.assertRaises(BackupMaterializationError):
            self.produce()
        self.assertEqual(target.read_bytes(), b"existing")
        self.assertFalse((self.stage / "manifest.json").exists())

    async def test_deadline_rejects_before_copying_artifacts(self):
        with self.assertRaisesRegex(BackupMaterializationError, "BACKUP_COPY_TIMEOUT"):
            materialize_backup(self.stage, self.store, backup_id="expired", created_at=fixtures.NOW,
                               expires=time.monotonic() - 1)
        self.assertEqual(list((self.stage / "artifacts").iterdir()), [])
        self.assertFalse((self.stage / "manifest.json").exists())

    async def test_invalid_identity_is_rejected_before_any_registered_bytes_are_read(self):
        with patch.object(self.store, "read_internal", side_effect=AssertionError("No read")), \
                patch.object(self.store, "read_catalog", side_effect=AssertionError("No catalog read")):
            with self.assertRaises(BackupMaterializationError):
                materialize_backup(self.stage, self.store, backup_id="../escape", created_at=fixtures.NOW,
                                   expires=time.monotonic() + 30)
        self.assertFalse((self.stage / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
