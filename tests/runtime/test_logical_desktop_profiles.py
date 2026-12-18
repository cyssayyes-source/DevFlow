"""Explicit registry selection never rewrites old profiles or creates authority."""

from dataclasses import replace
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.desktop_profile_preset import LOGICAL_POLICY_ID
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.runtime.runs import RunService
from tests.runtime.support import NOW, RuntimeFixture


class LogicalDesktopProfileTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.manager = NativeReadCatalog(self.db, self.store)
        self.installed = self.manager.install(created_at=NOW)
        self.legacy = self.registry(False)
        self.logical = self.registry(True)
        self.proposal = DesktopProfileProposal("desktop_model", None, "openai",
            "https://EXAMPLE.invalid:443/v1/", "desktop_ref", "model_one", False, True)

    def registry(self, logical):
        return DesktopProfileRegistry(self.db, self.health, self.lease, self.installed, self.manager.metadata,
            logical=logical, clock=lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))

    def dump(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def request(self, profile, max_loops=1):
        model = profile.document()["model_binding"]["profile"]
        return {"contract_version": "logical-run.v1", "text": "Inspect the workspace", "execution_mode": "controlled_local",
            "model": {key: model[key] for key in ("provider_id", "model_id", "api_profile")} | {
                "configuration_ref": profile.document()["provider_binding"]["config_id"]},
            "execution_limits": {"mode": "loop_only.v1", "max_loops": max_loops}}

    def test_original_receipt_precedes_mode_and_only_explicit_cas_changes_policy(self):
        old_receipt = self.legacy.register(self.proposal, idempotency_key="old_key")
        old = self.legacy.get(self.proposal.config_id).profile
        before = self.dump()
        with patch.object(self.logical, "_catalog", side_effect=AssertionError("no current catalog on replay")):
            self.assertEqual(self.logical.register(self.proposal, idempotency_key="old_key"), old_receipt)
            self.assertEqual(self.logical.resolve_register(self.proposal, idempotency_key="old_key"), old_receipt)
        self.assertEqual(self.logical.snapshot(), TrustedRunProfiles(()))
        self.assertEqual(self.legacy.snapshot(), TrustedRunProfiles((old,)))
        self.assertEqual(self.dump(), before)

        proposal = replace(self.proposal, expected_version=1)
        receipt = self.logical.register(proposal, idempotency_key="explicit_logical_version")
        current = self.logical.get(self.proposal.config_id).profile
        self.assertEqual(receipt.config_version, 2)
        self.assertNotEqual(current.sha256, old.sha256)
        self.assertEqual(current.document()["version"], 2)
        self.assertEqual(self.registry(True).snapshot(), TrustedRunProfiles((current,)))
        self.assertEqual(self.registry(False).snapshot(), TrustedRunProfiles(()))
        self.assertEqual(self.logical.get(self.proposal.config_id, version=1).profile.content, old.content)
        before = self.dump()
        self.assertEqual(self.legacy.register(proposal, idempotency_key="explicit_logical_version"), receipt)
        self.assertEqual(self.legacy.resolve_register(self.proposal, idempotency_key="old_key"), old_receipt)
        self.assertEqual(self.dump(), before)
        with self.db.snapshot() as reader:
            self.assertEqual({row[0] for row in reader.execute("SELECT status FROM tool_availability")}, {"disabled"})
            self.assertEqual(reader.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_fixed_logical_profile_keeps_exact_tools_and_only_technical_bounds(self):
        for provider in ("openai", "deepseek"):
            proposal = replace(self.proposal, config_id=provider, provider_id=provider, thinking=provider == "deepseek")
            with patch("httpx.AsyncClient", side_effect=AssertionError("no client")), \
                    patch("devflow.infrastructure.credentials.persistent.PersistentCredentialResolver.resolve",
                          side_effect=AssertionError("no secret")):
                self.logical.register(proposal, idempotency_key=provider)
            profile = self.logical.get(provider).profile
            document = profile.document()
            self.assertEqual((document["graph_version"], document["state_schema_version"]),
                             (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION))
            self.assertEqual(document["model_binding"]["profile"]["adapter_version"], "langchain_attempt_v1")
            self.assertEqual(document["model_binding"]["profile"]["capability_version"], LOGICAL_POLICY_ID)
            self.assertEqual(document["tool_catalog"], self.installed.snapshot)
            self.assertEqual([entry["tool"] for entry in document["actor_tools"]], list(self.installed.tools.values()))
            for absent in ("budget", "loop_policy", "deadline_at", "max_loops"):
                self.assertNotIn(absent, document)
            self.assertEqual((document["max_output_tokens"], document["timeout_seconds"], document["max_tool_calls"]),
                             (4096, 60, 4))
            for maximum in (1, 9007199254740991):
                profile.check_request(self.request(profile, maximum))
            with self.assertRaises(AdmissionDenied):
                profile.check_request(self.request(profile) | {"budget": {}})

    def test_registered_profile_creates_real_logical_run_and_blocks_active_replacement(self):
        self.logical.register(self.proposal, idempotency_key="original")
        profile = self.logical.get(self.proposal.config_id).profile
        with self.db.transaction() as tx:
            for tool in self.installed.tools.values():
                self.manager.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        service = RunService(self.db, self.manager.metadata, observe_root=self.service._observe_root, health=self.health)
        request = self.request(profile)
        run = service.create_profiled("first", request, idempotency_key="create", profiles=self.logical.snapshot())
        config = service.configuration(run["id"])
        self.assertEqual(config["runtime_profile_hash"], profile.sha256)
        self.assertEqual(config["runtime_profile"], profile.document())
        self.assertNotIn("budget", config)
        with self.db.snapshot() as reader:
            limits = read_run_limits(reader, run["id"])
            self.assertEqual((limits.max_loops, limits.budget, limits.deadline_at), (1, None, None))
            self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        before = self.dump()
        for registry in (self.legacy, self.logical):
            with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_IN_USE"):
                registry.register(replace(self.proposal, expected_version=1), idempotency_key="blocked")
            with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_IN_USE"):
                registry.revoke(self.proposal.config_id, expected_version=1, idempotency_key="blocked_revoke")
        self.assertEqual(service.create_profiled("first", request, idempotency_key="create",
            profiles=TrustedRunProfiles(())), run)
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_corrupt_opposite_mode_is_validated_before_snapshot_filter(self):
        self.legacy.register(self.proposal, idempotency_key="old")
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_desktop_profile_version")
            tx.execute("UPDATE desktop_profile_versions SET profile_document='{}'")
            tx.commit()
        before = self.dump()
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_RECORD_CORRUPT"):
            self.logical.snapshot()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.dump(), before)

    def test_original_registration_transaction_rolls_back_logical_profile_and_receipt(self):
        original = SqliteUnitOfWork.store_receipt
        before = self.dump()

        def fail(tx, *args, **kwargs):
            original(tx, *args, **kwargs)
            self.assertEqual(tx.execute("SELECT json_extract(profile_document,'$.version') FROM desktop_profile_versions").fetchone()[0], 2)
            raise StorageError("after original receipt")

        with patch.object(SqliteUnitOfWork, "store_receipt", fail), self.assertRaises(StorageError):
            self.logical.register(self.proposal, idempotency_key="rollback")
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")


if __name__ == "__main__":
    unittest.main()
