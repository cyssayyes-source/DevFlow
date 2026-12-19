"""Production patch definitions and immutable installation through the real store."""

from copy import deepcopy
import os
from unittest.mock import patch
import unittest

from contracts.validation import ContractError
from devflow.runtime.native_patch_catalog import NativePatchCatalog
from devflow.application.common.errors import StorageError
from devflow.runtime.runs import RunCreationError, RunService
from devflow.tools.registry import ToolRegistry
from tests.integration import test_patch_gateway as patch_tests

PatchFixture = patch_tests.PatchFixture
NOW = patch_tests.NOW


@unittest.skipUnless(os.name == "nt", "Real Windows patch catalog composition")
class PatchCatalogTests(PatchFixture, unittest.TestCase):
    def setUp(self):
        self.setup_patch()
        self.catalog = NativePatchCatalog(self.db, self.store)
        self.installed = self.catalog.install(created_at=NOW)
        self.registry = ToolRegistry(self.catalog.metadata.read_artifact, self.catalog.metadata.availability)
        self.registry.register(self.installed.tool)

    def test_default_disabled_restart_reuses_and_never_reenables(self):
        tool = self.installed.tool
        self.assertEqual(self.catalog.metadata.availability(tool)["status"], "disabled")
        with self.db.transaction() as tx:
            self.catalog.metadata.set_availability(tx, tool, expected_revision=1, status="revoked",
                evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        with patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("must reuse")):
            self.assertEqual(NativePatchCatalog(self.db, self.store).install(created_at=NOW), self.installed)
        self.assertEqual(self.catalog.metadata.availability(tool)["status"], "revoked")
        mutated = self.installed.tool
        mutated["version"] = 99
        self.assertEqual(self.installed.tool["version"], 16)

    def test_definition_rejects_replacement_and_extra_authority(self):
        definition = self.registry.definition(self.installed.tool)
        self.assertEqual(definition["recovery_class"], "verifiable_write")
        self.assertIsNotNone(definition["verifier_profile_ref"])
        arguments = self.arguments()
        self.registry.schemas.validate(definition["input_schema"], arguments, 1048576)
        for invalid in ({**arguments, "reverts_change_set_id": "other"}, {**arguments, "shell": "cmd"},
                        {"operations": []}, {"operations": arguments["operations"] * 51}):
            with self.subTest(invalid=tuple(invalid)), self.assertRaises(ContractError):
                self.registry.schemas.validate(definition["input_schema"], invalid, 1048576)
        with patch("devflow.runtime.native_patch_catalog._implementation_digest", return_value="b" * 64):
            with self.assertRaises(StorageError):
                self.catalog.install(created_at=NOW)

    def test_default_run_creation_rejects_write_and_allowlist_requires_exact_ref(self):
        config = self.runs.configuration(self.run["id"])
        request = deepcopy(self.runs.input_snapshot(self.run["id"])["trigger_message"])
        create_request = {"text": request["content"], "execution_mode": "controlled_local",
                          "model": config["model"], "budget": config["budget"]}
        from devflow.application.common.credentials import ProviderBinding
        from devflow.workspaces.models import WorkspaceRoot
        from devflow.infrastructure.workspace.windows import WindowsWorkspace

        def observe(path):
            return WorkspaceRoot(path, WindowsWorkspace(path).root_identity)

        for allowed in ((), (self.installed.tool,)):
            service = RunService(self.db, self.manager.metadata, observe_root=observe, patch_tools=allowed)
            with self.subTest(allowed=bool(allowed)), self.assertRaisesRegex(RunCreationError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
                service.prepare(self.run["session_id"], create_request,
                    binding=ProviderBinding(**config["provider_binding"]), catalog=config["catalog"],
                    graph_version="patch-human-v2", state_schema_version=2,
                    capabilities=frozenset({"workspace_read", "workspace_write"}))


@unittest.skipUnless(os.name == "nt", "Real Windows patch execution")
class InstalledPatchIntegration(PatchFixture, unittest.IsolatedAsyncioTestCase):
    """One actual approval/write consumes the production definition, not a copied schema."""

    def setUp(self):
        self.setup_patch(production_catalog=True)

    async def test_installed_schema_and_handler_execute_real_approved_write(self):
        await patch_tests.PatchGatewayTests.test_actual_approval_consumption_precedes_journal_and_two_writes(self)
