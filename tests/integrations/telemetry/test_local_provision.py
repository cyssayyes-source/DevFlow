"""Explicit import and Windows current-user credential binding, without network."""

from dataclasses import replace
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from devflow.integrations.telemetry.composition import compose_local_telemetry
from devflow.integrations.telemetry.local_credentials import WindowsTelemetryCredentials, _document, _secret
from devflow.integrations.telemetry.provision import SETTINGS_NAME, load_local_telemetry, main, provision_local_telemetry
from devflow.integrations.telemetry.settings import TelemetrySettings, TelemetrySettingsFile
from devflow.application.common.credentials import CredentialBindingRejected, CredentialUnavailable, SecretValue
from tests.integrations.telemetry.test_binding import binding


class MemoryCredentials:
    def __init__(self):
        self.values = {}
        self.reads = []

    def write(self, selected, secret):
        if selected.credential_ref in self.values:
            raise AssertionError("Credential overwrite")
        self.values[selected.credential_ref] = _document(selected, secret)

    def resolve(self, selected):
        self.reads.append(selected)
        return _secret(selected, self.values[selected.credential_ref])

    def delete(self, selected):
        self.values.pop(selected.credential_ref, None)


class LocalTelemetryProvisionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.data = self.root / "backend"
        self.data.mkdir()
        self.secret_file = self.root / "explicit-key.txt"
        self.secret_file.write_text("Langfuse\nsk-lf-explicit-fake-secret\nOther: sk-unrelated-provider", encoding="utf-8")
        self.vault = MemoryCredentials()

    def provision(self, **changes):
        options = dict(endpoint="https://langfuse.invalid", public_key="pk-lf-existing-project",
            project_id="devflow", secret_file=self.secret_file, credential_store=self.vault)
        options.update(changes)
        return provision_local_telemetry(self.data, **options)

    def test_explicit_import_persists_only_reference_and_normal_startup_uses_system_store(self):
        selected = self.provision()
        path = self.data / SETTINGS_NAME
        document = path.read_text()
        self.assertNotIn("sk-lf-", document)
        self.assertNotIn("sk-unrelated", document)
        self.assertNotIn(str(self.secret_file), document)
        self.assertTrue(selected.credential_ref.startswith("windows-credential:DevFlow/telemetry/"))
        self.assertEqual((selected.config_version, selected.enabled, selected.project_id), (1, True, "devflow"))
        self.secret_file.unlink()
        local = load_local_telemetry(self.data, credential_store_factory=lambda: self.vault)
        self.assertEqual(local.settings.binding, selected)
        self.assertEqual(local.resolve(selected).reveal(), "sk-lf-explicit-fake-secret")
        self.assertEqual(self.vault.reads, [selected])

    def test_absent_settings_do_not_construct_system_store_or_read_import_file(self):
        factory = Mock(side_effect=AssertionError("system credentials"))
        local = load_local_telemetry(self.data, credential_store_factory=factory)
        self.assertIsNone(local.settings.binding)
        factory.assert_not_called()
        self.assertFalse((self.data / SETTINGS_NAME).exists())
        with DataDirectoryLease(self.data) as lease:
            database = SqliteDatabase(self.data / "business.sqlite3")
            with patch("devflow.integrations.telemetry.provision.WindowsTelemetryCredentials", factory):
                observer = compose_local_telemetry(database, lease)
            self.assertFalse(observer.enabled)
            self.assertEqual(observer.stats().failed, 0)
            self.assertTrue(observer.close(0.2).closed)
        factory.assert_not_called()

    def test_existing_configuration_requires_exact_version_and_retains_old_immutable_reference(self):
        first = self.provision()
        for expected in (None, 2):
            with self.subTest(expected=expected), self.assertRaises(CredentialBindingRejected):
                self.provision(expected_version=expected)
        second = self.provision(expected_version=1)
        self.assertEqual(second.config_version, 2)
        self.assertNotEqual(first.credential_ref, second.credential_ref)
        self.assertEqual(len(self.vault.values), 2)
        local = load_local_telemetry(self.data, credential_store_factory=lambda: self.vault)
        with self.assertRaises(CredentialBindingRejected):
            local.resolve(first)
        self.assertEqual(local.resolve(second).reveal(), "sk-lf-explicit-fake-secret")

    def test_failed_publication_removes_only_new_credential_and_preserves_previous_settings(self):
        first = self.provision()
        original = (self.data / SETTINGS_NAME).read_bytes()
        with patch("devflow.integrations.telemetry.provision.os.replace", side_effect=OSError("publish unavailable")):
            with self.assertRaises(OSError):
                self.provision(expected_version=1)
        self.assertEqual((self.data / SETTINGS_NAME).read_bytes(), original)
        self.assertEqual(set(self.vault.values), {first.credential_ref})
        self.assertEqual(list(self.data.glob(".telemetry-settings-*.tmp")), [])

    def test_binding_substitution_revocation_and_secret_envelope_changes_fail_closed(self):
        selected = self.provision()
        for changes in ({"endpoint": "https://other.invalid"}, {"project_id": "other"},
                        {"public_key": "pk-lf-other"}, {"enabled": False}, {"config_version": 2}):
            replacement = replace(selected, **changes)
            with self.subTest(changes=changes), self.assertRaises(CredentialBindingRejected):
                self.vault.resolve(replacement)
        local = load_local_telemetry(self.data, credential_store_factory=lambda: self.vault)
        (self.data / SETTINGS_NAME).write_text(json.dumps(TelemetrySettings(replace(selected, enabled=False)).document()))
        with self.assertRaises(CredentialBindingRejected):
            local.resolve(selected)

    def test_duplicate_missing_or_multiple_langfuse_secrets_are_rejected_before_vault_write(self):
        for text in ("sk-other-provider", "sk-lf-one sk-lf-two", "sk-lf-one\nsk-lf-one", "x" * 16385):
            with self.subTest(text=text[:40]):
                self.secret_file.write_text(text)
                with self.assertRaises(CredentialUnavailable):
                    self.provision()
                self.assertFalse(self.vault.values)
                self.assertFalse((self.data / SETTINGS_NAME).exists())

    def test_existing_backend_lease_blocks_import_without_touching_vault(self):
        with DataDirectoryLease(self.data):
            with self.assertRaises(InstanceAlreadyRunning):
                self.provision()
        self.assertFalse(self.vault.values)
        self.assertFalse((self.data / SETTINGS_NAME).exists())

    def test_changed_or_unsafe_settings_return_unavailable_without_startup_failure(self):
        self.provision()
        (self.data / SETTINGS_NAME).write_text('{"secret":"not-settings"}')
        with DataDirectoryLease(self.data) as lease:
            observer = compose_local_telemetry(SqliteDatabase(self.data / "business.sqlite3"), lease)
            self.assertFalse(observer.enabled)
            self.assertEqual(observer.stats().failed, 1)
            observer.close(0.2)

    def test_cli_forwards_only_explicit_import_arguments_and_redacts_all_errors(self):
        arguments = ["--data-dir", str(self.data), "--secret-file", str(self.secret_file),
            "--endpoint", "https://langfuse.invalid", "--public-key", "pk-lf-existing-project", "--project-id", "devflow"]
        output, error = io.StringIO(), io.StringIO()
        with patch("devflow.integrations.telemetry.provision.provision_local_telemetry") as provision, \
                redirect_stdout(output), redirect_stderr(error):
            self.assertEqual(main(arguments), 0)
        self.assertEqual(output.getvalue(), "DEVFLOW_TELEMETRY_PROVISIONED\n")
        self.assertEqual(error.getvalue(), "")
        self.assertEqual(provision.call_args.kwargs["secret_file"], self.secret_file)
        with patch("devflow.integrations.telemetry.provision.provision_local_telemetry",
                   side_effect=RuntimeError("sk-lf-SENTINEL " + str(self.secret_file))), \
                redirect_stdout(output), redirect_stderr(error):
            self.assertEqual(main(arguments), 1)
        self.assertEqual(error.getvalue(), "DEVFLOW_TELEMETRY_PROVISION_FAILED\n")


@unittest.skipUnless(sys.platform == "win32", "Windows Credential Manager required")
class ActualWindowsTelemetryCredentialTests(unittest.TestCase):
    def test_current_user_system_roundtrip_checks_complete_binding_and_removes_test_entry(self):
        selected = binding(public_key="pk-lf-fake-project",
            credential_ref="windows-credential:DevFlow/telemetry/" + uuid4().hex)
        store = WindowsTelemetryCredentials()
        try:
            store.write(selected, SecretValue("sk-lf-test-fake-secret"))
            self.assertEqual(store.resolve(selected).reveal(), "sk-lf-test-fake-secret")
            with self.assertRaises(CredentialBindingRejected):
                store.resolve(replace(selected, project_id="other"))
            with self.assertRaises(CredentialBindingRejected):
                store.write(selected, SecretValue("sk-lf-other-secret"))
        finally:
            store.delete(selected)
        with self.assertRaises(CredentialUnavailable):
            store.resolve(selected)
