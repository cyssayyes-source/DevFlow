"""Durable provider binding, CAS and revocation checks with fake secrets only."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier, Event
import unittest

from devflow.infrastructure.credentials import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.credentials import CredentialBindingRejected, CredentialUnavailable, ProviderBinding


class ProviderConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "business.sqlite3"
        self.database = SqliteDatabase(self.path)
        self.database.initialize()
        self.store = SqliteProviderConfigurations(self.database)
        self.binding = ProviderBinding(
            config_id="config_one", config_version=1, provider_id="openai",
            api_profile="openai.responses.v1", endpoint="HTTPS://API.OPENAI.COM:443/v1/",
            credential_ref="vault:openai_one",
        )

    def test_registered_history_and_revocation_survive_reconstruction(self):
        self.store.register(self.binding, expected_version=None)
        restored = SqliteProviderConfigurations(SqliteDatabase(self.path))
        self.assertEqual(self.binding, restored.get("config_one"))
        restored.revoke("config_one", expected_version=1)
        restored.revoke("config_one", expected_version=1)
        restored = SqliteProviderConfigurations(SqliteDatabase(self.path))
        self.assertIsNone(restored.get("config_one"))
        self.assertEqual(self.binding, restored.get("config_one", version=1))
        with self.assertRaises(CredentialBindingRejected):
            restored.require_current(self.binding)
        with self.assertRaises(CredentialBindingRejected):
            restored.register(self.binding, expected_version=1)
        newer = replace(self.binding, config_version=2, endpoint="https://new.example/v1")
        restored.register(newer, expected_version=1)
        self.assertEqual(newer, restored.get("config_one"))
        self.assertEqual(self.binding, restored.get("config_one", version=1))
        with self.database.snapshot() as connection:
            actions = [tuple(row) for row in connection.execute(
                "SELECT config_version, action FROM provider_configuration_audit ORDER BY id"
            )]
        self.assertEqual([(1, "registered"), (1, "revoked"), (2, "registered")], actions)

    def test_cas_stale_versions_and_substitutions_fail(self):
        self.store.register(self.binding, expected_version=None)
        self.store.register(self.binding, expected_version=1)
        for candidate, expected in (
            (self.binding, None), (self.binding, True), (self.binding, 2),
            (replace(self.binding, endpoint="https://other.example"), 1),
            (replace(self.binding, config_version=2), 0),
        ):
            with self.subTest(candidate=candidate, expected=expected):
                with self.assertRaises(CredentialBindingRejected):
                    self.store.register(candidate, expected_version=expected)
        for expected in (None, True, 0, 2):
            with self.subTest(expected=expected), self.assertRaises(CredentialBindingRejected):
                self.store.revoke("config_one", expected_version=expected)
        with self.database.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM provider_configurations").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM provider_configuration_audit").fetchone()[0], 1)

    def test_concurrent_replacement_has_one_cas_winner(self):
        self.store.register(self.binding, expected_version=None)
        barrier = Barrier(2)

        def replace_configuration(index):
            candidate = replace(self.binding, config_version=2, credential_ref=f"vault:replacement_{index}")
            store = SqliteProviderConfigurations(SqliteDatabase(self.path))
            barrier.wait(timeout=5)
            try:
                store.register(candidate, expected_version=1)
                return "updated"
            except CredentialBindingRejected:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(replace_configuration, range(2))), ["updated", "conflict"])
        with self.database.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM provider_configurations").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT count(*) FROM provider_configuration_audit").fetchone()[0], 2)

    def test_resolver_rejects_every_changed_binding_before_secret_read(self):
        self.store.register(self.binding, expected_version=None)
        reads = []
        resolver = PersistentCredentialResolver(self.store, secret_reader=lambda ref: reads.append(ref) or "fake-secret")
        for changes in (
            {"config_id": "other"}, {"config_version": 2}, {"endpoint": "https://other.example"},
            {"credential_ref": "vault:other"}, {"trusted_local_development": True},
            {"provider_id": "deepseek", "api_profile": "deepseek.chat-completions.v1"},
        ):
            with self.subTest(changes=changes), self.assertRaises(CredentialBindingRejected):
                resolver.resolve(replace(self.binding, **changes))
        self.assertEqual([], reads)
        self.assertEqual("fake-secret", resolver.resolve(self.binding).reveal())
        self.assertEqual(["vault:openai_one"], reads)
        self.store.revoke("config_one", expected_version=1)
        with self.assertRaises(CredentialBindingRejected):
            resolver.resolve(self.binding)
        self.assertEqual(["vault:openai_one"], reads)

    def test_revocation_during_secret_read_prevents_return_without_holding_db_transaction(self):
        self.store.register(self.binding, expected_version=None)
        entered, release = Event(), Event()

        def read(reference):
            entered.set()
            if not release.wait(timeout=5):
                raise RuntimeError("Test barrier timed out")
            return "fake-secret"

        resolver = PersistentCredentialResolver(self.store, secret_reader=read)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(resolver.resolve, self.binding)
            try:
                self.assertTrue(entered.wait(timeout=5))
                other = SqliteProviderConfigurations(SqliteDatabase(self.path, busy_timeout_ms=20))
                other.revoke("config_one", expected_version=1)
            finally:
                release.set()
            with self.assertRaises(CredentialBindingRejected):
                future.result(timeout=5)

    def test_secrets_are_never_persisted_and_reader_errors_are_redacted(self):
        self.store.register(self.binding, expected_version=None)
        secret = "fake-private-value-for-test"
        resolver = PersistentCredentialResolver(self.store, secret_reader=lambda ref: secret)
        self.assertEqual(secret, resolver.resolve(self.binding).reveal())

        def broken(reference):
            raise RuntimeError(secret)

        with self.assertRaises(CredentialUnavailable) as caught:
            PersistentCredentialResolver(self.store, secret_reader=broken).resolve(self.binding)
        self.assertNotIn(secret, str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)
        for path in Path(self.directory.name).iterdir():
            self.assertNotIn(secret.encode(), path.read_bytes())

    def test_sql_constraints_preserve_history_and_cannot_revive_revoked_version(self):
        self.store.register(self.binding, expected_version=None)
        self.store.revoke("config_one", expected_version=1)
        for statement in (
            "UPDATE provider_configurations SET credential_ref='vault:other'",
            "DELETE FROM provider_configurations",
            "UPDATE provider_configuration_heads SET revoked_at=NULL",
            "DELETE FROM provider_configuration_heads",
            "UPDATE provider_configuration_audit SET action='registered'",
            "DELETE FROM provider_configuration_audit",
        ):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                with self.database.transaction() as tx:
                    tx.execute(statement)


if __name__ == "__main__":
    unittest.main()
