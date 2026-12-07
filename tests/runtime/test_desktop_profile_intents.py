"""Fresh desktop choices never replace the profile pinned by an original intent."""

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial
import os
import unittest
from unittest.mock import Mock, patch

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.desktop_profile_preset import LEGACY_POLICY_ID, build_desktop_read_profile
from devflow.runtime.execution_owner import GRAPH_VERSION, STATE_SCHEMA_VERSION
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.runtime.owners import BackendOwner
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.workspace import FileIdentity
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.runtime.run_profiles import TrustedRunProfiles
from devflow.runtime.runs import RunCreationError, RunService
from devflow.workspaces.service import WorkspaceRoot
from tests.runtime.support import NOW, RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses the original registered Windows backend root")
class DesktopProfileIntentTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.setup_runtime()
        self.now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        manager = NativeReadCatalog(self.db, self.store)
        self.catalog = manager.install(created_at=NOW)
        self.metadata = manager.metadata
        with self.db.transaction() as tx:
            for tool in self.catalog.tools.values():
                self.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.catalog.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        self.runs = RunService(self.db, self.metadata,
            observe_root=lambda path: WorkspaceRoot(path, FileIdentity(1, 10)), health=self.health)
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.probe = WindowsBackendProcessProbe()
        self.addCleanup(self.probe.close)
        self.owner = BackendOwner(self.db, self.lease, self.saver, self.probe,
            worker_id="desktop_intent_worker", instance_id="desktop_intent_backend")
        self.owner.register(now=self.now)
        self.registry = DesktopProfileRegistry(self.db, self.health, self.lease, self.catalog, self.metadata,
            clock=lambda: self.now)
        self.proposal = DesktopProfileProposal("desktop_model", None, "openai", "https://api.example.invalid/v1",
            "desktop_credential_ref", "model_one", False, False)
        self.registry.register(self.proposal, idempotency_key="register_original")
        self.loader = Mock(wraps=self.registry.snapshot)
        self.intents = self.make_intents(self.loader)
        self.request = self.request_for("model_one")

    def make_intents(self, loader):
        return RunCreationIntentService(self.runs, TrustedRunProfiles(()), self.owner,
            clock=lambda: self.now, profile_loader=loader)

    def request_for(self, model_id):
        return {"text": "Inspect the workspace without modifying files", "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": model_id, "api_profile": "openai.responses.v1",
                      "configuration_ref": "desktop_model"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 50000,
                       "max_output_tokens_per_attempt": 4096, "max_active_seconds": 60,
                       "deadline_seconds": 600, "max_graph_steps": 100}}

    def prepare(self, *, service=None, request=None, key="create_original"):
        return (self.intents if service is None else service).prepare("first",
            self.request if request is None else request, idempotency_key=key, confirmation_scope="native_document")

    def confirm(self, intent, *, service=None):
        return (self.intents if service is None else service).confirm(intent.id, digest=intent.sha256,
            confirmation_scope="native_document", confirmation_id="original_confirmation")

    def facts(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def count(self, table):
        with self.db.snapshot() as reader:
            return reader.execute("SELECT count(*) FROM " + table).fetchone()[0]

    async def assert_no_execution(self):
        for table in ("workspace_claims", "graph_segments", "model_steps", "model_attempts", "tool_calls"):
            self.assertEqual(self.count(table), 0, table)
        for table in ("checkpoints", "writes"):
            async with self.saver.conn.execute("SELECT count(*) FROM " + table) as cursor:
                self.assertEqual((await cursor.fetchone())[0], 0, table)

    async def test_new_prepare_loads_the_current_registered_choice(self):
        original_record = self.registry.get("desktop_model")
        self.assertIsNotNone(original_record)
        first = self.prepare()
        self.loader.assert_called_once_with()
        first_config = first.document()["configuration"]
        self.assertEqual(first_config["runtime_profile_hash"], original_record.profile.sha256)
        self.assertEqual(first_config["runtime_profile"], original_record.profile.document())
        self.assertEqual(first_config["runtime_profile"]["max_output_tokens"], 4096)
        self.registry.register(replace(self.proposal, expected_version=1, model_id="model_two", streaming=True),
            idempotency_key="register_updated")
        current = self.registry.get("desktop_model")
        second = self.prepare(request=self.request_for("model_two"), key="create_current")
        self.assertEqual(self.loader.call_count, 2)
        current_config = second.document()["configuration"]
        self.assertEqual(current_config["runtime_profile_hash"], current.profile.sha256)
        self.assertEqual(current_config["runtime_profile"]["profile_version"], 2)
        self.assertEqual(current_config["runtime_profile"]["model_binding"]["profile"]["model_id"], "model_two")
        self.assertIs(current_config["runtime_profile"]["streaming"], True)
        self.assertEqual(first.document()["configuration"], first_config)
        self.assertEqual(self.count("run_creation_intents"), 2)
        self.assertEqual(self.count("runs"), 0)
        await self.assert_no_execution()

    async def test_legacy_intent_confirmation_keeps_original_profile_after_loader_restart(self):
        proposal = replace(self.proposal, config_id="legacy_model")
        with patch("devflow.runtime.desktop_profiles.build_desktop_read_profile",
                   partial(build_desktop_read_profile, policy_id=LEGACY_POLICY_ID)):
            receipt = self.registry.register(proposal, idempotency_key="legacy_register")
        request = self.request | {"model": self.request["model"] | {"configuration_ref": "legacy_model"}}
        original = self.prepare(request=request, key="legacy_intent")
        profile = original.document()["configuration"]["runtime_profile"]
        self.assertEqual((profile["graph_version"], profile["state_schema_version"]),
                         (GRAPH_VERSION, STATE_SCHEMA_VERSION))
        rebuilt = self.make_intents(self.registry.snapshot)
        self.assertEqual(self.prepare(service=rebuilt, request=request, key="legacy_intent"), original)
        created = self.confirm(original, service=rebuilt)
        self.assertEqual(self.runs.runtime_profile(created["id"]).document(), profile)
        self.assertEqual(self.runs.runtime_profile(created["id"]).sha256, receipt.profile_sha256)
        self.assertEqual(self.confirm(original, service=rebuilt), created)
        await self.assert_no_execution()

    async def test_original_prepare_key_replays_before_the_current_loader(self):
        original = self.prepare()
        self.registry.register(replace(self.proposal, expected_version=1, model_id="model_two"),
            idempotency_key="register_updated")
        loader = Mock(side_effect=AssertionError("Original intent must precede current selection"))
        rebuilt = self.make_intents(loader)
        before = self.facts()
        with patch.object(self.runs, "_observe_root", side_effect=AssertionError("No new root observation")), \
                patch.object(self.metadata, "read_artifact", side_effect=AssertionError("No new catalog read")):
            replayed = self.prepare(service=rebuilt)
        loader.assert_not_called()
        self.assertEqual(replayed, original)
        self.assertEqual(replayed.content, original.content)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.count("run_creation_intents"), 1)
        self.assertEqual(self.count("runs"), 0)
        await self.assert_no_execution()

    async def test_confirm_rechecks_the_original_version_without_selecting_replacement(self):
        original = self.prepare()
        original_profile = original.document()["configuration"]["runtime_profile"]
        self.registry.register(replace(self.proposal, expected_version=1, model_id="model_two"),
            idempotency_key="register_updated")
        loader = Mock(side_effect=AssertionError("Confirm must not load replacement configuration"))
        rebuilt = self.make_intents(loader)
        before = self.facts()
        with patch.object(self.runs, "prepare_profiled", wraps=self.runs.prepare_profiled) as preflight:
            with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_REVOKED"):
                self.confirm(original, service=rebuilt)
        loader.assert_not_called()
        self.assertEqual(preflight.call_count, 1)
        self.assertEqual(preflight.call_args.kwargs["profile"].document(), original_profile)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.count("runs"), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")
        resolved = rebuilt.resolve(original.id, digest=original.sha256, confirmation_scope="native_document")
        self.assertEqual((resolved.status, resolved.run), ("prepared", None))
        await self.assert_no_execution()

    async def test_committed_confirmation_replays_without_loader_or_new_run(self):
        original = self.prepare()
        created = self.confirm(original)
        self.assertEqual(created["status"], "queued")
        self.assertEqual(self.loader.call_count, 1)
        loader = Mock(side_effect=AssertionError("Original receipt must not reload profiles"))
        rebuilt = self.make_intents(loader)
        before = self.facts()
        with patch.object(self.runs, "_observe_root", side_effect=AssertionError("No new root observation")), \
                patch.object(self.metadata, "read_artifact", side_effect=AssertionError("No new catalog read")), \
                patch.object(TrustedRunProfiles, "select", side_effect=AssertionError("No new selection")):
            self.assertEqual(self.confirm(original, service=rebuilt), created)
            self.assertEqual(self.confirm(original, service=rebuilt), created)
            self.assertEqual(rebuilt.resolve(original.id, digest=original.sha256,
                confirmation_scope="native_document").run, created)
        loader.assert_not_called()
        self.assertEqual(self.facts(), before)
        self.assertEqual((self.count("runs"), self.count("run_configurations"), self.count("run_inputs")), (1, 1, 1))
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM command_receipts WHERE scope='create_run:first'").fetchone()[0], 1)
        self.assertEqual(self.runs.runtime_profile(created["id"]).sha256,
                         original.document()["configuration"]["runtime_profile_hash"])
        self.assertEqual(self.health.snapshot().status, "healthy")
        await self.assert_no_execution()

    async def test_queued_original_run_blocks_replacement_and_revocation(self):
        intent = self.prepare()
        created = self.confirm(intent)
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_IN_USE"):
            self.registry.register(replace(self.proposal, expected_version=1, model_id="replacement"),
                idempotency_key="replace_in_use")
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_IN_USE"):
            self.registry.revoke(self.proposal.config_id, expected_version=1, idempotency_key="revoke_in_use")
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(self.runs.runtime_profile(created["id"]).sha256,
                         intent.document()["configuration"]["runtime_profile_hash"])
        await self.assert_no_execution()


if __name__ == "__main__":
    unittest.main()
