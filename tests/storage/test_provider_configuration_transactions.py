"""Provider bindings compose with profile and receipt writes in one original UoW."""

from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.credentials import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.credentials import CredentialBindingRejected, ProviderBinding
from devflow.application.common.errors import StorageError


class ProviderConfigurationTransactionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = SqliteDatabase(Path(self.directory.name) / "business.sqlite3")
        self.database.initialize()
        self.configurations = SqliteProviderConfigurations(self.database)
        self.binding = ProviderBinding(config_id="transaction_config", config_version=1,
            provider_id="openai", api_profile="openai.responses.v1",
            endpoint="https://api.openai.com/v1", credential_ref="vault:transaction_config")

    def rows(self):
        with self.database.snapshot() as connection:
            return {table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                for table in ("provider_configurations", "provider_configuration_heads",
                    "provider_configuration_audit", "desktop_profile_versions", "command_receipts")}

    def add_profile_and_receipt(self, tx, version):
        tx.execute("INSERT INTO desktop_profile_versions VALUES (?,?,?,?,?,?)",
            (self.binding.config_id, version, '{"model_id":"example"}', '{"profile":"example"}',
             "a" * 64, "2026-12-07T00:00:00Z"))
        tx.store_receipt("desktop_profile_test", "version_" + str(version), {"version": version},
            201, {"config_id": self.binding.config_id, "config_version": version}, "2026-12-07T00:00:00Z")

    def test_register_profile_and_receipt_rollback_together_then_commit_once(self):
        before = self.rows()
        with self.assertRaisesRegex(RuntimeError, "after all staged writes"):
            with self.database.transaction() as tx:
                self.configurations.register_in(tx, self.binding, expected_version=None)
                self.add_profile_and_receipt(tx, 1)
                self.assertEqual(tx.execute("SELECT count(*) FROM provider_configuration_audit").fetchone()[0], 1)
                self.assertEqual(self.rows(), before)
                raise RuntimeError("after all staged writes")
        self.assertEqual(self.rows(), before)
        with self.database.transaction() as tx:
            self.configurations.register_in(tx, self.binding, expected_version=None)
            self.add_profile_and_receipt(tx, 1)
            tx.commit()
        committed = self.rows()
        self.assertTrue(all(len(rows) == 1 for rows in committed.values()))
        self.assertEqual(self.configurations.get(self.binding.config_id), self.binding)
        self.configurations.register(self.binding, expected_version=1)
        self.assertEqual(self.rows(), committed)

    def test_replacement_and_revocation_leave_original_head_on_rollback(self):
        self.configurations.register(self.binding, expected_version=None)
        before = self.rows()
        replacement = replace(self.binding, config_version=2, credential_ref="vault:replacement")
        with self.database.transaction() as tx:
            self.configurations.register_in(tx, replacement, expected_version=1)
            self.add_profile_and_receipt(tx, 2)
        self.assertEqual(self.rows(), before)
        with self.database.transaction() as tx:
            self.configurations.revoke_in(tx, self.binding.config_id, expected_version=1)
            tx.store_receipt("revoke_test", "original", {}, 200, {"revoked": True}, "2026-12-07T00:00:00Z")
            self.assertIsNotNone(tx.execute("SELECT revoked_at FROM provider_configuration_heads").fetchone()[0])
        self.assertEqual(self.rows(), before)
        with self.database.transaction() as tx:
            self.configurations.revoke_in(tx, self.binding.config_id, expected_version=1)
            tx.store_receipt("revoke_test", "original", {}, 200, {"revoked": True}, "2026-12-07T00:00:00Z")
            tx.commit()
        revoked = self.rows()
        self.assertEqual(len(revoked["provider_configuration_audit"]), 2)
        self.assertIsNone(self.configurations.get(self.binding.config_id))
        self.assertEqual(self.configurations.get(self.binding.config_id, version=1), self.binding)
        self.configurations.revoke(self.binding.config_id, expected_version=1)
        self.assertEqual(self.rows(), revoked)

    def test_foreign_uow_is_rejected_even_for_same_file(self):
        self.configurations.register(self.binding, expected_version=None)
        foreign_database = SqliteDatabase(Path(self.directory.name) / "foreign.sqlite3")
        foreign_database.initialize()
        for database in (foreign_database, SqliteDatabase(self.database.path)):
            for operation in ("register", "revoke"):
                with self.subTest(path=database.path, operation=operation):
                    before = self.rows()
                    with database.transaction() as tx:
                        with self.assertRaisesRegex(StorageError, "CREDENTIAL_CONFIGURATION_TRANSACTION_MISMATCH"):
                            if operation == "register":
                                self.configurations.register_in(tx, replace(self.binding, config_version=2), expected_version=1)
                            else:
                                self.configurations.revoke_in(tx, self.binding.config_id, expected_version=1)
                        tx.commit()
                    self.assertEqual(self.rows(), before)
        with foreign_database.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM provider_configurations").fetchone()[0], 0)

    def test_inactive_and_failed_original_transactions_cannot_write(self):
        self.configurations.register(self.binding, expected_version=None)
        before = self.rows()
        for state in ("unentered", "committed", "rolled_back", "failed"):
            for operation in ("register", "revoke"):
                with self.subTest(state=state, operation=operation):
                    tx = self.database.transaction()
                    if state != "unentered":
                        tx.__enter__()
                    try:
                        if state == "committed":
                            tx.commit()
                        elif state == "rolled_back":
                            tx.rollback()
                        elif state == "failed":
                            with self.assertRaises(sqlite3.OperationalError):
                                tx.execute("SELECT * FROM missing_provider_transaction_table")
                        with self.assertRaisesRegex(StorageError, "Unit of work is not writable"):
                            if operation == "register":
                                self.configurations.register_in(tx, replace(self.binding, config_version=2), expected_version=1)
                            else:
                                self.configurations.revoke_in(tx, self.binding.config_id, expected_version=1)
                    finally:
                        if state != "unentered":
                            tx.__exit__(None, None, None)
                    self.assertEqual(self.rows(), before)

    def test_profile_constraint_failure_forbids_partial_provider_commit(self):
        before = self.rows()
        with self.database.transaction() as tx:
            self.configurations.register_in(tx, self.binding, expected_version=None)
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute("INSERT INTO desktop_profile_versions VALUES (?,?,?,?,?,?)",
                    (self.binding.config_id, 1, "[]", "{}", "a" * 64, "2026-12-07T00:00:00Z"))
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.rows(), before)

    def test_stale_cas_never_stages_configuration_or_revocation(self):
        self.configurations.register(self.binding, expected_version=None)
        before = self.rows()
        for operation in ("register", "revoke"):
            with self.subTest(operation=operation), self.database.transaction() as tx:
                with self.assertRaises(CredentialBindingRejected):
                    if operation == "register":
                        self.configurations.register_in(tx, replace(self.binding, config_version=2), expected_version=2)
                    else:
                        self.configurations.revoke_in(tx, self.binding.config_id, expected_version=2)
                tx.commit()
        self.assertEqual(self.rows(), before)

    def test_original_api_rejects_invalid_arguments_before_opening_storage(self):
        with patch.object(self.database, "transaction", side_effect=AssertionError("Invalid arguments cannot open a UoW")):
            for expected in (True, 0, -1, 9007199254740992):
                with self.subTest(expected=expected):
                    with self.assertRaises(CredentialBindingRejected):
                        self.configurations.register(self.binding, expected_version=expected)
                    with self.assertRaises(CredentialBindingRejected):
                        self.configurations.revoke(self.binding.config_id, expected_version=expected)
            with self.assertRaises(CredentialBindingRejected):
                self.configurations.register(None, expected_version=None)


if __name__ == "__main__":
    unittest.main()
