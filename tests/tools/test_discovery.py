from copy import deepcopy
import unittest

from contracts.validation import ContractError
from devflow.tools.discovery import TrustedToolDiscovery
from devflow.tools.registry import ToolRegistry
from test_harness import HarnessFixture


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.f = HarnessFixture()
        self.discovery = TrustedToolDiscovery(self.f.registry)

    def test_candidate_is_verified_detached_and_not_registered_or_enabled(self):
        definition = deepcopy(self.f.definition)
        definition["tool_id"] = "native.new_tool"
        tool = self.f.ref(definition)
        candidate, = self.discovery.discover((tool,))
        self.assertEqual(candidate.definition, definition)
        self.assertEqual(candidate.tool, tool)
        candidate.definition["required_capabilities"].clear()
        candidate.tool["tool_id"] = "native.forged"
        self.assertEqual(candidate.definition, definition)
        self.assertEqual(candidate.tool, tool)
        with self.assertRaises(ContractError):
            self.f.registry.definition(tool)

    def test_invalid_candidate_after_valid_has_no_partial_registration(self):
        registry = ToolRegistry(self.f.artifacts.read, self.f.availability)
        broken = deepcopy(self.f.tool)
        broken["definition_digest"] = "0" * 64
        with self.assertRaises(ContractError):
            TrustedToolDiscovery(registry).discover((self.f.tool, broken))
        with self.assertRaises(ContractError):
            registry.definition(self.f.tool)

    def test_duplicate_origin_and_directory_limits_are_rejected(self):
        with self.assertRaises(ContractError):
            self.discovery.discover((self.f.tool, self.f.tool))
        definition = deepcopy(self.f.definition)
        definition["tool_id"] = "mcp.server.echo"
        definition["origin"] = {"kind": "mcp", "server_id": "server_test",
                                "remote_tool_name": "echo", "server_profile_digest": "b" * 64}
        with self.assertRaises(ContractError):
            self.discovery.discover((self.f.ref(definition),))
        with self.assertRaises(ContractError):
            TrustedToolDiscovery(self.f.registry, max_tools=1).discover((self.f.tool, self.f.tool))
        for limit in (True, 0, 1025):
            with self.assertRaises(ValueError):
                TrustedToolDiscovery(self.f.registry, max_tools=limit)

    def test_live_availability_does_not_change_original_catalog_or_candidate(self):
        original = deepcopy(self.f.catalog)
        enabled, = self.discovery.catalog_availability(self.f.catalog)
        self.assertEqual(enabled.availability["status"], "enabled")
        self.f.availability_status = "revoked"
        revoked, = self.discovery.catalog_availability(self.f.catalog)
        self.assertEqual(revoked.availability["status"], "revoked")
        self.assertEqual(enabled.availability["status"], "enabled")
        self.assertEqual(revoked.candidate.tool, self.f.tool)
        self.assertEqual(self.f.catalog, original)
        revoked.availability["tool"].clear()
        self.assertEqual(revoked.availability["tool"], self.f.tool)

    def test_missing_definition_or_wrong_availability_binding_fails_closed(self):
        registry = ToolRegistry(self.f.artifacts.read, self.f.availability)
        with self.assertRaises(ContractError):
            TrustedToolDiscovery(registry).catalog_availability(self.f.catalog)
        registry.register(self.f.tool)
        registry._availability = lambda tool: {"tool": {**tool, "version": 2}, "status": "enabled",
                                             "revision": 1, "evidence_ref": self.f.evidence}
        with self.assertRaises(ContractError):
            TrustedToolDiscovery(registry).catalog_availability(self.f.catalog)

    def test_empty_exposure_checks_original_catalog_before_name_resolution(self):
        exposure = {"catalog": {**self.f.catalog, "catalog_digest": "0" * 64}, "role": "planner",
                    "profile_digest": "c" * 64, "entries": []}
        with self.assertRaises(ContractError) as raised:
            self.f.registry.resolve_exposure(exposure, "unknown")
        self.assertEqual(raised.exception.code, "TOOL_CATALOG_MISMATCH")

    def test_catalog_membership_is_detached_and_hash_checked(self):
        tools = self.f.registry.catalog_tools(self.f.catalog)
        tools[0]["tool_id"] = "native.forged"
        self.assertEqual(self.f.registry.catalog_tools(self.f.catalog), (self.f.tool,))
        changed = {**self.f.catalog, "version": 2}
        with self.assertRaises(ContractError):
            self.f.registry.catalog_tools(changed)


if __name__ == "__main__":
    unittest.main()
