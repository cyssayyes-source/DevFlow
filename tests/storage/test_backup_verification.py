"""Real SQLite backup images and registered raw/catalog data, never an exporter."""

from contextlib import closing
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from langgraph.checkpoint.base import empty_checkpoint

from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement, SqliteCatalogArtifactRegistry
from devflow.infrastructure.backups import BackupVerificationError, decode_manifest, encode_manifest, verify_backup
from devflow.infrastructure.backups import verify as verifier
from devflow.infrastructure.backups.manifest import (
    ArtifactEntry, BackupManifest, CheckpointReference, MAX_MANIFEST_BYTES, Migration, PackageFile, PositionReference, RunBoundary,
)
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.runs.graph import DrainEvidence, GraphIdentity, GraphPosition, TaskPosition


NOW = "2026-12-06T00:00:00Z"
THREAD = "devflow:run:run_one"


def file_entry(root, name):
    data = (root / name).read_bytes()
    return PackageFile(name, len(data), hashlib.sha256(data).hexdigest())


class BackupVerificationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.package = self.root / "package"
        self.package.mkdir()
        (self.source / "artifacts").mkdir()
        (self.package / "artifacts").mkdir()
        database = SqliteDatabase(self.source / "business.sqlite3")
        database.initialize()
        # Keep the live source WAL present while exporting its committed image.
        self.keeper = sqlite3.connect(database.path)
        self.addCleanup(self.keeper.close)
        self.keeper.execute("PRAGMA wal_autocheckpoint=0")
        self.keeper.execute("SELECT count(*) FROM sqlite_master").fetchone()
        registry = SqliteArtifactRegistry(database)
        store = LocalArtifactStore(self.source / "artifacts", registry,
                                   catalog_registry=SqliteCatalogArtifactRegistry(database))
        management = CatalogArtifactManagement(database, store, owner_id="native")
        prepared = management.prepare(b'{"type":"object","additionalProperties":false}')
        with database.transaction() as tx:
            catalog = management.register(tx, prepared, created_at=NOW)
            tx.execute("INSERT INTO workspaces VALUES('workspace','fixture','C:/fixture','1:2',?)", (NOW,))
            tx.execute("INSERT INTO sessions VALUES('session','workspace','fixture',NULL,?)", (NOW,))
            tx.execute("INSERT INTO runs(id,session_id,workspace_id,status,graph_thread_id,created_at,execution_epoch,worker_id) "
                       "VALUES('run_one','session','workspace','running',?,?,1,'worker')", (THREAD, NOW))
            tx.execute("INSERT INTO provider_configurations VALUES('config',1,'openai','openai.responses.v1',"
                       "'https://api.openai.com/v1','credential_reference','generation',0,?)", (NOW,))
            tx.execute("INSERT INTO run_configurations(run_id,provider_config_id,provider_config_version,provider_id,model_id,"
                       "api_profile,graph_version,state_schema_version,execution_mode,permission_preset,execution_policy_digest,"
                       "catalog_owner_id,catalog_artifact_id,config_snapshot,config_hash,budget_limits,deadline_at) "
                       "VALUES('run_one','config',1,'openai','fixture','openai.responses.v1','fixture-v1',1,'controlled_local',"
                       "'ask',?,'native',?,'{}',?,'{}','2027-01-01T00:00:00Z')", ("0" * 64, catalog["artifact_id"], "1" * 64))
            tx.execute("INSERT INTO run_events VALUES('run_one',1,'run.created',2,1,?,'{}')", (NOW,))
            tx.execute("UPDATE runs SET last_event_seq=1 WHERE id='run_one'")
            tx.commit()
        self.raw = store.publish_raw("run_one", b"raw-project-secret-fixture")
        with database.transaction() as tx:
            registry.register(tx, self.raw, kind="evidence", created_at=NOW)
            tx.commit()
        projection = store.publish_projection("run_one", b"[redacted]", projection_rule_version=1,
                                             source_artifact_id=self.raw.reference.artifact_id)
        with database.transaction() as tx:
            registry.register(tx, projection, kind="display", created_at=NOW)
            tx.commit()
        identity = GraphIdentity("run_one", THREAD, 1, "fixture-v1", 1)
        checkpoint_path = self.source / "checkpoints.sqlite3"
        async with open_checkpoint_store(checkpoint_path) as saver:
            root = await saver.aput({"configurable": {"thread_id": THREAD, "checkpoint_ns": ""}},
                                   empty_checkpoint(), {"source": "input", "step": 0, "parents": {}}, {})
            child = await saver.aput({"configurable": {"thread_id": THREAD, "checkpoint_ns": "child:task"}},
                                    empty_checkpoint(), {"source": "loop", "step": 1, "parents": {}}, {})
            root_id, child_id = root["configurable"]["checkpoint_id"], child["configurable"]["checkpoint_id"]
            await saver.aput_writes(root, [("fixture_channel", {"opaque": "value"})], "root_task")
            position = GraphPosition(identity, root_id, ("child",),
                                     (TaskPosition("root_task", "child", "", root_id),
                                      TaskPosition("child_task", "next", "child:task", child_id)), (), "boundary")
            position_bytes = encode_graph_document(position)
            drain = encode_graph_document(DrainEvidence(identity, True, True, 0, 0, root_id))
            with database.transaction() as tx:
                tx.execute("INSERT INTO graph_segments VALUES('segment_one','run_one',1,'worker','start',?,'{}','settled',?,?,NULL,?,?)",
                           ("2" * 64, position_bytes.decode(), drain.decode(), NOW, NOW))
                tx.commit()
            self.assertGreater((self.source / "business.sqlite3-wal").stat().st_size, 0)
            self.assertGreater((self.source / "checkpoints.sqlite3-wal").stat().st_size, 0)
            for name in ("business.sqlite3", "checkpoints.sqlite3"):
                with closing(sqlite3.connect((self.source / name).as_uri() + "?mode=ro", uri=True)) as live, \
                     closing(sqlite3.connect(self.package / name)) as target:
                    live.backup(target)
        entries = []
        for record in (self.raw, projection):
            ref = record.reference
            name = f"artifacts/{ref.artifact_id}.blob"
            shutil.copyfile(self.source / name, self.package / name)
            entries.append(ArtifactEntry(ref.artifact_id, name, "run", record.run_id, ref.classification,
                                         ref.size_bytes, ref.sha256, record.source_artifact_id, record.projection_rule_version))
        ref = prepared.record.reference
        self.catalog_id = ref.artifact_id
        name = f"artifacts/{ref.artifact_id}.blob"
        shutil.copyfile(self.source / name, self.package / name)
        entries.append(ArtifactEntry(ref.artifact_id, name, "catalog", "native", ref.classification,
                                     ref.size_bytes, ref.sha256, None, None))
        with database.snapshot() as connection:
            migrations = tuple(Migration(*row) for row in connection.execute("SELECT version,name,checksum FROM schema_migrations ORDER BY version"))
        self.manifest = BackupManifest(1, "backup_fixture", NOW, file_entry(self.package, "business.sqlite3"),
                                       file_entry(self.package, "checkpoints.sqlite3"), migrations,
                                       "langgraph-checkpoint-sqlite", "3.1.3", "devflow.checkpoints.sqlite.v1",
                                       (RunBoundary("run_one", "running", 1, 1, THREAD, "fixture-v1", 1,
                                                    (PositionReference("segment_one", hashlib.sha256(position_bytes).hexdigest(),
                                                                       (CheckpointReference("", root_id),
                                                                        CheckpointReference("child:task", child_id))),)),), tuple(entries))
        self.write_manifest()

    def write_manifest(self):
        (self.package / "manifest.json").write_bytes(encode_manifest(self.manifest))

    def mutate_database(self, name, sql, parameters=()):
        with closing(sqlite3.connect(self.package / name)) as connection:
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.execute(sql, parameters)
            connection.commit()
        self.manifest = replace(self.manifest, **{"business" if name == "business.sqlite3" else "checkpoints": file_entry(self.package, name)})
        self.write_manifest()

    def snapshot_files(self):
        return {str(path.relative_to(self.package)): (path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns)
                for path in self.package.rglob("*") if path.is_file()}

    async def test_valid_actual_sqlite_backup_preserves_wal_contents_and_source_bytes(self):
        before = self.snapshot_files()
        with patch.object(SqliteDatabase, "initialize", side_effect=AssertionError("must not migrate")):
            result = verify_backup(self.package)
        self.assertEqual(result.manifest, self.manifest)
        self.assertEqual((result.checkpoint_rows, result.write_rows), (2, 1))
        self.assertEqual(self.snapshot_files(), before)
        self.assertEqual(result.manifest.runs[0].status, "running")
        self.assertFalse(hasattr(result, "execution_allowed"))

    async def test_missing_raw_is_rejected_even_with_projection_present(self):
        (self.package / f"artifacts/{self.raw.reference.artifact_id}.blob").unlink()
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)

    async def test_missing_catalog_is_rejected(self):
        (self.package / f"artifacts/{self.catalog_id}.blob").unlink()
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)

    async def test_missing_database_is_not_created(self):
        path = self.package / "business.sqlite3"
        path.unlink()
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)
        self.assertFalse(path.exists())

    async def test_manifest_omitting_registered_artifact_is_rejected(self):
        omitted = self.manifest.artifacts[-1]
        self.manifest = replace(self.manifest, artifacts=self.manifest.artifacts[:-1])
        (self.package / omitted.path).unlink()
        self.write_manifest()
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_ARTIFACT_MISMATCH"):
            verify_backup(self.package)

    async def test_wrong_blob_hash_and_size_are_rejected(self):
        path = self.package / self.manifest.artifacts[0].path
        original = path.read_bytes()
        for content in (b"x" * len(original), original + b"x"):
            with self.subTest(length=len(content)):
                path.write_bytes(content)
                with self.assertRaises(BackupVerificationError):
                    verify_backup(self.package)

    async def test_database_hash_mismatch_is_rejected(self):
        self.manifest = replace(self.manifest, business=replace(self.manifest.business, sha256="f" * 64))
        self.write_manifest()
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CONTENT_MISMATCH"):
            verify_backup(self.package)

    async def test_missing_child_checkpoint_breaks_database_pair(self):
        self.mutate_database("checkpoints.sqlite3", "DELETE FROM checkpoints WHERE checkpoint_ns='child:task'")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CHECKPOINT_REFERENCE"):
            verify_backup(self.package)

    async def test_orphan_pending_write_is_rejected(self):
        self.mutate_database("checkpoints.sqlite3", "UPDATE writes SET checkpoint_id='missing'")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CHECKPOINT_REFERENCE"):
            verify_backup(self.package)

    async def test_orphan_parent_checkpoint_is_rejected(self):
        self.mutate_database("checkpoints.sqlite3", "UPDATE checkpoints SET parent_checkpoint_id='missing'")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CHECKPOINT_REFERENCE"):
            verify_backup(self.package)

    async def test_unknown_checkpoint_schema_is_rejected(self):
        self.mutate_database("checkpoints.sqlite3", "CREATE VIEW foreign_view AS SELECT 1")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CHECKPOINT_UNSUPPORTED"):
            verify_backup(self.package)

    async def test_self_parent_checkpoint_is_rejected(self):
        self.mutate_database("checkpoints.sqlite3", "UPDATE checkpoints SET parent_checkpoint_id=checkpoint_id")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CHECKPOINT_CYCLE"):
            verify_backup(self.package)

    async def test_two_checkpoint_parent_cycle_is_rejected(self):
        self.mutate_database("checkpoints.sqlite3", "INSERT INTO checkpoints SELECT thread_id,checkpoint_ns,'second',"
            "checkpoint_id,type,checkpoint,metadata FROM checkpoints WHERE checkpoint_ns=''")
        self.mutate_database("checkpoints.sqlite3", "UPDATE checkpoints SET parent_checkpoint_id='second' "
            "WHERE checkpoint_ns='' AND checkpoint_id<>'second'")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CHECKPOINT_CYCLE"):
            verify_backup(self.package)

    async def test_business_schema_change_cannot_hide_behind_original_migration_history(self):
        self.mutate_database("business.sqlite3", "DROP TRIGGER retained_agent_plan")
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)

    async def test_future_business_version_is_rejected_without_write(self):
        self.mutate_database("business.sqlite3", "PRAGMA user_version=9999")
        before = self.snapshot_files()
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)
        self.assertEqual(before, self.snapshot_files())

    async def test_tampered_migration_history_is_rejected(self):
        self.mutate_database("business.sqlite3", "UPDATE schema_migrations SET checksum=? WHERE version=1", ("f" * 64,))
        self.manifest = replace(self.manifest, migrations=(replace(self.manifest.migrations[0], sha256="f" * 64),
                                                           *self.manifest.migrations[1:]))
        self.write_manifest()
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)

    async def test_foreign_database_is_rejected(self):
        path = self.package / "business.sqlite3"
        path.unlink()
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("CREATE TABLE unrelated(value)")
        self.manifest = replace(self.manifest, business=file_entry(self.package, "business.sqlite3"))
        self.write_manifest()
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)

    async def test_corrupt_foreign_key_is_rejected(self):
        self.mutate_database("business.sqlite3", "DELETE FROM workspaces")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_FOREIGN_KEY"):
            verify_backup(self.package)

    async def test_run_watermark_and_manifest_position_mismatch_are_rejected(self):
        original = self.manifest
        run = original.runs[0]
        for changed in (replace(run, version=2), replace(run, last_event_seq=2),
                        replace(run, positions=(replace(run.positions[0], position_sha256="f" * 64),))):
            self.manifest = replace(original, runs=(changed,))
            self.write_manifest()
            with self.assertRaises(BackupVerificationError):
                verify_backup(self.package)

    async def test_event_gap_is_rejected(self):
        self.mutate_database("business.sqlite3", "DELETE FROM run_events")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_EVENT_BOUNDARY"):
            verify_backup(self.package)

    async def test_event_version_beyond_current_run_is_rejected(self):
        self.mutate_database("business.sqlite3", "UPDATE run_events SET run_version=9007199254740991")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_EVENT_BOUNDARY"):
            verify_backup(self.package)

    async def test_event_version_cannot_regress_but_run_may_advance_without_event(self):
        self.mutate_database("business.sqlite3", "UPDATE runs SET version=3")
        self.manifest = replace(self.manifest, runs=(replace(self.manifest.runs[0], version=3),))
        self.write_manifest()
        verify_backup(self.package)
        self.mutate_database("business.sqlite3", "UPDATE run_events SET run_version=3")
        self.mutate_database("business.sqlite3", "INSERT INTO run_events VALUES('run_one',2,'run.status_changed',2,2,?,'{}')", (NOW,))
        self.mutate_database("business.sqlite3", "UPDATE runs SET last_event_seq=2")
        self.manifest = replace(self.manifest, runs=(replace(self.manifest.runs[0], last_event_seq=2),))
        self.write_manifest()
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_EVENT_BOUNDARY"):
            verify_backup(self.package)

    async def test_sidecars_and_unlisted_files_are_rejected(self):
        for name in ("business.sqlite3-wal", "checkpoints.sqlite3-shm", "business.sqlite3-journal", "credentials.txt"):
            with self.subTest(name=name):
                path = self.package / name
                path.write_bytes(b"unlisted")
                with self.assertRaisesRegex(BackupVerificationError, "BACKUP_UNEXPECTED_FILE"):
                    verify_backup(self.package)
                path.unlink()

    async def test_hardlinked_file_is_rejected(self):
        target = self.package / self.manifest.artifacts[0].path
        os.link(target, self.root / "linked.blob")
        with self.assertRaisesRegex(BackupVerificationError, "BACKUP_UNSAFE_PATH"):
            verify_backup(self.package)

    async def test_directory_junction_or_symlink_is_rejected(self):
        directory = self.package / "artifacts"
        original = self.root / "original-artifacts"
        directory.rename(original)
        if os.name == "nt":
            result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(directory), str(original)],
                                    capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            directory.symlink_to(original, target_is_directory=True)
        try:
            with self.assertRaisesRegex(BackupVerificationError, "BACKUP_UNSAFE_PATH"):
                verify_backup(self.package)
        finally:
            if os.name == "nt":
                directory.rmdir()
            else:
                directory.unlink()

    async def test_time_limit_and_invalid_timeout_fail_without_changes(self):
        before = self.snapshot_files()
        for invalid in (True, 0, -1, float("nan"), float("inf"), 121):
            with self.subTest(timeout=invalid):
                with self.assertRaisesRegex(BackupVerificationError, "BACKUP_INSPECTION_LIMIT"):
                    verify_backup(self.package, timeout_seconds=invalid)
        with patch.object(verifier.time, "monotonic", side_effect=(0.0, 2.0)):
            with self.assertRaisesRegex(BackupVerificationError, "BACKUP_INSPECTION_TIMEOUT"):
                verify_backup(self.package, timeout_seconds=1.0)
        self.assertEqual(before, self.snapshot_files())

    async def test_truncated_database_is_rejected(self):
        path = self.package / "business.sqlite3"
        path.write_bytes(path.read_bytes()[:8192])
        self.manifest = replace(self.manifest, business=file_entry(self.package, "business.sqlite3"))
        self.write_manifest()
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)

    async def test_older_business_schema_requires_explicit_compatibility(self):
        version = len(self.manifest.migrations)
        self.mutate_database("business.sqlite3", "DELETE FROM schema_migrations WHERE version=?", (version,))
        self.mutate_database("business.sqlite3", f"PRAGMA user_version={version - 1}")
        self.manifest = replace(self.manifest, migrations=self.manifest.migrations[:-1])
        self.write_manifest()
        with self.assertRaises(BackupVerificationError):
            verify_backup(self.package)

    async def test_changed_bytes_during_inspection_are_rejected(self):
        original = verifier._business
        def inspect(*arguments):
            original(*arguments)
            target = self.package / self.manifest.artifacts[0].path
            target.write_bytes(b"x" * target.stat().st_size)
        with patch.object(verifier, "_business", side_effect=inspect):
            with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CHANGED"):
                verify_backup(self.package)

    async def test_same_bytes_replaced_identity_is_rejected(self):
        original = verifier._business
        def inspect(*arguments):
            original(*arguments)
            target = self.package / self.manifest.artifacts[0].path
            alternate = self.root / "replacement"
            alternate.write_bytes(target.read_bytes())
            os.replace(alternate, target)
        with patch.object(verifier, "_business", side_effect=inspect):
            with self.assertRaisesRegex(BackupVerificationError, "BACKUP_CHANGED"):
                verify_backup(self.package)

    async def test_closed_manifest_rejects_unknown_duplicate_and_inexact_fields(self):
        value = asdict(self.manifest)
        cases = [dict(value, extra=True), dict(value, format_version=2), dict(value, format_version=1.0),
                 dict(value, format_version=True), dict(value, saver_version="new"),
                 dict(value, business=dict(value["business"], path="../business.sqlite3")),
                 dict(value, artifacts=[dict(value["artifacts"][0], path="artifacts/../outside")]),
                 dict(value, artifacts=[value["artifacts"][0], value["artifacts"][0]]),
                 dict(value, runs=[dict(value["runs"][0], version=1.0)])]
        for document in cases:
            with self.subTest(document=list(document)):
                with self.assertRaises(BackupVerificationError):
                    decode_manifest(json.dumps(document).encode())
        for content in (b'{"format_version":1,"format_version":1}', b"x" * (MAX_MANIFEST_BYTES + 1),
                        b"[" * 1000, b'{"value":NaN}'):
            with self.assertRaises(BackupVerificationError):
                decode_manifest(content)

    async def test_readonly_migration_inspection_cannot_create_missing_file(self):
        missing = self.root / "missing.sqlite3"
        with self.assertRaises(sqlite3.OperationalError):
            sqlite3.connect(missing.as_uri() + "?mode=ro", uri=True)
        self.assertFalse(missing.exists())


if __name__ == "__main__":
    unittest.main()
