"""Desktop profiles add immutable history without adopting prior provider data."""

from dataclasses import replace
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from devflow.infrastructure.credentials import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.credentials import ProviderBinding


class DesktopProfileMigrationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.binding = ProviderBinding(config_id="legacy", config_version=1, provider_id="openai",
            api_profile="openai.responses.v1", endpoint="https://api.openai.com/v1", credential_ref="vault:legacy")

    def test_upgrade_preserves_every_existing_table_without_backfilling_profiles(self):
        migrations = self.root / "old-migrations"
        migrations.mkdir()
        for source in Path("backend/migrations").glob("*.sql"):
            if int(source.name[:4]) <= 33:
                shutil.copyfile(source, migrations / source.name)
        old = SqliteDatabase(self.root / "business.sqlite3", migrations_dir=migrations)
        self.assertEqual(old.initialize(), 33)
        configurations = SqliteProviderConfigurations(old)
        configurations.register(self.binding, expected_version=None)
        configurations.register(replace(self.binding, config_version=2), expected_version=1)
        configurations.revoke(self.binding.config_id, expected_version=2)
        with old.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace','Original','C:/original','1:2','2026-12-07T00:00:00Z')")
            tx.execute("INSERT INTO sessions VALUES ('session','workspace','Original session',NULL,'2026-12-07T00:00:00Z')")
            tx.commit()

        def rows(database, tables):
            with database.snapshot() as connection:
                return {table: [tuple(row) for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
                    for table in tables}

        with old.snapshot() as connection:
            tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' "
                "AND name<>'schema_migrations' ORDER BY name")]
            original_history = [tuple(row) for row in connection.execute("SELECT * FROM schema_migrations ORDER BY version")]
        before = rows(old, tables)
        current = SqliteDatabase(old.path)
        self.assertGreaterEqual(current.initialize(), 34)
        self.assertEqual(rows(current, tables), before)
        with current.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM desktop_profile_versions").fetchone()[0], 0)
            history = [tuple(row) for row in connection.execute("SELECT * FROM schema_migrations WHERE version<=33 ORDER BY version")]
            self.assertEqual(history, original_history)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchall()[0][0], "ok")
        current.initialize()
        self.assertEqual(rows(current, tables), before)

    def test_new_profile_rows_require_binding_objects_hash_and_immutable_history(self):
        database = SqliteDatabase(self.root / "business.sqlite3")
        database.initialize()
        configurations = SqliteProviderConfigurations(database)
        configurations.register(self.binding, expected_version=None)
        original = (self.binding.config_id, 1, '{"model_id":"example"}', '{"profile":"example"}',
            "a" * 64, "2026-12-07T00:00:00Z")
        for index, value in ((0, "foreign"), (1, 2), (2, "[]"), (2, "null"), (2, '{"x":NaN}'),
                (2, '{"x":1,}'), (2, '{"missing":}'), (3, '"text"'), (3, "[]"), (3, "null"),
                (3, '{"x":NaN}'), (4, "A" * 64), (4, "g" * 64), (4, "a" * 63), (4, b"a" * 64)):
            candidate = list(original)
            candidate[index] = value
            with self.subTest(index=index, value=value), self.assertRaises(sqlite3.IntegrityError):
                with database.transaction() as tx:
                    tx.execute("INSERT INTO desktop_profile_versions VALUES (?,?,?,?,?,?)", candidate)
        with database.transaction() as tx:
            tx.execute("INSERT INTO desktop_profile_versions VALUES (?,?,?,?,?,?)", original)
            tx.commit()
        for statement in ("UPDATE desktop_profile_versions SET proposal='{}'",
                "UPDATE desktop_profile_versions SET profile_document='{}'",
                "UPDATE desktop_profile_versions SET profile_hash='" + "b" * 64 + "'",
                "UPDATE desktop_profile_versions SET created_at='later'", "DELETE FROM desktop_profile_versions"):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                with database.transaction() as tx:
                    tx.execute(statement)
        configurations.register(replace(self.binding, config_version=2), expected_version=1)
        configurations.revoke(self.binding.config_id, expected_version=2)
        with database.snapshot() as connection:
            self.assertEqual([tuple(row) for row in connection.execute("SELECT * FROM desktop_profile_versions")], [original])
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
