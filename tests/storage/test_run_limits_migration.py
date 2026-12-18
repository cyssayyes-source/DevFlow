"""Original ledgers survive nullable limits; absence alone never disables a cap."""

from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.active_time import RunActiveTime
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from tests.runtime.support import RuntimeFixture


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class RunLimitsMigrationTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        original = SqliteDatabase._migrations
        with patch.object(SqliteDatabase, "_migrations", lambda database: original(database)[:35]):
            self.setup_runtime()
        scope = patch.object(self.db, "_migrations", return_value=original(self.db)[:36])
        scope.start()
        self.addCleanup(scope.stop)
        self.run = self.new_run()
        self.identity = self.scheduler.schedule(self.run["id"])
        self.now = 1000000000
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.now)
        self.timer.configure(self.identity)
        with self.db.transaction() as tx:
            self.timer.begin(tx, self.identity)
            tx.commit()
        self.now += 1250000000
        with self.db.transaction() as tx:
            self.timer.checkpoint(tx, self.identity)
            tx.commit()

    def snapshot(self):
        with self.db.snapshot() as reader:
            schema = [tuple(row) for row in reader.execute(
                "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name")]
            tables = [row[1] for row in schema if row[0] == "table"]
            rows = {name: [dict(row) for row in reader.execute(f'SELECT rowid AS original_rowid,* FROM "{name}" ORDER BY rowid')]
                    for name in tables}
            return schema, rows

    def test_upgrade_preserves_every_original_row_and_live_interval_then_continues_original_clock(self):
        before = self.snapshot()
        self.assertEqual(self.db.initialize(), 36)
        after = self.snapshot()
        for table, rows in before[1].items():
            if table != "schema_migrations":
                self.assertEqual(after[1][table], rows, table)
        self.assertEqual(after[1]["schema_migrations"][:35], before[1]["schema_migrations"])
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(reader.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(len(self.db.inspect_migration_history(reader)), 36)
            self.assertEqual(read_run_limits(reader, self.run["id"]).budget.max_active_seconds, 60)
        self.assertEqual(self.db.initialize(), 36)
        self.assertEqual(self.snapshot(), after)
        self.now += 2750000000
        with self.db.transaction() as tx:
            closed = self.timer.close(tx, self.identity, reason="pause", evidence={"identity": asdict(self.identity)})
            tx.commit()
        self.assertEqual(closed["total_ns"], 4000000000)
        self.assertEqual(closed["limit_ns"], 60000000000)
        with self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
            tx.execute("UPDATE run_configurations SET deadline_at=NULL WHERE run_id=?", (self.run["id"],))
        with self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
            tx.execute("UPDATE active_time_runs SET limit_ns=NULL WHERE run_id=?", (self.run["id"],))

    def test_fault_after_column_reconstruction_rolls_back_schema_rows_and_history(self):
        original = self.snapshot()
        migrations = self.db._migrations()
        number, name, checksum, script = migrations[-1]
        injected = script.replace("CREATE TRIGGER immutable_run_configuration", "SELECT * FROM missing_limits_migration;\nCREATE TRIGGER immutable_run_configuration", 1)
        failed = [*migrations[:-1], (number, name, checksum, injected)]
        with patch.object(self.db, "_migrations", return_value=failed), self.assertRaises(sqlite3.OperationalError):
            self.db.initialize()
        self.assertEqual(self.snapshot(), original)
        self.now += 1000000000
        with self.db.transaction() as tx:
            self.assertEqual(self.timer.checkpoint(tx, self.identity)["total_ns"], 2250000000)
            tx.commit()
        self.assertEqual(self.db.initialize(), 36)

    def insert_candidate(self, tx, *, config=None, budget=None, deadline=None):
        template = dict(tx.execute("SELECT * FROM run_configurations WHERE run_id=?", (self.run["id"],)).fetchone())
        value = json.loads(template["config_snapshot"])
        value.pop("budget")
        value.update(schema_version=2, run_id="loop", deadline_at=None,
                     execution_limits={"mode": "loop_only.v1", "max_loops": 3})
        value["execution_policy"].pop("budget")
        value["execution_policy"]["execution_limits"] = value["execution_limits"]
        policy_hash = sha256(encoded(value["execution_policy"]).encode()).hexdigest()
        value["execution_policy_digest"] = policy_hash
        if config is not None:
            value = config(value)
        content = encoded(value)
        template.update(run_id="loop", config_snapshot=content, config_hash=sha256(content.encode()).hexdigest(),
                        execution_policy_digest=policy_hash, budget_limits=budget, deadline_at=deadline)
        tx.execute("INSERT INTO runs(id,session_id,workspace_id,status,graph_thread_id,created_at) "
                   "VALUES('loop','third','two','queued','devflow:run:loop','2026-12-07T00:00:00Z')")
        columns = ",".join(template)
        tx.execute("INSERT INTO run_configurations(" + columns + ") VALUES(" + ",".join("?" for _ in template) + ")", tuple(template.values()))

    def test_only_explicit_loop_mode_can_have_null_limits_and_unbounded_accounting(self):
        self.db.initialize()
        invalid = [
            {"budget": "null"}, {"deadline": "9999-01-01T00:00:00Z"},
            {"config": lambda value: value | {"schema_version": 1}},
            {"config": lambda value: value | {"schema_version": 2.0}},
            {"config": lambda value: value | {"budget": None}},
            {"config": lambda value: {key: item for key, item in value.items() if key != "deadline_at"}},
            {"config": lambda value: value | {"execution_limits": {"mode": "future", "max_loops": 3}}},
            {"config": lambda value: value | {"execution_limits": {"mode": "loop_only.v1", "max_loops": True}}},
            {"config": lambda value: value | {"execution_limits": {"mode": "loop_only.v1", "max_loops": 0}}},
            {"config": lambda value: value | {"execution_limits": {"mode": "loop_only.v1", "max_loops": 3, "retry": 100}}},
        ]
        for fields in invalid:
            with self.subTest(fields=fields), self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                self.insert_candidate(tx, **fields)
        with self.db.transaction() as tx:
            self.insert_candidate(tx)
            tx.commit()
        self.scheduler.clock = lambda: datetime(2040, 1, 1, tzinfo=timezone.utc)
        identity = self.scheduler.schedule("loop")
        with self.db.transaction() as tx:
            self.scheduler.admit(tx, identity)
            limits = read_run_limits(tx, "loop")
            self.assertEqual((limits.budget, limits.deadline, limits.max_loops), (None, None, 3))
            tx.execute("INSERT INTO budget_accounts(run_id) VALUES('loop')")
            tx.execute("INSERT INTO active_time_runs(run_id,mode,limit_ns) VALUES('loop','monotonic.v1',NULL)")
            tx.commit()
        with self.db.snapshot() as reader:
            self.assertIsNone(reader.execute("SELECT limit_ns FROM active_time_runs WHERE run_id='loop'").fetchone()[0])
            self.assertEqual(reader.execute("PRAGMA foreign_key_check").fetchall(), [])
        with self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
            tx.execute("UPDATE active_time_runs SET limit_ns=1 WHERE run_id='loop'")


if __name__ == "__main__":
    unittest.main()
