"""Creation authority is never inferred when upgrading existing data."""

from pathlib import Path
import shutil
import tempfile
import unittest

from devflow.infrastructure.sqlite import SqliteDatabase


class CreationIntentMigrationTests(unittest.TestCase):
    def test_version_31_upgrade_retains_existing_rows_without_backfilling_confirmation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            migrations = root / "old-migrations"
            migrations.mkdir()
            for source in Path("backend/migrations").glob("*.sql"):
                if int(source.name[:4]) <= 31:
                    shutil.copyfile(source, migrations / source.name)
            database = SqliteDatabase(root / "business.sqlite3", migrations_dir=migrations)
            database.initialize()
            with database.transaction() as tx:
                tx.execute("INSERT INTO workspaces VALUES ('workspace','Project','C:/project','1:2','2026-12-07T00:00:00Z')")
                tx.execute("INSERT INTO sessions VALUES ('session','workspace','Original',NULL,'2026-12-07T00:00:00Z')")
                tx.execute("INSERT INTO runs(id,session_id,workspace_id,status,graph_thread_id,created_at) "
                           "VALUES('legacy','session','workspace','queued','devflow:run:legacy','2026-12-07T00:00:00Z')")
                tx.commit()
            def rows(database):
                with database.snapshot() as connection:
                    return tuple(tuple(tuple(row) for row in connection.execute(f"SELECT * FROM {table}"))
                        for table in ("workspaces", "sessions", "runs"))
            workspaces, sessions, runs = rows(database)
            # Migration 46 adds the initial validation status to every existing Run.
            expected = workspaces, sessions, tuple((*run, "not_run") for run in runs)
            upgraded = SqliteDatabase(database.path)
            upgraded.initialize()
            self.assertEqual(expected, rows(upgraded))
            with upgraded.snapshot() as connection:
                self.assertGreaterEqual(connection.execute("PRAGMA user_version").fetchone()[0], 32)
                self.assertEqual(connection.execute("SELECT count(*) FROM run_creation_intents").fetchone()[0], 0)
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            upgraded.initialize()
            self.assertEqual(expected, rows(upgraded))
