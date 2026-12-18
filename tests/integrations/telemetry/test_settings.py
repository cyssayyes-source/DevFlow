"""Trusted configuration documents, complete binding checks and default off."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.integrations.telemetry.composition import compose_telemetry
from devflow.integrations.telemetry.settings import TelemetrySettings, TelemetrySettingsFile
from devflow.application.common.credentials import CredentialBindingRejected, SecretValue
from tests.telemetry.test_product_consumer import MemoryTelemetry
from tests.integrations.telemetry.test_binding import binding


class TelemetrySettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.file = TelemetrySettingsFile(self.root / "telemetry.json")
        self.selected = TelemetrySettings(binding())

    def write(self, selected):
        self.file.path.write_text(json.dumps(selected.document()), encoding="utf-8")

    def test_explicit_nonsecret_roundtrip_and_full_binding_revalidation(self):
        self.write(self.selected)
        self.assertEqual(self.file.snapshot(), self.selected)
        seen = []
        def read(selected):
            seen.append(selected)
            return SecretValue("sk-explicit-fake")
        secret = self.file.resolve(self.selected.binding, secret_reader=read)
        self.assertEqual(secret.reveal(), "sk-explicit-fake")
        self.assertEqual(seen, [self.selected.binding])
        self.assertNotIn("sk-explicit", self.file.path.read_text())
        self.assertNotIn("pk-explicit", repr(self.selected))

    def test_change_during_secret_resolution_is_rejected(self):
        self.write(self.selected)
        def read(selected):
            self.write(TelemetrySettings(replace(selected, enabled=False, config_version=2)))
            return SecretValue("sk-explicit-fake")
        with self.assertRaises(CredentialBindingRejected):
            self.file.resolve(self.selected.binding, secret_reader=read)

    def test_unknown_fields_secret_values_duplicate_keys_and_oversize_are_rejected(self):
        for document in (
            b'{"contract_version":"telemetry-settings.v1","binding":null,"secret":"forbidden"}',
            b'{"contract_version":"telemetry-settings.v1","binding":null,"binding":null}',
            b" " * 16385,
        ):
            with self.subTest(document=document[:60]), self.assertRaises(ValueError):
                TelemetrySettings.decode(document)

    def test_absent_and_disabled_selection_never_reads_database_or_secret(self):
        database = SqliteDatabase(self.root / "not-created.sqlite3")
        reader = Mock(side_effect=AssertionError("secret lookup"))
        with patch.object(SqliteDatabase, "snapshot", side_effect=AssertionError("database read")):
            for settings in (None, TelemetrySettings(), TelemetrySettings(binding(enabled=False))):
                consumer = compose_telemetry(database, settings=settings, secret_reader=reader)
                self.assertFalse(consumer.watch_run("original-run"))
                self.assertTrue(consumer.close(0.2).closed)
        reader.assert_not_called()
        self.assertFalse(database.path.exists())

    def test_reader_thread_start_failure_closes_exporter_and_returns_unavailable(self):
        database = SqliteDatabase(self.root / "not-created.sqlite3")
        sink = MemoryTelemetry()
        with patch("devflow.integrations.telemetry.composition.build_bound_telemetry", return_value=sink), \
                patch("devflow.runtime.telemetry_consumer.Thread.start", side_effect=RuntimeError("thread unavailable")):
            consumer = compose_telemetry(database, settings=self.selected,
                secret_reader=Mock(return_value=SecretValue("sk-explicit-fake")))
        self.assertTrue(sink.closed)
        self.assertEqual(consumer.stats().failed, 1)
        self.assertTrue(consumer.close(0.2).closed)

    def test_deferred_exporter_starts_once_and_close_before_start_never_resolves(self):
        database = SqliteDatabase(self.root / "not-created.sqlite3")
        for close_first in (False, True):
            with self.subTest(close_first=close_first), patch(
                    "devflow.integrations.telemetry.composition.build_bound_telemetry",
                    return_value=MemoryTelemetry()) as factory:
                consumer = compose_telemetry(database, settings=self.selected, defer_start=True)
                self.assertTrue(consumer.enabled)
                factory.assert_not_called()
                if close_first:
                    self.assertTrue(consumer.close(0.2).closed)
                consumer.start()
                consumer.start()
                self.assertEqual(factory.call_count, 0 if close_first else 1)
                self.assertTrue(consumer.close(0.2).closed)
        self.assertFalse(database.path.exists())
