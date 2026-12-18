"""Original event migration and new append are atomic within the real UoW."""

import sqlite3
import unittest
from unittest.mock import patch

from contracts.accounting_events_v1 import decode_accounting_event, encode_accounting_event
from contracts.validation import ContractError, loads
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.accounting import read_loop_accounting
from devflow.infrastructure.sqlite.repositories.events import append_accounting_update
from devflow.application.common.errors import StorageError
from tests.runtime.loop_limits_support import insert_loop_run
from tests.runtime.support import RuntimeFixture


NOW = "2026-12-08T00:00:00Z"


class AccountingEventStorageTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.original = self.new_run()
        self.run_id = insert_loop_run(self.db, self.original["id"])

    def batch(self, tx, *, run_id=None):
        identifier = self.run_id if run_id is None else run_id
        run = tx.execute("SELECT version,last_event_seq FROM runs WHERE id=?", (identifier,)).fetchone()
        return {"transaction_id": tx.transaction_id, "run_id": identifier,
                "expected_run_version": run["version"], "events": [{"schema_version": 3,
                "type": "accounting.updated", "run_id": identifier, "seq": run["last_event_seq"] + 1,
                "run_version": run["version"], "occurred_at": NOW,
                "payload": read_loop_accounting(tx, self.run_id)}]}

    def facts(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def test_staged_event_and_business_change_share_commit_rollback_and_original_cursor(self):
        before = self.facts()
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (self.run_id,))
            request = self.batch(tx)
            receipt = tx.append_accounting_events(request)
            self.assertEqual(receipt, {"status": "staged", "transaction_id": tx.transaction_id,
                "run_id": self.run_id, "first_seq": 1, "last_seq": 1, "run_version": 2})
        self.assertEqual(self.facts(), before)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (self.run_id,))
            request = self.batch(tx)
            request["expected_run_version"] = 1
            tx.append_accounting_events(request)
            tx.commit()
        with self.db.snapshot() as reader:
            row = dict(reader.execute("SELECT * FROM run_events WHERE run_id=?", (self.run_id,)).fetchone())
            row["payload"] = loads(row["payload"])
            self.assertEqual(decode_accounting_event(encode_accounting_event(row)), request["events"][0])
            self.assertEqual(tuple(reader.execute("SELECT version,last_event_seq FROM runs WHERE id=?",
                                                (self.run_id,)).fetchone()), (2, 1))
        with self.db.transaction() as tx:
            append_accounting_update(tx, self.run_id, NOW)
            tx.commit()
        with self.db.snapshot() as reader:
            self.assertEqual([row[0] for row in reader.execute("SELECT seq FROM run_events WHERE run_id=? ORDER BY seq",
                                                             (self.run_id,))], [1, 2])

    def test_bad_batch_or_sql_failure_poison_uow_even_when_caller_catches_error(self):
        for mutation in ("foreign_transaction", "stale", "gap", "bad_payload", "sql_failure", "second_binding"):
            before = self.facts()
            with self.subTest(mutation=mutation), self.db.transaction() as tx:
                tx.execute("UPDATE sessions SET title='must-roll-back' WHERE id='third'")
                request = self.batch(tx)
                if mutation == "foreign_transaction":
                    request["transaction_id"] = "another"
                elif mutation == "stale":
                    request["expected_run_version"] = 3
                    request["events"][0]["run_version"] = 3
                elif mutation == "gap":
                    request["events"][0]["seq"] += 1
                elif mutation == "bad_payload":
                    request["events"][0]["payload"]["consumed"]["tokens"] = True
                elif mutation == "sql_failure":
                    tx.execute("CREATE TRIGGER fail_accounting BEFORE INSERT ON run_events "
                               "WHEN NEW.schema_version=3 BEGIN SELECT RAISE(ABORT,'injected'); END")
                else:
                    first = request["events"][0]
                    request["events"].append(first | {"seq": first["seq"] + 1,
                        "payload": first["payload"] | {"limits_ref": "0" * 64}})
                with self.assertRaises((StorageError, ContractError, sqlite3.DatabaseError)):
                    tx.append_accounting_events(request)
                with self.assertRaises(StorageError):
                    tx.commit()
            self.assertEqual(self.facts(), before)

    def test_limits_binding_and_mode_are_enforced_by_sql_without_disabling_old_path(self):
        for kind in ("hash", "maximum", "old_run"):
            before = self.facts()
            with self.subTest(kind=kind), self.db.transaction() as tx:
                request = self.batch(tx)
                if kind == "hash":
                    request["events"][0]["payload"]["limits_ref"] = "0" * 64
                elif kind == "maximum":
                    request["events"][0]["payload"]["limits"]["max_loops"] += 1
                else:
                    request = self.batch(tx, run_id=self.original["id"])
                    request["events"][0]["payload"]["run_id"] = self.original["id"]
                with self.assertRaises(sqlite3.IntegrityError):
                    tx.append_accounting_events(request)
                with self.assertRaises(StorageError):
                    tx.commit()
            self.assertEqual(self.facts(), before)
        with self.db.transaction() as tx:
            append_accounting_update(tx, self.original["id"], NOW)
            tx.commit()
        with self.db.snapshot() as reader:
            latest = reader.execute("SELECT schema_version,type,payload FROM run_events WHERE run_id=? ORDER BY seq DESC",
                                    (self.original["id"],)).fetchone()
            self.assertEqual(tuple(latest)[:2], (2, "budget.updated"))
            self.assertIn("deadline_at", loads(latest["payload"]))

    def test_frozen_append_rejects_new_events_without_committing_prior_write(self):
        before = self.facts()
        with self.db.transaction() as tx:
            tx.execute("UPDATE sessions SET title='must-roll-back' WHERE id='third'")
            with self.assertRaises(ContractError):
                tx.append_events(self.batch(tx))
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.facts(), before)


class AccountingEventMigrationTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        def version_37(path):
            database = SqliteDatabase(path)
            migrations = database._migrations()
            with patch.object(database, "_migrations", return_value=migrations[:37]):
                self.assertEqual(database.initialize(), 37)
            return database

        # Historical upgrades must neither consume nor populate the latest schema cache.
        with patch("tests.runtime.support.fresh_database", version_37):
            self.setup_runtime()
        self.enterContext(patch.object(self.db, "_migrations", return_value=self.db._migrations()[:38]))
        self.run = self.new_run()
        with self.db.transaction() as tx:
            append_accounting_update(tx, self.run["id"], NOW)
            tx.commit()

    def facts(self):
        with self.db.snapshot() as reader:
            objects = [tuple(row) for row in reader.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name")]
            rows = {name: [tuple(row) for row in reader.execute('SELECT rowid,* FROM "' + name + '" ORDER BY rowid')]
                    for kind, name, _, _ in objects if kind == "table"}
            return objects, rows

    def test_upgrade_preserves_all_rows_rowids_and_old_event_bytes(self):
        before = self.facts()
        self.assertEqual(self.db.initialize(), 38)
        after = self.facts()
        for table, rows in before[1].items():
            self.assertEqual(after[1][table][:37] if table == "schema_migrations" else after[1][table], rows, table)
        self.assertEqual([row for row in after[0] if row[1] not in {"run_events", "accounting_event_original_limits"}],
                         [row for row in before[0] if row[1] != "run_events"])
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(reader.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(reader.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(len(self.db.inspect_migration_history(reader)), 38)
        self.assertEqual(self.db.initialize(), 38)
        self.assertEqual(self.facts(), after)

    def test_mid_rebuild_and_final_failure_roll_back_schema_data_and_version(self):
        before = self.facts()
        migrations = self.db._migrations()[:38]
        number, name, checksum, script = migrations[-1]
        for failed in (script.replace("DROP TABLE run_events;", "DROP TABLE run_events;\nSELECT * FROM missing_event_migration;", 1),
                       script + "\nSELECT * FROM missing_event_migration;"):
            with self.subTest(stage=len(failed)), patch.object(self.db, "_migrations",
                    return_value=[*migrations[:-1], (number, name, checksum, failed)]):
                with self.assertRaises(sqlite3.OperationalError):
                    self.db.initialize()
            self.assertEqual(self.facts(), before)
            with self.db.snapshot() as reader:
                self.assertEqual(reader.execute("PRAGMA user_version").fetchone()[0], 37)
