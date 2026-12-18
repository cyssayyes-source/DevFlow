"""Explicit trusted telemetry selection and credential failure isolation."""

from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from devflow.integrations.telemetry.worker import TelemetryBinding, build_bound_telemetry
from devflow.application.common.credentials import CredentialBindingRejected, SecretValue
from devflow.integrations.telemetry.ports import NoopTelemetry


def binding(**changes):
    return replace(TelemetryBinding("telemetry-main", 1, "https://langfuse.invalid/",
        "pk-explicit", "vault:telemetry/devflow", "devflow", enabled=True), **changes)


class TrustedTelemetryBindingTests(unittest.TestCase):
    def test_default_and_disabled_do_not_resolve_or_construct_worker(self):
        reader = Mock(side_effect=AssertionError("secret lookup"))
        with patch("devflow.integrations.telemetry.worker.build_telemetry") as builder:
            for selected in (None, binding(enabled=False)):
                sink = build_bound_telemetry(selected, secret_reader=reader)
                self.assertTrue(sink.close().closed)
        builder.assert_not_called()
        reader.assert_not_called()

    def test_original_binding_is_resolved_once_and_uses_paced_metadata_defaults(self):
        selected = binding()
        reader = Mock(return_value=SecretValue("sk-explicit-fake"))
        with patch("devflow.integrations.telemetry.worker.build_telemetry", return_value=NoopTelemetry()) as builder:
            build_bound_telemetry(selected, secret_reader=reader)
        reader.assert_called_once_with(selected)
        config = builder.call_args.args[0]
        self.assertTrue(config.enabled)
        self.assertEqual(config.endpoint, "https://langfuse.invalid")
        self.assertEqual(config.public_key, "pk-explicit")
        self.assertEqual(config.secret_key, "sk-explicit-fake")
        self.assertEqual(config.approved_scope, "metadata-v1")
        self.assertEqual(config.min_export_interval, 1)
        self.assertNotIn("sk-explicit", repr(config))
        self.assertNotIn("pk-explicit", repr(selected))

    def test_revoked_missing_and_wrong_secret_do_not_fall_back_or_block_startup(self):
        for reader in (None, Mock(side_effect=CredentialBindingRejected("revoked")),
                       Mock(return_value="plain-secret-is-not-the-capability")):
            with self.subTest(reader=reader), patch("devflow.integrations.telemetry.worker.build_telemetry") as builder:
                sink = build_bound_telemetry(binding(), secret_reader=reader)
                self.assertEqual(sink.stats().failed, 1)
                self.assertTrue(sink.close().closed)
                builder.assert_not_called()

    def test_scope_and_binding_shape_are_closed(self):
        for changes in ({"approved_scope": "all"}, {"enabled": 1}, {"config_version": True},
                        {"credential_ref": "bad\nref"}, {"project_id": ""}, {"public_key": "a:b"},
                        {"endpoint": "https://langfuse.invalid/?credential=bad"},
                        {"endpoint": "http://127.0.0.1"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                binding(**changes)
        self.assertEqual(binding(endpoint="http://127.0.0.1:9999/", trusted_local_development=True).endpoint,
                         "http://127.0.0.1:9999")
