"""Pure Run preflight policy validation."""

import unittest

from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import RunCreationError
from devflow.application.runs.create import validate_preflight_policy


class RunPreflightPolicyTests(unittest.TestCase):
    def setUp(self):
        self.binding = ProviderBinding(
            "provider", 1, "openai", "openai.responses.v1", "https://api.example.invalid/v1", "secret"
        )
        self.request = {
            "execution_mode": "controlled_local",
            "model": {
                "provider_id": "openai",
                "api_profile": "openai.responses.v1",
                "configuration_ref": "provider",
            },
        }
        self.values = {
            "permission_preset": "ask",
            "logical": False,
            "binding": self.binding,
            "graph_version": "bounded-run-v1",
            "state_schema_version": 1,
            "capabilities": frozenset({"read"}),
            "logical_graphs": {"devflow-run-graph-loop-only-v1": 7},
        }

    def test_accepts_supported_legacy_profile(self):
        validate_preflight_policy(self.request, **self.values)

    def test_accepts_supported_logical_profile(self):
        values = dict(self.values, logical=True, graph_version="devflow-run-graph-loop-only-v1", state_schema_version=7)
        validate_preflight_policy(self.request, **values)

    def test_rejects_unsupported_permission_preset(self):
        values = dict(self.values, permission_preset="allow_all")
        with self.assertRaisesRegex(RunCreationError, "PERMISSION_PRESET_UNSUPPORTED"):
            validate_preflight_policy(self.request, **values)

    def test_rejects_provider_mismatch(self):
        request = dict(self.request, model=dict(self.request["model"], provider_id="other"))
        with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_MISMATCH"):
            validate_preflight_policy(request, **self.values)

    def test_rejects_graph_and_state_mode_mismatch(self):
        values = dict(self.values, logical=True)
        with self.assertRaisesRegex(RunCreationError, "RUN_PROFILE_LIMIT_MODE_MISMATCH"):
            validate_preflight_policy(self.request, **values)

    def test_rejects_invalid_capability(self):
        values = dict(self.values, capabilities=frozenset({""}))
        with self.assertRaisesRegex(RunCreationError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            validate_preflight_policy(self.request, **values)


if __name__ == "__main__":
    unittest.main()
