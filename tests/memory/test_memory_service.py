"""Explicit memory use cases and upgrades through the business migration runner."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.backups.business import backup_business
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.memory import (
    MemoryAccess, MemoryConflict, MemoryDetails, MemoryIntentRequired, MemoryNotFound,
    MemoryScope, MemoryScopeError, MemoryService, SensitiveMemoryError,
)
from devflow.memory.service import rebuild_search_index, verify_search_index
from devflow.application.common.errors import IdempotencyConflict, MigrationError, StorageError


NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
ONE = MemoryScope("workspace", "workspace_one")
TWO = MemoryScope("workspace", "workspace_two")
USER = MemoryScope("user", "profile_one")
DETAILS = MemoryDetails("Python tests", "Use pytest when checking the Python app.")
MEMORY_MIGRATIONS = ("0051_memory_records.sql", "0052_memory_candidates.sql")
ACCESS = MemoryAccess(user_id=USER.id, workspace_ids=frozenset({ONE.id, TWO.id}))


class MemoryServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        root = Path(directory.name)
        template = SqliteDatabase(root / "prior.sqlite3")
        prior_migrations = root / "prior_migrations"
        shutil.copytree(
            template.migrations_dir, prior_migrations,
            ignore=lambda _, names: [name for name in names if name.endswith(".sql") and name >= MEMORY_MIGRATIONS[0]],
        )
        cls.prior_migrations = prior_migrations
        cls.template_path = template.path
        cls.base_version = SqliteDatabase(template.path, migrations_dir=prior_migrations).initialize()

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.db = SqliteDatabase(root / "business.sqlite3")
        shutil.copyfile(self.template_path, self.db.path)
        self.base = SqliteDatabase(self.db.path, migrations_dir=self.prior_migrations)
        with self.base.transaction() as tx:
            for identity, scope in enumerate((ONE, TWO), start=1):
                tx.execute(
                    "INSERT INTO workspaces VALUES (?, ?, ?, ?, ?)",
                    (scope.id, "Same name", f"C:/{scope.id}", f"1:{identity}", NOW.isoformat()),
                )
            tx.execute("INSERT INTO sessions VALUES ('session_one', ?, 'Session', NULL, ?)", (ONE.id, NOW.isoformat()))
            tx.commit()
        self.baseline = self.core_facts()
        self.service = MemoryService(self.db, access=ACCESS, clock=lambda: NOW)

    def core_facts(self) -> dict[str, list[tuple]]:
        with self.base.snapshot() as reader:
            return {table: [tuple(row) for row in reader.execute(f"SELECT * FROM {table}")]
                    for table in ("workspaces", "sessions", "messages", "runs", "artifacts")}

    def save(self, scope=ONE, details=DETAILS, key="save-1"):
        kind = "user_preference" if scope.type == "user" else "project_convention"
        return self.service.save(
            scope=scope, kind=kind, details=details, idempotency_key=key, user_intent=True,
        )

    def test_migration_upgrade_restart_and_downgrade_rejection(self) -> None:
        current_version = self.db.initialize()
        self.assertGreaterEqual(current_version, self.base_version + len(MEMORY_MIGRATIONS))
        self.assertEqual(self.core_facts(), self.baseline)
        original = self.save()
        reopened = SqliteDatabase(self.base.path, migrations_dir=self.db.migrations_dir)
        self.assertEqual(reopened.initialize(), current_version)
        with reopened.snapshot() as reader:
            history = reopened.inspect_migration_history(reader)
            self.assertEqual(len(history), current_version)
            self.assertEqual(tuple(row[1] for row in history[self.base_version:self.base_version + 2]), MEMORY_MIGRATIONS)
        service = MemoryService(reopened, access=ACCESS)
        self.assertEqual(service.get(scope=ONE, memory_id=original.memory_id), original)
        backup = reopened.path.with_name("copied.sqlite3")
        with reopened.write_barrier.hold() as frozen:
            backup_business(reopened, frozen, backup)
        copied_db = SqliteDatabase(backup, migrations_dir=reopened.migrations_dir)
        copies = MemoryService(copied_db, access=ACCESS, clock=lambda: NOW)
        self.assertEqual(copies.search(scope=ONE, query="pytest"), (original,))
        with self.assertRaises(MigrationError):
            self.base.initialize()
        self.assertEqual(self.core_facts(), self.baseline)

    def test_failed_migration_preserves_old_database(self) -> None:
        broken_migrations = self.db.path.parent / "broken_migrations"
        shutil.copytree(self.db.migrations_dir, broken_migrations)
        with (broken_migrations / MEMORY_MIGRATIONS[-1]).open("a", encoding="utf-8") as script:
            script.write("\nSELECT * FROM nonexistent_memory_migration_probe;\n")
        with self.assertRaises(sqlite3.OperationalError):
            SqliteDatabase(self.db.path, migrations_dir=broken_migrations).initialize()
        self.assertEqual(self.base.initialize(), self.base_version)
        self.assertEqual(self.core_facts(), self.baseline)
        with self.base.snapshot() as reader:
            self.assertIsNone(reader.execute("SELECT name FROM sqlite_master WHERE name='memory_records'").fetchone())

    def test_user_intent_scope_and_cross_scope_record_identity(self) -> None:
        self.db.initialize()
        with self.assertRaises(MemoryIntentRequired):
            self.service.save(scope=ONE, kind="project_convention", details=DETAILS, idempotency_key="key")
        self.assertEqual(self.service.list(scope=ONE), ())
        one = self.save()
        user = self.save(USER)
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), (one,))
        self.assertEqual(self.service.search(scope=USER, query="pytest"), (user,))
        self.assertEqual(self.service.search(scope=TWO, query="pytest"), ())
        with self.assertRaises(MemoryNotFound):
            self.service.get(scope=TWO, memory_id=one.memory_id)
        with self.assertRaises(MemoryNotFound):
            self.service.forget(scope=TWO, memory_id=one.memory_id, user_intent=True)
        restricted = MemoryService(self.db, access=MemoryAccess(workspace_ids=frozenset({TWO.id, "missing"})))
        for scope in (ONE, USER, MemoryScope("workspace", "missing")):
            with self.subTest(scope=scope), self.assertRaises(MemoryScopeError):
                restricted.search(scope=scope, query="pytest")
        with self.assertRaises(TypeError):
            MemoryService(self.db, access=None)

    def test_revision_idempotency_conflict_revoke_and_expiry(self) -> None:
        self.db.initialize()
        original = self.save()
        self.assertEqual(self.save(), original)
        with self.assertRaises(IdempotencyConflict):
            self.save(details=replace(DETAILS, applies_when="Only in CI"))
        arguments = dict(
            scope=ONE, memory_id=original.memory_id, expected_revision=1,
            details=replace(DETAILS, content="Use unittest."), idempotency_key="revise-1", user_intent=True,
        )
        revised = self.service.revise(**arguments)
        self.assertEqual(self.service.revise(**arguments), revised)
        self.assertEqual(revised.revision, 2)
        self.assertNotEqual(revised.source.sha256, original.source.sha256)
        self.assertEqual(self.service.get(scope=ONE, memory_id=original.memory_id, revision=1).status, "superseded")
        with self.assertRaises(MemoryConflict):
            self.service.revise(**(arguments | {"idempotency_key": "stale-key"}))
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), ())
        self.assertEqual(self.service.search(scope=ONE, query="unittest"), (revised,))
        for _ in range(2):
            self.service.revoke(scope=ONE, memory_id=original.memory_id, expected_revision=2, user_intent=True)
        self.assertEqual(self.service.search(scope=ONE, query="unittest"), ())
        self.assertEqual(self.service.get(scope=ONE, memory_id=original.memory_id).status, "revoked")
        self.save(details=replace(DETAILS, expires_at=NOW - timedelta(seconds=1)), key="expired")
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), ())

    def test_forget_removes_all_content_and_blocks_replay(self) -> None:
        self.db.initialize()
        original = self.save()
        arguments = dict(
            scope=ONE, memory_id=original.memory_id, expected_revision=1,
            details=replace(DETAILS, content="Use unittest."), idempotency_key="revise-1", user_intent=True,
        )
        self.service.revise(**arguments)
        with self.db.snapshot() as reader:
            original_row = reader.execute("SELECT * FROM memory_records WHERE revision=1").fetchone()
        for _ in range(2):
            self.service.forget(scope=ONE, memory_id=original.memory_id, user_intent=True)
        self.assertEqual(self.service.list(scope=ONE, include_inactive=True), ())
        for replay in (self.save, lambda: self.service.revise(**arguments)):
            with self.assertRaises(MemoryNotFound):
                replay()
        rebuild_search_index(self.db)
        self.assertEqual(self.service.search(scope=ONE, query="unittest"), ())
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM memory_records_fts").fetchone()[0], 0)
            tombstone = reader.execute("SELECT memory_id, scope_id FROM memory_tombstones").fetchone()
            self.assertEqual(tuple(tombstone), (original.memory_id, ONE.id))
            receipts = reader.execute("SELECT response_body FROM command_receipts").fetchall()
            self.assertTrue(all("content" not in row[0] and "unittest" not in row[0] for row in receipts))
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "Invalid memory revision origin"):
                tx.execute(
                    """INSERT INTO memory_records(
                           memory_id, revision, schema_version, kind, scope_type, scope_id, title, content,
                           content_sha256, keywords, applies_when, source_kind, source_ref, source_sha256,
                           evidence_class, status, validity_version, created_at, updated_at)
                       VALUES (?, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 1, ?, ?)""",
                    tuple(original_row[column] for column in (
                        "memory_id", "kind", "scope_type", "scope_id", "title", "content", "content_sha256",
                        "keywords", "applies_when", "source_kind", "source_ref", "source_sha256",
                        "evidence_class", "created_at", "updated_at",
                    )),
                )

    def test_concurrent_duplicate_save_has_one_revision_and_one_fts_row(self) -> None:
        self.db.initialize()
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, second = tuple(workers.map(lambda _: self.save(), range(2)))
        self.assertEqual(first, second)
        self.assertEqual(self.service.list(scope=ONE, include_inactive=True), (first,))
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), (first,))
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM memory_records_fts").fetchone()[0], 1)

    def test_workspace_replacement_cannot_read_deleted_workspace_memory(self) -> None:
        self.db.initialize()
        self.save(scope=TWO)
        replacement = MemoryScope("workspace", "workspace_replaced")
        with self.db.transaction() as tx:
            original = tx.execute("SELECT * FROM workspaces WHERE id=?", (TWO.id,)).fetchone()
            tx.execute("DELETE FROM workspaces WHERE id=?", (TWO.id,))
            tx.execute(
                "INSERT INTO workspaces VALUES (?, ?, ?, ?, ?)",
                (replacement.id, original["name"], original["canonical_root"], original["root_identity"],
                 original["created_at"]),
            )
            tx.commit()
        with self.assertRaises(MemoryScopeError):
            self.service.list(scope=TWO, include_inactive=True)
        service = MemoryService(self.db, access=MemoryAccess(workspace_ids=frozenset({replacement.id})))
        self.assertEqual(service.search(scope=replacement, query="pytest"), ())
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM memory_records_fts").fetchone()[0], 0)

    def test_commit_failure_rolls_back_authoritative_rows_receipts_and_fts(self) -> None:
        self.db.initialize()
        with patch.object(SqliteUnitOfWork, "commit", side_effect=sqlite3.OperationalError("injected")):
            with self.assertRaises(sqlite3.OperationalError):
                self.save()
        self.assertEqual(self.service.list(scope=ONE, include_inactive=True), ())
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), ())
        first = self.save()
        with patch.object(SqliteUnitOfWork, "commit", side_effect=sqlite3.OperationalError("injected")):
            with self.assertRaises(sqlite3.OperationalError):
                self.service.forget(scope=ONE, memory_id=first.memory_id, user_intent=True)
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), (first,))
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM memory_tombstones").fetchone()[0], 0)

    def test_sensitive_input_index_repair_and_scoped_recall_setting(self) -> None:
        self.db.initialize()
        for private_text in (
            "api_key=example-only-test-credential", "Cookie: session=example",
            "Example person: test@example.invalid", "-----BEGIN PRIVATE KEY-----",
        ):
            with self.subTest(private_text=private_text), self.assertRaises(SensitiveMemoryError) as error:
                self.save(details=replace(DETAILS, applies_when=private_text))
            self.assertNotIn(private_text, str(error.exception))
        first = self.save()
        second = self.save(scope=TWO)
        self.service.set_recall_enabled(scope=ONE, enabled=False, idempotency_key="pause", user_intent=True)
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), ())
        self.assertEqual(self.service.get(scope=ONE, memory_id=first.memory_id), first)
        self.assertEqual(self.service.search(scope=TWO, query="pytest"), (second,))
        self.service.set_recall_enabled(scope=ONE, enabled=True, idempotency_key="resume", user_intent=True)
        self.service.set_recall_enabled(scope=ONE, enabled=False, idempotency_key="pause", user_intent=True)
        with self.db.transaction() as tx:
            tx.execute("DELETE FROM memory_records_fts")
            tx.commit()
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), ())
        with self.assertRaises(StorageError):
            verify_search_index(self.db)
        rebuild_search_index(self.db)
        verify_search_index(self.db)
        self.assertEqual(self.service.search(scope=ONE, query="pytest"), (first,))
