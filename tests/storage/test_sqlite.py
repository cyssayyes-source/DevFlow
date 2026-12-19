"""A0 concurrency evidence using actual SQLite connections and barriers."""

import shutil
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase, request_digest
from devflow.infrastructure.sqlite.repositories import run_cancellation
from devflow.application.common.errors import IdempotencyConflict, MigrationError, StorageError


NOW = "2026-12-05T02:00:00Z"
MIGRATIONS = Path(__file__).resolve().parents[2] / "backend" / "migrations"


class SqliteTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "business.sqlite3"
        self.db = SqliteDatabase(self.path)
        self.version = self.db.initialize()
        with self.db.transaction() as tx:
            for suffix in ("one", "two"):
                tx.execute("INSERT INTO workspaces VALUES (?, ?, ?, ?, ?)",
                           (f"workspace_{suffix}", suffix, f"C:/{suffix}", f"volume:file_{suffix}", NOW))
                tx.execute("INSERT INTO sessions VALUES (?, ?, ?, NULL, ?)",
                           (f"session_{suffix}", f"workspace_{suffix}", suffix, NOW))
            tx.commit()

    def insert_run(self, tx, run_id="run_one", session="session_one", workspace="workspace_one"):
        tx.execute("""INSERT INTO runs
            (id, session_id, workspace_id, status, graph_thread_id, created_at)
            VALUES (?, ?, ?, 'queued', ?, ?)""", (run_id, session, workspace, f"devflow:run:{run_id}", NOW))

    def test_shutdown_scans_include_both_human_wait_states(self):
        with self.db.transaction() as tx:
            for suffix, status in (("two", "waiting_approval"), ("one", "waiting_input")):
                run_id = f"run_{suffix}"
                self.insert_run(tx, run_id, f"session_{suffix}", f"workspace_{suffix}")
                tx.execute("UPDATE runs SET status=? WHERE id=?", (status, run_id))
                self.assertTrue(run_cancellation.active_run(tx, run_id))
            self.assertEqual([row["id"] for row in run_cancellation.active_runs(tx)], ["run_one", "run_two"])

    def test_validation_revision_changes_on_savepoint_rollback_and_cursor_reuse(self):
        with self.db.transaction() as tx:
            cursor = tx.execute("SAVEPOINT validation")
            tx.execute("UPDATE sessions SET title='temporary' WHERE id='session_one'")
            before = tx.validation_revision()
            tx.execute("SELECT title FROM sessions").fetchall()
            self.assertEqual(tx.validation_revision(), before)
            cursor.execute("/* control via reused cursor */ ROLLBACK TO validation")
            after = tx.validation_revision()
            self.assertNotEqual(before, after)
            self.assertEqual(before[1:], after[1:])
            self.assertEqual(tx.execute("SELECT title FROM sessions WHERE id='session_one'").fetchone()[0], "one")
            tx.execute("RELEASE validation")
            self.assertNotEqual(tx.validation_revision(), after)
            before = tx.validation_revision()
            cursor = tx.execute("WITH chosen AS (SELECT 'session_one' AS id) "
                "UPDATE sessions SET title='changed' WHERE id IN (SELECT id FROM chosen) RETURNING title")
            self.assertNotEqual(tx.validation_revision(), before)
            self.assertEqual(cursor.fetchall()[0][0], "changed")
            tx.commit()
        with self.assertRaises(StorageError):
            tx.validation_revision()

    def event(self, seq, run_version=1, run_id="run_one"):
        return {"schema_version": 2, "type": "run.created", "run_id": run_id,
                "seq": seq, "run_version": run_version, "occurred_at": NOW,
                "payload": {"session_id": "session_one", "workspace_id": "workspace_one",
                            "status": "queued", "execution_mode": "controlled_local", "provider_id": "openai",
                            "model_id": "fixture-model", "api_profile": "openai.responses.v1"}}

    def append(self, tx, seq, run_version=1):
        return tx.append_events({"run_id": "run_one", "expected_run_version": run_version,
                                 "transaction_id": tx.transaction_id, "events": [self.event(seq, run_version)]})

    def count(self, table):
        with self.db.snapshot() as connection:
            return connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def test_pragmas_migrations_and_read_only_snapshot(self):
        self.assertEqual(self.db.initialize(), self.version)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(connection.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("DELETE FROM workspaces")

    def test_snapshot_rollback_failure_releases_wal_reader(self):
        class FailedRollback(sqlite3.Connection):
            def rollback(self):
                raise sqlite3.OperationalError("injected snapshot rollback failure")

        for body_fails in (False, True):
            with self.subTest(body_fails=body_fails), closing(self.db._connect()) as writer, closing(
                sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True,
                               isolation_level=None, factory=FailedRollback)
            ) as reader:
                writer.execute("PRAGMA busy_timeout=0").close()
                writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                with self.assertRaisesRegex(sqlite3.OperationalError, "snapshot rollback failure") as raised, \
                        patch.object(self.db, "_connect", return_value=reader):
                    with self.db.snapshot() as snapshot:
                        self.assertEqual(len(snapshot.execute("SELECT id FROM workspaces").fetchall()), 2)
                        writer.execute("UPDATE workspaces SET name=name || 'x' WHERE id='workspace_one'").close()
                        # A committed write beyond this reader cannot yet be checkpointed.
                        self.assertEqual(writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 1)
                        if body_fails:
                            raise ValueError("snapshot body failed")
                self.assertEqual(tuple(writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()), (0, 0, 0))
                with self.assertRaises(sqlite3.ProgrammingError):
                    reader.execute("SELECT 1")
                if body_fails:
                    self.assertIsInstance(raised.exception.__context__, ValueError)
                    self.assertEqual(str(raised.exception.__context__), "snapshot body failed")
                else:
                    self.assertIsNone(raised.exception.__context__)

    def test_terminal_retirement_migration_preserves_prior_unknown_history(self):
        previous = Path(self.directory.name) / "previous-migrations"
        previous.mkdir()
        for source in sorted(MIGRATIONS.glob("*.sql")):
            if int(source.name[:4]) <= 25:
                shutil.copy2(source, previous / source.name)
        path = Path(self.directory.name) / "upgrade.sqlite3"
        old = SqliteDatabase(path, migrations_dir=previous)
        self.assertEqual(old.initialize(), 25)
        with old.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace_one','one','C:/one','1:1',?)", (NOW,))
            tx.execute("INSERT INTO sessions VALUES ('session_one','workspace_one','one',NULL,?)", (NOW,))
            self.insert_run(tx)
            tx.execute("UPDATE runs SET status='recovering',execution_epoch=1,worker_id='worker' WHERE id='run_one'")
            tx.execute("INSERT INTO graph_segments VALUES ('old','run_one',1,'worker','start',?,'{}',"
                       "'unknown',NULL,NULL,'GRAPH_OPERATION_UNVERIFIED',?,?)", ("0" * 64, NOW, NOW))
            tx.commit()
        with old.snapshot() as connection:
            before = tuple(connection.execute("SELECT * FROM graph_segments").fetchone())
        upgraded = SqliteDatabase(path)
        self.assertEqual(upgraded.initialize(), self.version)
        with upgraded.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT * FROM graph_segments").fetchone()), before)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 0)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_explicit_commit_and_error_rollback(self):
        with self.db.transaction() as tx:
            self.insert_run(tx)
        self.assertEqual(self.count("runs"), 0)
        with self.assertRaises(RuntimeError):
            with self.db.transaction() as tx:
                self.insert_run(tx)
                self.append(tx, 1)
                tx.store_receipt("create", "key", {"body": 1}, 201, {"run_id": "run_one"}, NOW)
                raise RuntimeError("injected failure before commit")
        self.assertEqual(self.count("runs"), 0)
        self.assertEqual(self.count("run_events"), 0)
        self.assertEqual(self.count("command_receipts"), 0)

    def test_constraint_error_cannot_be_caught_and_committed(self):
        with self.db.transaction() as tx:
            self.insert_run(tx)
            with self.assertRaises(sqlite3.IntegrityError):
                self.insert_run(tx, "run_other")
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.count("runs"), 0)

    def test_rollback_failure_cannot_be_caught_and_committed(self):
        def deny_rollback(action, arg1, arg2, database, trigger):
            if action == sqlite3.SQLITE_TRANSACTION and arg1 == "ROLLBACK":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        with self.db.transaction() as tx:
            self.insert_run(tx)
            self.append(tx, 1)
            tx.store_receipt("create", "rollback_failure", {}, 201, {"run_id": "run_one"}, NOW)
            connection = tx._connection
            connection.set_authorizer(deny_rollback)
            try:
                with self.assertRaises(sqlite3.DatabaseError) as raised:
                    tx.rollback()
            finally:
                connection.set_authorizer(None)
            self.assertEqual(raised.exception.sqlite_errorcode, sqlite3.SQLITE_AUTH)
            self.assertTrue(connection.in_transaction)
            for operation in ("execute", "commit"):
                with self.subTest(operation=operation), self.assertRaises(StorageError):
                    if operation == "execute":
                        tx.execute("SELECT 1")
                    else:
                        tx.commit()
        for table in ("runs", "run_events", "command_receipts"):
            with self.subTest(table=table):
                self.assertEqual(self.count(table), 0)
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
        with self.db.write_barrier.hold() as freeze:
            freeze.require_held()

    def test_fetch_errors_cannot_be_caught_and_committed(self):
        readers = {
            "fetchone": lambda cursor: cursor.fetchone(),
            "fetchmany": lambda cursor: cursor.fetchmany(2),
            "fetchall": lambda cursor: cursor.fetchall(),
            "next": lambda cursor: next(cursor),
            "iteration": lambda cursor: list(cursor),
        }
        for name, read in readers.items():
            with self.subTest(reader=name):
                with self.db.transaction() as tx:
                    self.insert_run(tx)
                    self.append(tx, 1)
                    tx.store_receipt("create", "key", {}, 201, {"run_id": "run_one"}, NOW)
                    cursor = tx.execute(
                        "SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT abs(-9223372036854775808)"
                    )
                    self.assertEqual(cursor.fetchone()[0], 1)
                    with self.assertRaisesRegex(sqlite3.OperationalError, "integer overflow"):
                        read(cursor)
                    with self.assertRaises(StorageError):
                        tx.execute("SELECT 1")
                    with self.assertRaises(StorageError):
                        tx.commit()
                for table in ("runs", "run_events", "command_receipts"):
                    self.assertEqual(self.count(table), 0)

    def test_successful_fetches_and_iteration_exhaustion_allow_commit(self):
        with self.db.transaction() as tx:
            self.insert_run(tx)
            cursor = tx.execute("SELECT 1 AS value UNION ALL SELECT 2 UNION ALL SELECT 3")
            self.assertEqual(cursor.description[0][0], "value")
            self.assertEqual(cursor.fetchone()["value"], 1)
            cursor.arraysize = 2
            self.assertEqual([row["value"] for row in cursor.fetchmany()], [2, 3])
            self.assertIsNone(cursor.fetchone())
            self.assertEqual(cursor.fetchall(), [])
            self.assertEqual(list(cursor), [])
            with self.assertRaises(StopIteration):
                next(cursor)
            self.assertEqual([row[0] for row in tx.execute("SELECT 4 UNION ALL SELECT 5")], [4, 5])
            tx.commit()
        self.assertEqual(self.count("runs"), 1)

    def test_composite_ownership_unique_identity_and_terminal_irreversibility(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as tx:
                self.insert_run(tx, workspace="workspace_two")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO workspaces VALUES (?, ?, ?, ?, ?)",
                           ("workspace_alias", "alias", "C:/alias", "volume:file_one", NOW))
        with self.db.transaction() as tx:
            self.insert_run(tx)
            tx.execute("UPDATE runs SET status='cancelled', finished_at=? WHERE id='run_one'", (NOW,))
            self.insert_run(tx, "run_next")
            tx.commit()
        for sql in (
            "UPDATE runs SET status='queued', finished_at=NULL WHERE id='run_one'",
            "UPDATE runs SET graph_thread_id='other' WHERE id='run_next'",
            "UPDATE runs SET received_input_seq=-1 WHERE id='run_next'",
            "UPDATE runs SET applied_input_seq=1 WHERE id='run_next'",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as tx:
                    tx.execute(sql)

    def test_same_session_creation_race_has_one_winner(self):
        barrier = threading.Barrier(2)

        def create(index):
            barrier.wait(timeout=5)
            try:
                with self.db.transaction() as tx:
                    self.insert_run(tx, f"run_{index}")
                    tx.commit()
                return "created"
            except sqlite3.IntegrityError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(create, range(2)))
        self.assertCountEqual(results, ["created", "conflict"])
        self.assertEqual(self.count("runs"), 1)

    def test_workspace_claim_race_and_cross_workspace_rejection(self):
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO sessions VALUES ('session_three', 'workspace_one', 'three', NULL, ?)", (NOW,))
            self.insert_run(tx)
            self.insert_run(tx, "run_three", "session_three")
            self.insert_run(tx, "run_two", "session_two", "workspace_two")
            tx.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO workspace_claims VALUES ('workspace_one', 'run_two', ?)", (NOW,))
        barrier = threading.Barrier(2)

        def claim(run_id):
            barrier.wait(timeout=5)
            try:
                with self.db.transaction() as tx:
                    tx.execute("INSERT INTO workspace_claims VALUES ('workspace_one', ?, ?)", (run_id, NOW))
                    tx.commit()
                return "claimed"
            except sqlite3.IntegrityError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, ("run_one", "run_three")))
        self.assertCountEqual(results, ["claimed", "conflict"])
        self.assertEqual(self.count("workspace_claims"), 1)

    def test_contiguous_events_receipt_and_run_fact_commit_together(self):
        with self.db.transaction() as tx:
            self.insert_run(tx)
            result = self.append(tx, 1)
            self.assertEqual(result["status"], "staged")
            tx.store_receipt("create", "key", {"a": 1, "b": 2}, 201, {"id": "run_one"}, NOW)
            tx.commit()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT last_event_seq FROM runs").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT seq FROM run_events").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT response_status FROM command_receipts").fetchone()[0], 201)
        with self.db.transaction() as tx:
            receipt = tx.find_receipt("create", "key", {"b": 2, "a": 1})
            self.assertEqual(receipt.response_body, {"id": "run_one"})
            self.assertEqual(tx.store_receipt("create", "key", {"b": 2, "a": 1}, 500, {"bad": True}, NOW), receipt)
            with self.assertRaises(IdempotencyConflict):
                tx.find_receipt("create", "key", {"a": 2, "b": 2})
        for seq in (1, 3):
            with self.subTest(seq=seq), self.assertRaises(StorageError):
                with self.db.transaction() as tx:
                    self.append(tx, seq)
        self.assertEqual(self.count("run_events"), 1)

    def test_same_idempotency_key_race_reuses_one_committed_result(self):
        barrier = threading.Barrier(2)

        def command(index):
            barrier.wait(timeout=5)
            with self.db.transaction() as tx:
                receipt = tx.find_receipt("create", "same", {"session_id": "session_one"})
                if receipt is None:
                    self.insert_run(tx)
                    self.append(tx, 1)
                    receipt = tx.store_receipt("create", "same", {"session_id": "session_one"}, 201, {"winner": index}, NOW)
                tx.commit()
                return receipt.response_body

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(command, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.count("runs"), 1)
        self.assertEqual(self.count("run_events"), 1)
        self.assertEqual(self.count("command_receipts"), 1)

    def test_snapshot_keeps_fact_and_event_cursor_from_same_commit(self):
        with self.db.transaction() as tx:
            self.insert_run(tx)
            self.append(tx, 1)
            tx.commit()
        read_started = threading.Barrier(2)
        write_completed = threading.Barrier(2)

        def writer():
            read_started.wait(timeout=5)
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET version=2, pause_generation=1, pause_status='requested' WHERE id='run_one'")
                event = {**self.event(2, 2), "type": "run.pause_requested", "payload": {"pause_generation": 1, "pause_status": "requested"}}
                tx.append_events({"run_id": "run_one", "expected_run_version": 1,
                                  "transaction_id": tx.transaction_id, "events": [event]})
                tx.commit()
            write_completed.wait(timeout=5)

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(writer)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT version, last_event_seq FROM runs").fetchone()[:], (1, 1))
                read_started.wait(timeout=5)
                write_completed.wait(timeout=5)
                self.assertEqual(connection.execute("SELECT version, last_event_seq FROM runs").fetchone()[:], (1, 1))
                self.assertEqual(connection.execute("SELECT count(*) FROM run_events").fetchone()[0], 1)
            future.result(timeout=5)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT version, last_event_seq FROM runs").fetchone()[:], (2, 2))

    def test_bounded_busy_fails_without_partial_write(self):
        competing = SqliteDatabase(self.path, busy_timeout_ms=20)
        with self.db.transaction() as tx:
            self.insert_run(tx)
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(lambda: self._competing_insert(competing))
                with self.assertRaises(sqlite3.OperationalError):
                    future.result(timeout=5)
            tx.commit()
        self.assertEqual(self.count("runs"), 1)

    def _competing_insert(self, database):
        with database.transaction() as tx:
            self.insert_run(tx, "run_two", "session_two", "workspace_two")
            tx.commit()

    def test_migration_interruption_rolls_back_ddl_and_version(self):
        migration_dir = Path(self.directory.name) / "migrations"
        shutil.copytree(MIGRATIONS, migration_dir)
        (migration_dir / f"{self.version + 1:04d}_fail.sql").write_text("CREATE TABLE must_rollback (id INTEGER);\nINVALID SQL;\n", encoding="utf-8")
        database = SqliteDatabase(self.path, migrations_dir=migration_dir)
        with self.assertRaises(sqlite3.OperationalError):
            database.initialize()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], self.version)
            self.assertIsNone(connection.execute("SELECT name FROM sqlite_master WHERE name='must_rollback'").fetchone())
            self.assertEqual(connection.execute("SELECT count(*) FROM schema_migrations").fetchone()[0], self.version)
        self.assertEqual(self.db.initialize(), self.version)

    def test_upgrade_from_a0_preserves_existing_facts_and_receipts(self):
        old_migrations = Path(self.directory.name) / "a0_migrations"
        old_migrations.mkdir()
        shutil.copy2(MIGRATIONS / "0001_a0_business.sql", old_migrations)
        path = Path(self.directory.name) / "a0.sqlite3"
        old = SqliteDatabase(path, migrations_dir=old_migrations)
        self.assertEqual(old.initialize(), 1)
        with old.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace_one', 'one', 'C:/one', 'volume:one', ?)", (NOW,))
            tx.execute("INSERT INTO sessions VALUES ('session_one', 'workspace_one', 'one', NULL, ?)", (NOW,))
            self.insert_run(tx)
            self.append(tx, 1)
            tx.store_receipt("create", "key", {}, 201, {"run_id": "run_one"}, NOW)
            tx.commit()
        upgraded = SqliteDatabase(path)
        self.assertEqual(upgraded.initialize(), self.version)
        with upgraded.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("SELECT status, last_event_seq FROM runs").fetchone()[:], ("queued", 1))
            self.assertEqual(connection.execute("SELECT root_identity FROM workspaces").fetchone()[0], "volume:one")
            self.assertEqual(connection.execute("SELECT seq FROM run_events").fetchone()[0], 1)
        with upgraded.transaction() as tx:
            self.assertEqual(tx.find_receipt("create", "key", {}).response_body, {"run_id": "run_one"})

    def test_compatible_delete_mode_database_can_migrate(self):
        migration_dir = Path(self.directory.name) / "migrations"
        shutil.copytree(MIGRATIONS, migration_dir)
        (migration_dir / f"{self.version + 1:04d}_upgrade.sql").write_text(
            "CREATE TABLE upgraded (id INTEGER); INSERT INTO upgraded VALUES (42);", encoding="utf-8"
        )
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
        database = SqliteDatabase(self.path, migrations_dir=migration_dir)
        self.assertEqual(database.initialize(), self.version + 1)
        self.assertEqual(database.initialize(), self.version + 1)
        with database.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], self.version + 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM schema_migrations").fetchone()[0], self.version + 1)
            self.assertEqual(connection.execute("SELECT id FROM upgraded").fetchone()[0], 42)

    def test_migration_rechecks_history_after_acquiring_write_transaction(self):
        migration_dir = Path(self.directory.name) / "migrations"
        shutil.copytree(MIGRATIONS, migration_dir)
        (migration_dir / f"{self.version + 1:04d}_upgrade.sql").write_text(
            "CREATE TABLE must_not_run (id INTEGER);", encoding="utf-8"
        )
        database = SqliteDatabase(self.path, migrations_dir=migration_dir)

        class ConcurrentChangeConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if sql == "BEGIN IMMEDIATE":
                    with closing(sqlite3.connect(database.path, isolation_level=None)) as other:
                        other.execute("UPDATE schema_migrations SET checksum='changed'")
                return super().execute(sql, parameters)

        with closing(sqlite3.connect(self.path, isolation_level=None, factory=ConcurrentChangeConnection)) as connection:
            with patch.object(database, "_connect", return_value=connection):
                with self.assertRaisesRegex(MigrationError, "checksum"):
                    database.initialize()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], self.version)
            self.assertEqual(connection.execute("SELECT checksum FROM schema_migrations").fetchone()[0], "changed")
            self.assertIsNone(connection.execute("SELECT name FROM sqlite_master WHERE name='must_not_run'").fetchone())

    def test_rejects_checksum_changes_future_schema_and_foreign_database(self):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0], "delete")
        migration_dir = Path(self.directory.name) / "migrations"
        shutil.copytree(MIGRATIONS, migration_dir)
        migration = migration_dir / "0001_a0_business.sql"
        migration.write_bytes(migration.read_bytes() + b"\n-- modified\n")
        self.assert_initialization_rejected_without_changes(
            SqliteDatabase(self.path, migrations_dir=migration_dir)
        )
        with closing(sqlite3.connect(self.path, isolation_level=None)) as connection:
            connection.execute(f"PRAGMA user_version={self.version + 1}")
        self.assert_initialization_rejected_without_changes(self.db)
        foreign = Path(self.directory.name) / "foreign.sqlite3"
        with closing(sqlite3.connect(foreign, isolation_level=None)) as connection:
            connection.execute("CREATE TABLE other (id INTEGER)")
            connection.execute("INSERT INTO other VALUES (42)")
        self.assert_initialization_rejected_without_changes(SqliteDatabase(foreign))

    def assert_initialization_rejected_without_changes(self, database):
        before = database.path.read_bytes()
        with self.assertRaises(MigrationError):
            database.initialize()
        self.assertEqual(database.path.read_bytes(), before)
        with closing(sqlite3.connect(database.path)) as connection:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        for suffix in ("-wal", "-shm", "-journal"):
            self.assertFalse(Path(str(database.path) + suffix).exists())

    def test_request_digest_uses_canonical_json_and_rejects_nonfinite(self):
        self.assertEqual(request_digest({"a": 1, "b": [2, 3]}), request_digest({"b": [2, 3], "a": 1}))
        self.assertNotEqual(request_digest({"a": 1}), request_digest({"a": "1"}))
        with self.assertRaises(ValueError):
            request_digest({"x": float("nan")})
        with self.assertRaises(ValueError):
            request_digest({1: "not a JSON key"})
        with self.assertRaises(ValueError):
            request_digest({"tuple": (1, 2)})

    def test_migration_cannot_commit_outside_atomic_upgrade(self):
        migration_dir = Path(self.directory.name) / "migrations"
        shutil.copytree(MIGRATIONS, migration_dir)
        (migration_dir / f"{self.version + 1:04d}_unsafe.sql").write_text("CREATE TABLE must_rollback (id INTEGER); COMMIT;", encoding="utf-8")
        with self.assertRaises(sqlite3.DatabaseError):
            SqliteDatabase(self.path, migrations_dir=migration_dir).initialize()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], self.version)
            self.assertIsNone(connection.execute("SELECT name FROM sqlite_master WHERE name='must_rollback'").fetchone())

    def test_alter_migration_supports_internal_check_but_rejects_mutating_pragmas(self):
        migration_dir = Path(self.directory.name) / "migrations"
        shutil.copytree(MIGRATIONS, migration_dir)
        migration = migration_dir / f"{self.version + 1:04d}_alter.sql"
        for pragma in ("journal_mode=DELETE", "user_version=999", "writable_schema=ON", "main.data_version=1"):
            with self.subTest(pragma=pragma):
                migration.write_text(
                    "ALTER TABLE runs ADD COLUMN migration_probe TEXT; PRAGMA " + pragma + ";",
                    encoding="utf-8",
                )
                with self.assertRaises(sqlite3.DatabaseError):
                    SqliteDatabase(self.path, migrations_dir=migration_dir).initialize()
                with self.db.snapshot() as connection:
                    self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], self.version)
                    self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                    self.assertNotIn("migration_probe", [row[1] for row in connection.execute("PRAGMA table_info(runs)")])
        migration.write_text(
            "ALTER TABLE runs ADD COLUMN migration_probe TEXT; PRAGMA main.data_version;", encoding="utf-8"
        )
        upgraded = SqliteDatabase(self.path, migrations_dir=migration_dir)
        self.assertEqual(upgraded.initialize(), self.version + 1)
        with upgraded.snapshot() as connection:
            self.assertIn("migration_probe", [row[1] for row in connection.execute("PRAGMA table_info(runs)")])

    def test_event_validation_failure_prevents_committing_other_facts(self):
        with self.db.transaction() as tx:
            self.insert_run(tx)
            with self.assertRaises(StorageError):
                self.append(tx, 2)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.count("runs"), 0)

    def test_invalid_receipt_prevents_committing_other_facts(self):
        with self.db.transaction() as tx:
            self.insert_run(tx)
            self.append(tx, 1)
            with self.assertRaises(ValueError):
                tx.store_receipt("create", "key", {}, 201, {"invalid": float("nan")}, NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.count("runs"), 0)
        self.assertEqual(self.count("run_events"), 0)
        self.assertEqual(self.count("command_receipts"), 0)


if __name__ == "__main__":
    unittest.main()
