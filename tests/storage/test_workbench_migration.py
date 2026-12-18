from pathlib import Path
import shutil
import tempfile
import unittest

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.workbench import SESSION_QUERY as _SESSION_QUERY
from tests.support.workbench_queries import workbench_queries


class WorkbenchMigrationTests(unittest.TestCase):
    def test_version_30_upgrade_preserves_entities_and_uses_session_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            migrations = root / "previous-migrations"
            migrations.mkdir()
            for source in Path("backend/migrations").glob("*.sql"):
                if int(source.name[:4]) <= 30:
                    shutil.copyfile(source, migrations / source.name)
            path = root / "business.sqlite3"
            old = SqliteDatabase(path, migrations_dir=migrations)
            old.initialize()
            with old.transaction() as tx:
                tx.execute("INSERT INTO workspaces VALUES ('workspace','Project','C:/project','1:2','2026-12-07T00:00:00Z')")
                tx.execute("INSERT INTO sessions VALUES ('session','workspace','Repair',NULL,'2026-12-07T00:00:00Z')")
                tx.commit()
            before = workbench_queries(old).sessions()
            current = SqliteDatabase(path)
            current.initialize()
            self.assertEqual(workbench_queries(current).sessions(), before)
            with current.snapshot() as connection:
                self.assertGreaterEqual(connection.execute("PRAGMA user_version").fetchone()[0], 31)
                plan = connection.execute("EXPLAIN QUERY PLAN " + _SESSION_QUERY, (0, 100, 2)).fetchall()
                self.assertTrue(any("SEARCH previous USING COVERING INDEX runs_by_session" in row[3] for row in plan), plan)
                self.assertEqual(connection.execute("SELECT count(*) FROM runs").fetchone()[0], 0)
            current.initialize()
            self.assertEqual(workbench_queries(current).sessions(), before)


if __name__ == "__main__":
    unittest.main()
