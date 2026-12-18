"""Real profile registration transactions, source faults and historical receipts."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial
from threading import Barrier
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.desktop_profile_preset import LEGACY_POLICY_ID, POLICY_ID, build_desktop_read_profile
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.tools.validation import canonical_bytes
from tests.runtime.support import NOW, RuntimeFixture


class DesktopProfileRegistryTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.manager = NativeReadCatalog(self.db, self.store)
        self.installed = self.manager.install(created_at=NOW)
        self.registry = self.reopen()
        self.proposal = DesktopProfileProposal("desktop_choice", None, "openai",
            "https://EXAMPLE.invalid:443/v1/", "desktop_secret_ref", "model_one", False, False)

    def reopen(self):
        return DesktopProfileRegistry(self.db, self.health, self.lease, self.installed,
            self.manager.metadata, clock=lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))

    def register(self, proposal=None, key="original"):
        return self.registry.register(proposal or self.proposal, idempotency_key=key)

    def dump(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def test_previous_catalog_requires_explicit_revision_without_blocking_startup(self):
        with patch("devflow.runtime.native_catalog._VERSION", 16):
            previous = self.manager.install(created_at=NOW)
        old_registry = DesktopProfileRegistry(self.db, self.health, self.lease, previous, self.manager.metadata)
        old_registry.register(self.proposal, idempotency_key="previous")
        original = old_registry.get(self.proposal.config_id).profile
        self.assertEqual(self.registry.snapshot(), TrustedRunProfiles(()))
        self.assertEqual(self.registry.get(self.proposal.config_id).profile, original)
        self.register(replace(self.proposal, expected_version=1), "upgrade")
        current, = self.registry.snapshot().profiles
        self.assertEqual(current.document()["tool_catalog"], self.installed.snapshot)
        self.assertEqual(self.registry.get(self.proposal.config_id, version=1).profile, original)

    def test_registration_reopen_and_history_preserve_exact_original_receipts(self):
        with patch("devflow.infrastructure.credentials.persistent.PersistentCredentialResolver.resolve",
                   side_effect=AssertionError("Registration cannot read credentials")):
            first = self.register()
            self.assertEqual(self.proposal.endpoint, "https://example.invalid/v1")
            profile = self.registry.get(self.proposal.config_id).profile
            self.assertEqual(self.reopen().snapshot(), TrustedRunProfiles((profile,)))
            second_proposal = replace(self.proposal, expected_version=1, model_id="model_two", streaming=True)
            second = self.register(second_proposal, "second")
            self.assertEqual(second.config_version, 2)
            self.assertNotEqual(second.profile_sha256, first.profile_sha256)
            history = self.registry.history(self.proposal.config_id, limit=1)
            self.assertEqual(history[0].status, "historical")
            self.assertEqual(history[0].profile, profile)
            self.assertEqual(self.registry.history(self.proposal.config_id, after_version=1)[0].status, "current")
            revoked = self.registry.revoke(self.proposal.config_id, expected_version=2, idempotency_key="revoke")
            before = self.dump()
            with patch.object(self.registry, "_catalog", side_effect=AssertionError("Historical replay needs no catalog read")):
                self.assertEqual(self.register(), first)
                self.assertEqual(self.register(second_proposal, "second"), second)
                self.assertEqual(self.registry.revoke(self.proposal.config_id, expected_version=2,
                    idempotency_key="revoke"), revoked)
                self.assertEqual(self.registry.resolve_register(self.proposal, idempotency_key="original"), first)
                self.assertEqual(self.registry.resolve_revoke(self.proposal.config_id, expected_version=2,
                    idempotency_key="revoke"), revoked)
            self.assertEqual(before, self.dump())
            self.assertEqual(self.registry.snapshot().profiles, ())
            self.assertEqual(self.registry.get(self.proposal.config_id).status, "revoked")
            self.assertEqual(self.registry.list_current()[0].status, "revoked")
            with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_REVOKED"):
                self.register(replace(second_proposal, expected_version=2), "cannot_reactivate")
        with self.db.snapshot() as reader:
            for table in ("runs", "model_attempts", "tool_calls", "workspace_claims"):
                self.assertEqual(reader.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual({row[0] for row in reader.execute("SELECT status FROM tool_availability")}, {"disabled"})

    def test_key_conflict_cas_and_foreign_config_are_business_refusals(self):
        self.register()
        before = self.dump()
        with self.assertRaises(IdempotencyConflict):
            self.register(replace(self.proposal, model_id="other"))
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_VERSION_CONFLICT"):
            self.register(key="different_key")
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_NOT_MANAGED"):
            self.register(replace(self.proposal, config_id="provider", expected_version=1), "foreign")
        self.assertEqual(before, self.dump())
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_legacy_registration_stays_original_until_explicit_cas_update(self):
        with patch("devflow.runtime.desktop_profiles.build_desktop_read_profile",
                   partial(build_desktop_read_profile, policy_id=LEGACY_POLICY_ID)):
            first = self.register()
        original = self.registry.get(self.proposal.config_id).profile
        before = self.dump()
        reopened = self.reopen()
        self.assertEqual(reopened.snapshot(), TrustedRunProfiles((original,)))
        self.assertEqual(reopened.resolve_register(self.proposal, idempotency_key="original"), first)
        self.assertEqual(reopened.register(self.proposal, idempotency_key="original"), first)
        self.assertEqual(self.dump(), before)
        second = reopened.register(replace(self.proposal, expected_version=1), idempotency_key="explicit_upgrade")
        current = reopened.get(self.proposal.config_id).profile
        document = current.document()
        self.assertEqual((document["graph_version"], document["state_schema_version"]),
                         (CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION))
        self.assertEqual(document["loop_policy"]["value"]["policy_id"], POLICY_ID)
        self.assertEqual(second.config_version, 2)
        self.assertNotEqual(first.profile_sha256, second.profile_sha256)
        self.assertEqual(reopened.snapshot(), TrustedRunProfiles((current,)))
        self.assertEqual(reopened.get(self.proposal.config_id, version=1).profile, original)
        self.assertEqual(reopened.resolve_register(self.proposal, idempotency_key="original"), first)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_failure_after_receipt_staging_rolls_back_config_profile_head_and_audit(self):
        before = self.dump()
        original = SqliteUnitOfWork.store_receipt

        def fail(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            self.assertEqual(tx.execute("SELECT count(*) FROM desktop_profile_versions").fetchone()[0], 1)
            self.assertIsNotNone(tx.execute("SELECT 1 FROM provider_configuration_heads WHERE config_id=?",
                                           (self.proposal.config_id,)).fetchone())
            self.assertEqual(result.response_status, 201)
            raise StorageError("injected after actual profile receipt")

        with patch.object(SqliteUnitOfWork, "store_receipt", fail), self.assertRaises(StorageError):
            self.register()
        self.assertEqual(before, self.dump())
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_two_writers_with_same_expected_version_commit_only_one(self):
        self.register()
        ready = Barrier(2)

        def attempt(index):
            ready.wait(timeout=10)
            try:
                return self.reopen().register(replace(self.proposal, expected_version=1,
                    model_id="model_" + str(index)), idempotency_key="update_" + str(index))
            except AdmissionDenied as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, (2, 3)))
        self.assertEqual(results.count("DESKTOP_PROFILE_VERSION_CONFLICT"), 1)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM desktop_profile_versions").fetchone()[0], 2)
            self.assertEqual(reader.execute("SELECT count(*) FROM command_receipts WHERE scope='desktop_profile:register'").fetchone()[0], 2)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_current_limit_and_keyset_discovery_do_not_select_a_default(self):
        with patch("devflow.runtime.desktop_profiles._MAX_CURRENT", 2):
            self.register(replace(self.proposal, config_id="a"), "a")
            self.register(replace(self.proposal, config_id="b", provider_id="deepseek", thinking=True), "b")
            with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_LIMIT"):
                self.register(replace(self.proposal, config_id="c"), "c")
            first = self.registry.list_current(limit=1)
            second = self.registry.list_current(after=first[0].proposal.config_id, limit=1)
            self.assertEqual((first[0].proposal.config_id, second[0].proposal.config_id), ("a", "b"))
            self.assertEqual(len(self.registry.snapshot().profiles), 2)
            self.registry.revoke("a", expected_version=1, idempotency_key="revoke_a")
            self.register(replace(self.proposal, config_id="c"), "c")
            self.assertEqual(len(self.registry.snapshot().profiles), 2)

    def test_admission_and_lifecycle_gate_refuse_writes_but_receipts_remain_readable(self):
        receipt = self.register()
        before = self.dump()
        with self.health.lifecycle.hold_ingress():
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                self.register(replace(self.proposal, expected_version=1), "update")
            self.assertEqual(self.registry.resolve_register(self.proposal, idempotency_key="original"), receipt)
        self.health.hold("maintenance")
        with self.assertRaisesRegex(AdmissionDenied, "BACKEND_NOT_READY"):
            self.register(replace(self.proposal, expected_version=1), "update")
        self.assertEqual(before, self.dump())
        self.health.release("maintenance")
        self.lease.close()
        with self.assertRaises(StorageError):
            self.register(replace(self.proposal, expected_version=1), "update")
        self.assertEqual(before, self.dump())
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_receipt_shape_corruption_faults_shared_health(self):
        self.register()
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='desktop_profile:register'")
            tx.commit()
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_RECEIPT_CORRUPT"):
            self.registry.resolve_register(self.proposal, idempotency_key="original")
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_profile_bytes_and_missing_head_are_source_corruption(self):
        self.register()
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_desktop_profile_version")
            tx.execute("UPDATE desktop_profile_versions SET profile_hash=?", ("0" * 64,))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_RECORD_CORRUPT"):
            self.registry.snapshot()
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_missing_head_is_not_an_empty_profile_set(self):
        self.register()
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER retained_provider_configuration_head")
            tx.execute("DELETE FROM provider_configuration_heads WHERE config_id=?", (self.proposal.config_id,))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_HEAD_CORRUPT"):
            self.registry.snapshot()
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_HEAD_CORRUPT"):
            self.registry.get(self.proposal.config_id)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_malformed_revocation_cannot_be_filtered_out_before_validation(self):
        self.register()
        with self.db.transaction() as tx:
            tx.execute("UPDATE provider_configuration_heads SET revoked_at='not-a-time' WHERE config_id=?",
                       (self.proposal.config_id,))
            tx.commit()
        before = self.dump()
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_HEAD_CORRUPT"):
            self.register(replace(self.proposal, config_id="new_choice"), "new_choice")
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.health.finish_reconcile(self.health.begin_reconcile())
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_HEAD_CORRUPT"):
            self.registry.snapshot()
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_valid_historical_profile_does_not_silently_adopt_new_preset(self):
        self.register()
        historical = self.registry.get(self.proposal.config_id).profile
        changed = historical.document()
        changed["timeout_seconds"] = 59
        content = canonical_bytes(changed)
        from hashlib import sha256
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_desktop_profile_version")
            tx.execute("UPDATE desktop_profile_versions SET profile_document=?,profile_hash=?",
                       (content.decode(), sha256(content).hexdigest()))
            tx.commit()
        self.assertEqual(self.registry.get(self.proposal.config_id).profile.content, content)
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_PRESET_CHANGED"):
            self.registry.snapshot()
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
