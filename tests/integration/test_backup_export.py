"""Actual root owners, live WAL stores, private stage and complete publication."""

import asyncio
from contextlib import closing
import os
import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from devflow.infrastructure.backups import verify_backup
from devflow.infrastructure.backups.business import BackupExportError
from devflow.infrastructure.backups.manifest import BackupVerificationError
from devflow.infrastructure.backups import materialize
from devflow.infrastructure.backups.materialize import BackupMaterializationError
from devflow.infrastructure.backups.staging import PrivateBackupStage
from devflow.infrastructure.private_directory import PrivateDirectoryError
from devflow.infrastructure.write_barrier import WriteBarrierError
from devflow.runtime.backup import BackupExporter, BackupPublishedError
from devflow.runtime.capture import FrozenRuntime, RuntimeCapture
from devflow.application.common.artifacts import ArtifactError
from devflow.application.common.errors import StorageError
from tests.integration.test_run_supervision import SupervisorFixture


@unittest.skipUnless(os.name == "nt", "Windows native backup publication")
class BackupExportTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        await self.watch()
        self.parent = self.root / "backups"
        self.parent.mkdir()
        self.capture = RuntimeCapture(self.activity, self.store, self.saver)
        self.exporter = BackupExporter(self.capture, self.parent)

    def facts_copy(self):
        with self.db.snapshot() as connection:
            return tuple(connection.iterdump())

    def final_paths(self):
        return list(self.parent.glob("backup_*"))

    async def test_full_package_preserves_original_run_and_every_registered_artifact(self):
        orphan = self.store.publish_raw(self.identity.run_id, b"unregistered output")
        before = self.facts_copy()
        result = await self.exporter.export()
        verified = verify_backup(result.path)
        self.assertEqual(verified.manifest_sha256, result.manifest_sha256)
        self.assertEqual(verified.manifest.backup_id, result.backup_id)
        self.assertEqual(verified.manifest.runs[0].status, "running")
        self.assertEqual(self.final_paths(), [result.path])
        self.assertEqual(list(self.parent.glob("pending_*")), [])
        self.assertEqual(self.facts_copy(), before)
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.assertFalse(self.supervisor._task.done())
        self.assertNotIn(orphan.reference.artifact_id, {entry.artifact_id for entry in verified.manifest.artifacts})
        for entry in verified.manifest.artifacts:
            self.assertEqual((result.path / entry.path).read_bytes(), (self.root / entry.path).read_bytes())
        with closing(sqlite3.connect(result.path / "business.sqlite3")) as copied:
            self.assertEqual(tuple(copied.iterdump()), before)
        self.assertEqual(await self.exporter.wait(), result)
        self.retained()

    async def test_missing_registered_raw_stops_health_and_never_publishes(self):
        with self.db.snapshot() as connection:
            artifact_id = connection.execute("SELECT id FROM artifacts WHERE classification='restricted_raw' LIMIT 1").fetchone()[0]
        path = self.root / "artifacts" / (artifact_id + ".blob")
        content = path.read_bytes()
        path.unlink()
        try:
            with self.assertRaises(ArtifactError):
                await self.exporter.export()
            self.assertEqual(self.final_paths(), [])
            self.assertEqual(len(list(self.parent.glob("pending_*"))), 1)
            self.assertEqual(self.health.snapshot().status, "storage_fault")
            self.assertTrue(self.coordinator._closed)
            self.retained()
        finally:
            path.write_bytes(content)

    async def test_live_artifact_registry_sql_failure_stops_original_owners(self):
        original_read, original_connect = self.store.read_internal, self.db._connect
        denied = []

        def authorize(action, table, column, database, trigger):
            if action == sqlite3.SQLITE_READ and table == "artifacts":
                denied.append((table, column))
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        def source_connect(*, readonly=False):
            connection = original_connect(readonly=readonly)
            if readonly:
                connection.set_authorizer(authorize)
            return connection

        def read(*args, **kwargs):
            with patch.object(self.db, "_connect", source_connect):
                return original_read(*args, **kwargs)

        with patch.object(self.store, "read_internal", side_effect=read):
            with self.assertRaisesRegex(StorageError, "BACKUP_SOURCE_ARTIFACT_READ_FAILED") as caught:
                await self.exporter.export()
        self.assertIsInstance(caught.exception.__cause__, sqlite3.DatabaseError)
        self.assertTrue(denied)
        self.assertEqual(self.final_paths(), [])
        pending, = self.parent.glob("pending_*")
        self.assertFalse((pending / "manifest.json").exists())
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.retained()

    async def test_destination_failure_preserves_source_health_and_original_owners(self):
        before = self.facts_copy()
        with patch.object(materialize, "_write_new", side_effect=PermissionError("destination full")):
            with self.assertRaises(BackupMaterializationError):
                await self.exporter.export()
        self.assertEqual(self.final_paths(), [])
        self.assertEqual(self.facts_copy(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.supervisor._task.done())
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        result = await self.exporter.export()
        self.assertEqual(verify_backup(result.path).manifest_sha256, result.manifest_sha256)

    async def test_cancelled_passive_waiters_keep_original_copy_and_freeze(self):
        entered, release = threading.Event(), threading.Event()
        original = materialize.materialize_backup

        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(15):
                raise AssertionError("Test copy was not released")
            return original(*args, **kwargs)

        with patch("devflow.runtime.backup.materialize_backup", side_effect=blocked):
            caller = asyncio.create_task(self.exporter.export())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                before = self.facts_copy()
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                waiter = asyncio.create_task(self.exporter.wait())
                await asyncio.sleep(0)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                self.at(5)
                await asyncio.sleep(0.04)
                self.assertEqual(self.facts_copy(), before)
                self.assertEqual(self.final_paths(), [])
                with self.assertRaises(WriteBarrierError):
                    with self.db.transaction():
                        pass
            finally:
                release.set()
                result = await self.exporter.wait()
                await asyncio.gather(caller, return_exceptions=True)
        self.assertEqual(verify_backup(result.path).manifest_sha256, result.manifest_sha256)
        self.assertEqual(self.facts()["active_seconds"], 5)
        self.assertFalse(self.health.snapshot().maintenance_reasons)

    async def test_cancelled_export_owner_joins_capture_before_releasing_stage(self):
        entered, release = threading.Event(), threading.Event()
        original = materialize.materialize_backup
        stage_was_held = []
        stages = []
        original_publish = PrivateBackupStage.publish

        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(15):
                raise AssertionError("Test copy was not released")
            return original(*args, **kwargs)

        def publish(stage, name):
            stage.require_held()
            stage_was_held.append(True)
            return original_publish(stage, name)

        original_require = PrivateBackupStage.require_held

        def require(stage):
            if not stages:
                stages.append(stage)
            original_require(stage)

        with patch("devflow.runtime.backup.materialize_backup", side_effect=blocked), \
                patch.object(PrivateBackupStage, "publish", publish), \
                patch.object(PrivateBackupStage, "require_held", require):
            caller = asyncio.create_task(self.exporter.export())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                self.exporter._task.cancel()
                await asyncio.sleep(0)
                self.exporter._task.cancel()
                await asyncio.sleep(0.02)
                self.assertFalse(self.exporter._task.done())
                self.assertTrue(stages[0]._active)
                with self.assertRaises(WriteBarrierError):
                    with self.db.transaction():
                        pass
            finally:
                release.set()
                outcome, = await asyncio.gather(caller, return_exceptions=True)
                await asyncio.gather(self.capture._task, return_exceptions=True)
        self.assertIsInstance(outcome, BackupPublishedError)
        self.assertEqual(stage_was_held, [True])
        self.assertEqual(verify_backup(outcome.result.path).manifest_sha256, outcome.result.manifest_sha256)
        self.assertFalse(stages[0]._active)
        self.assertFalse(self.health.snapshot().maintenance_reasons)

    async def test_known_publication_survives_original_watcher_resume_error(self):
        original_publish, original_checkpoint = PrivateBackupStage.publish, self.supervisor._checkpoint
        published = False

        def publish(stage, name):
            nonlocal published
            result = original_publish(stage, name)
            published = True
            return result

        def checkpoint():
            if published:
                raise sqlite3.OperationalError("resume after committed backup")
            return original_checkpoint()

        with patch.object(PrivateBackupStage, "publish", publish), \
                patch.object(self.supervisor, "_checkpoint", side_effect=checkpoint):
            with self.assertRaises(BackupPublishedError) as caught:
                await self.exporter.export()
        result = caught.exception.result
        self.assertEqual(verify_backup(result.path).manifest_sha256, result.manifest_sha256)
        self.assertEqual(self.final_paths(), [result.path])
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.retained()

    async def test_expired_export_after_actual_copy_never_materializes_or_publishes(self):
        before = self.facts_copy()
        now = [0.0]
        original = FrozenRuntime.backup_checkpoints_to

        async def copy_then_expire(frozen, target, **kwargs):
            await original(frozen, target, **kwargs)
            now[0] = 61.0

        with patch("devflow.runtime.backup.time", SimpleNamespace(monotonic=lambda: now[0])), \
                patch.object(FrozenRuntime, "backup_checkpoints_to", copy_then_expire), \
                patch("devflow.runtime.backup.materialize_backup", side_effect=AssertionError("No late copy")):
            with self.assertRaisesRegex(BackupExportError, "BACKUP_EXPORT_TIMEOUT"):
                await self.exporter.export()
        pending, = self.parent.glob("pending_*")
        self.assertTrue((pending / "business.sqlite3").is_file())
        self.assertTrue((pending / "checkpoints.sqlite3").is_file())
        self.assertFalse((pending / "manifest.json").exists())
        self.assertEqual(self.final_paths(), [])
        self.assertEqual(self.facts_copy(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.assertFalse(self.supervisor._task.done())

    async def test_package_verification_failure_retains_unpublished_stage(self):
        before = self.facts_copy()
        with patch("devflow.runtime.backup.verify_backup", side_effect=BackupVerificationError("BACKUP_HASH_MISMATCH")), \
                patch.object(PrivateBackupStage, "publish", side_effect=AssertionError("No publication")):
            with self.assertRaises(BackupVerificationError):
                await self.exporter.export()
        pending, = self.parent.glob("pending_*")
        self.assertTrue((pending / "manifest.json").is_file())
        self.assertEqual(self.final_paths(), [])
        self.assertEqual(self.facts_copy(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.assertFalse(self.supervisor._task.done())

    async def test_copied_registry_corruption_preserves_source_health(self):
        before = self.facts_copy()
        with self.db.snapshot() as connection:
            digest = connection.execute("SELECT content_hash FROM artifacts WHERE classification='restricted_raw' LIMIT 1").fetchone()[0]
        altered = ("1" if digest[0] == "0" else "0") + digest[1:]
        original = FrozenRuntime.backup_checkpoints_to

        async def copy_then_corrupt(frozen, target, **kwargs):
            await original(frozen, target, **kwargs)
            path = target.parent / "business.sqlite3"
            content = path.read_bytes()
            self.assertIn(digest.encode(), content)
            path.write_bytes(content.replace(digest.encode(), altered.encode()))
            with closing(sqlite3.connect(path)) as connection:
                self.assertEqual(connection.execute("PRAGMA integrity_check").fetchall(), [("ok",)])

        with patch.object(FrozenRuntime, "backup_checkpoints_to", copy_then_corrupt):
            with self.assertRaisesRegex(BackupMaterializationError, "BACKUP_COPIED_ARTIFACT_MISMATCH"):
                await self.exporter.export()
        pending, = self.parent.glob("pending_*")
        self.assertFalse((pending / "manifest.json").exists())
        self.assertEqual(self.final_paths(), [])
        self.assertEqual(self.facts_copy(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.assertFalse(self.supervisor._task.done())

    async def test_existing_final_directory_is_never_replaced(self):
        identifier = "f" * 32
        final = self.parent / ("backup_" + identifier)
        final.mkdir()
        sentinel = final / "existing"
        sentinel.write_bytes(b"original backup directory")
        before = self.facts_copy()
        with patch("devflow.runtime.backup.uuid4", return_value=SimpleNamespace(hex=identifier)):
            with self.assertRaises(PrivateDirectoryError):
                await self.exporter.export()
        self.assertEqual(sentinel.read_bytes(), b"original backup directory")
        self.assertEqual(list(final.iterdir()), [sentinel])
        pending, = self.parent.glob("pending_*")
        self.assertEqual(verify_backup(pending).manifest.backup_id, "backup_" + identifier)
        self.assertEqual(self.facts_copy(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.assertFalse(self.supervisor._task.done())


if __name__ == "__main__":
    unittest.main()
