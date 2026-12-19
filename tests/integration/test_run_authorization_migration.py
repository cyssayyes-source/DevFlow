"""Version 33 preserves native confirmation history and constrains revocations."""

from hashlib import sha256
import os
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.runs import _encode, _hash
from tests.runtime import support, test_run_authorization, test_runs
from tests.support.sqlite import historical_runtime


@unittest.skipUnless(os.name == "nt", "Uses the original registered Windows backend")
class RunAuthorizationMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = test_run_authorization.RunAuthorizationTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        # RunCreationTests imports the database factory directly. Use the historical
        # factory here too, leaving the current schema image untouched.
        with historical_runtime(32), patch.object(test_runs, "fresh_database", support.fresh_database):
            await self.f.asyncSetUp()
        self.db = self.f.db
        self.upgraded = SqliteDatabase(self.db.path)
        self.enterContext(patch.object(self.upgraded, "_migrations", return_value=self.upgraded._migrations()[:33]))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 32)
            self.assertEqual(connection.execute("SELECT status,run_id FROM run_creation_intents WHERE id=?",
                (self.f.intent.id,)).fetchone()[:], ("consumed", self.f.run["id"]))
            self.assertIsNone(connection.execute("SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='run_authorization_revocations'").fetchone())

    def facts(self):
        with self.db.snapshot() as connection:
            tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' AND name<>'schema_migrations' ORDER BY name")]
            return {table: tuple(tuple(row) for row in connection.execute(
                'SELECT * FROM "' + table.replace('"', '""') + '" ORDER BY rowid')) for table in tables}

    def insert(self, tx, changes=None):
        response = _encode({"intent_id": self.f.intent.id, "run_id": self.f.run["id"],
            "authorization": "revoked", "status": "cancelling"})
        values = {"intent_id": self.f.intent.id, "run_id": self.f.run["id"],
            "idempotency_key": "migration-revoke", "request_hash": "a" * 64,
            "response": response, "response_hash": _hash(response),
            "cancellation_key": None, "revoked_at": self.f.f.now.isoformat()}
        values.update(changes or {})
        tx.execute("INSERT INTO run_authorization_revocations VALUES(?,?,?,?,?,?,?,?)", tuple(values.values()))

    async def test_upgrade_preserves_all_business_rows_and_original_consumed_receipt(self):
        original = self.facts()
        with self.db.snapshot() as connection:
            migrations = tuple(tuple(row) for row in connection.execute(
                "SELECT * FROM schema_migrations ORDER BY version"))
        self.assertEqual(self.upgraded.initialize(), 33)
        current = self.facts()
        self.assertEqual(set(current) - set(original), {"run_authorization_revocations"})
        self.assertEqual(current.pop("run_authorization_revocations"), ())
        self.assertEqual(current, original)
        with self.upgraded.snapshot() as connection:
            self.assertEqual(tuple(tuple(row) for row in connection.execute(
                "SELECT * FROM schema_migrations WHERE version<=32 ORDER BY version")), migrations)
            migration = self.upgraded.migrations_dir / "0033_run_authorization_revocations.sql"
            self.assertEqual(connection.execute("SELECT * FROM schema_migrations WHERE version=33").fetchone()[:],
                (33, migration.name, sha256(migration.read_bytes()).hexdigest()))
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
        self.assertEqual(self.f.f.resolve(self.f.intent).run, self.f.run)
        self.assertEqual(self.f.f.confirm(self.f.intent), self.f.run)
        self.assertEqual(self.upgraded.initialize(), 33)
        self.assertEqual(self.facts(), original | {"run_authorization_revocations": ()})

    async def test_revocation_requires_cancel_facts_and_is_immutable_and_retained(self):
        self.assertEqual(self.upgraded.initialize(), 33)
        before = self.facts()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "consumed intent and cancellation facts"):
            with self.db.transaction() as tx:
                self.insert(tx)
                tx.commit()
        self.assertEqual(self.facts(), before)

        with historical_runtime(33):
            identity = self.f.scheduler.schedule(self.f.run["id"])
        accepted = self.f.cancel.request_cancel(identity,
            expected_run_version=self.f.runs.get(identity.run_id)["version"], idempotency_key="original-cancel")
        before = self.facts()
        invalid = (
            {"intent_id": "missing-intent"},
            {"run_id": "foreign-run"},
            {"cancellation_key": "missing-cancel-receipt"},
            {"idempotency_key": ""},
            {"idempotency_key": "x" * 129},
            {"request_hash": "short"},
            {"response": "not-json"},
            {"response_hash": "short"},
        )
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as tx:
                    self.insert(tx, {"cancellation_key": accepted["command_id"], **changes})
                    tx.commit()
            self.assertEqual(self.facts(), before)

        revoked = self.f.revoke(self.f.runs.get(identity.run_id)["version"])
        self.assertEqual(revoked["status"], "cancelling")
        original = self.facts()
        self.assertEqual(len(original["run_authorization_revocations"]), 1)
        for statement, reason in (
            ("UPDATE run_authorization_revocations SET revoked_at='changed' WHERE intent_id=?", "immutable"),
            ("DELETE FROM run_authorization_revocations WHERE intent_id=?", "retained"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(sqlite3.IntegrityError, reason):
                with self.db.transaction() as tx:
                    tx.execute(statement, (self.f.intent.id,))
                    tx.commit()
            self.assertEqual(self.facts(), original)
        self.assertEqual(self.f.f.resolve(self.f.intent).run, self.f.run)
        self.assertEqual(self.facts(), original)


if __name__ == "__main__":
    unittest.main()
