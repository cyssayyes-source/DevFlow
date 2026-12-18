"""Real transactions bind one native-confirmed intent to one queued Run."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.workspaces.models import FileIdentity
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.runtime.runs import RunCreationError
from devflow.workspaces.models import WorkspaceRoot
from tests.runtime import test_profiled_runs


@unittest.skipUnless(os.name == "nt", "Uses the real registered Windows backend root")
class CreationIntentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.fixture = test_profiled_runs.ProfiledRunTests()
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.f = self.fixture.f
        self.health = self.fixture.health
        self.lease = DataDirectoryLease(self.f.root).__enter__()
        self.addCleanup(self.lease.close)
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.f.root / "checkpoints.sqlite3"))
        self.probe = WindowsBackendProcessProbe()
        self.addCleanup(self.probe.close)
        self.owner = BackendOwner(self.f.db, self.lease, self.saver, self.probe,
            worker_id="intent_worker", instance_id="intent_backend")
        self.now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        self.owner.register(now=self.now)
        self.intents = self.service()

    def service(self, *, profiles=None, owner=None):
        return RunCreationIntentService(self.f.service,
            self.fixture.profiles if profiles is None else profiles, owner or self.owner, clock=lambda: self.now)

    def prepare(self, key="original", **kwargs):
        return self.intents.prepare("session", self.f.request, idempotency_key=key,
            confirmation_scope="native_document", **kwargs)

    def confirm(self, intent, service=None, **kwargs):
        return (service or self.intents).confirm(intent.id, digest=intent.sha256,
            confirmation_scope="native_document", confirmation_id=kwargs.get("confirmation_id", "native_confirmation"))

    def resolve(self, intent, service=None):
        return (service or self.intents).resolve(intent.id, digest=intent.sha256, confirmation_scope="native_document")

    def facts(self):
        with self.f.db.snapshot() as connection:
            return tuple(connection.iterdump())

    def assert_no_execution(self):
        for table in ("workspace_claims", "graph_segments", "model_steps", "model_attempts", "tool_calls"):
            self.assertEqual(self.f.count(table), 0, table)

    async def test_confirmation_is_atomic_and_survives_lost_reply_and_service_rebuild(self):
        self.f.source()
        self.f.request["source_message_ids"] = ["source"]
        intent = self.prepare()
        self.assertEqual(self.f.count("runs"), 0)
        document = intent.document()
        self.assertEqual(document["sources"][0]["version"], 1)
        self.assertEqual(document["configuration"]["runtime_profile_hash"], self.fixture.profile.sha256)
        self.assertEqual(self.prepare(), intent)
        self.now += timedelta(seconds=10)
        self.assertEqual(self.prepare(ttl_seconds=1), intent)
        created = self.confirm(intent)
        before = self.facts()
        self.now += timedelta(days=1)
        self.f.configurations.revoke("provider", expected_version=1)
        after_revoke = self.facts()
        rebuilt = self.service(profiles=TrustedRunProfiles(()))
        with patch.object(self.f.service, "_observe_root", side_effect=AssertionError("No new native observation")):
            self.assertEqual(self.confirm(intent, rebuilt), created)
            self.assertEqual(self.resolve(intent, rebuilt).run, created)
        self.assertEqual(after_revoke, self.facts())
        self.assertNotEqual(before, after_revoke)
        self.assertEqual(self.f.count("runs"), 1)
        self.assertEqual(self.f.count("command_receipts"), 1)
        self.assertEqual(self.f.service.configuration(created["id"])["creation_intent_hash"], intent.sha256)
        self.assert_no_execution()

    async def test_key_claim_blocks_legacy_creation_and_cannot_adopt_prior_receipt(self):
        intent = self.prepare()
        before = self.facts()
        for create in (
            lambda: self.f.service.create("session", self.f.request, idempotency_key="original"),
            lambda: self.f.service.create_profiled("session", self.f.request, idempotency_key="original",
                profiles=self.fixture.profiles),
        ):
            with self.assertRaisesRegex(RunCreationError, "RUN_CREATION_INTENT_REQUIRED"):
                create()
        with self.assertRaises(IdempotencyConflict):
            self.intents.prepare("session", self.f.request | {"text": "changed"}, idempotency_key="original",
                confirmation_scope="native_document")
        self.assertEqual(before, self.facts())
        self.assertEqual(self.resolve(intent).status, "prepared")
        self.fixture.create()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_RECEIPT_CONFLICT"):
            self.prepare(key="profiled")
        self.assertEqual(self.f.count("run_creation_intents"), 1)

    async def test_exact_expiry_revoke_and_wrong_scope_never_create(self):
        intent = self.prepare(ttl_seconds=1)
        before = self.facts()
        for scope, digest in (("foreign_document", intent.sha256), ("native_document", "0" * 64)):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_MISMATCH"):
                self.intents.confirm(intent.id, digest=digest, confirmation_scope=scope, confirmation_id="confirm")
        self.now += timedelta(seconds=1)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_EXPIRED"):
            self.confirm(intent)
        self.assertEqual(before, self.facts())
        self.assertEqual(self.resolve(intent).status, "prepared")
        revoked = self.intents.revoke(intent.id, digest=intent.sha256, confirmation_scope="native_document")
        self.assertEqual(revoked.status, "revoked")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_REVOKED"):
            self.confirm(intent)
        before = self.facts()
        self.assertEqual(self.intents.revoke(intent.id, digest=intent.sha256,
            confirmation_scope="native_document"), revoked)
        self.assertEqual(before, self.facts())
        self.assert_no_execution()

    async def test_native_root_provider_and_source_eligibility_are_rechecked(self):
        self.f.source()
        self.f.request["source_message_ids"] = ["source"]
        intent = self.prepare()
        with patch.object(self.f.service, "_observe_root", return_value=WorkspaceRoot("C:/project", FileIdentity(99, 99))):
            with self.assertRaisesRegex(RunCreationError, "WORKSPACE_IDENTITY_CHANGED"):
                self.confirm(intent)
        with self.f.db.transaction() as tx:
            tx.execute("DELETE FROM messages WHERE id='source'")
            tx.commit()
        with self.assertRaisesRegex(RunCreationError, "SOURCE_MESSAGE_NOT_ELIGIBLE"):
            self.confirm(intent)
        self.f.configurations.register(replace(self.f.binding, config_version=2), expected_version=1)
        with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_REVOKED"):
            self.confirm(intent)
        self.assertEqual(self.f.count("runs"), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_source_version_change_is_not_silently_reselected(self):
        self.f.source()
        self.f.request["source_message_ids"] = ["source"]
        intent = self.prepare()
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE messages SET version=version+1 WHERE id='source'")
            tx.commit()
        before = self.facts()
        with self.assertRaisesRegex(RunCreationError, "RUN_CREATION_SOURCES_CHANGED"):
            self.confirm(intent)
        self.assertEqual(before, self.facts())

    async def test_each_creation_write_failure_rolls_back_consumption_and_all_run_facts(self):
        intent = self.prepare()
        baseline = self.facts()
        original = SqliteUnitOfWork.execute
        for marker in ("INSERT INTO messages", "INSERT INTO command_receipts", "UPDATE run_creation_intents SET status='consumed'"):
            def fail_after(tx, sql, parameters=(), *, marker=marker):
                value = original(tx, sql, parameters)
                if marker in sql:
                    raise StorageError("injected_after_write")
                return value
            with self.subTest(marker=marker), patch.object(SqliteUnitOfWork, "execute", new=fail_after):
                with self.assertRaisesRegex(StorageError, "injected_after_write"):
                    self.confirm(intent)
            self.assertEqual(self.facts(), baseline)
            self.assertEqual(self.health.snapshot().status, "storage_fault")
            self.health.finish_reconcile(self.health.begin_reconcile())
        self.confirm(intent)
        self.assertEqual(self.f.count("runs"), 1)

    async def test_concurrent_confirmation_and_revocation_use_one_transaction_order(self):
        intent = self.prepare()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.confirm, intent) for _ in range(2)]
            values = [future.result(15) for future in futures]
        self.assertEqual(values[0], values[1])
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_ALREADY_CONSUMED"):
            self.intents.revoke(intent.id, digest=intent.sha256, confirmation_scope="native_document")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_CONFIRMATION_MISMATCH"):
            self.confirm(intent, confirmation_id="different")
        self.assertEqual(self.f.count("runs"), 1)
        self.assertEqual(self.f.count("command_receipts"), 1)
        self.assert_no_execution()

    async def test_new_backend_can_only_resolve_old_intent_and_cannot_refresh_authority(self):
        intent = self.prepare()
        replacement = BackendOwner(self.f.db, self.lease, self.saver, self.probe,
            worker_id="next_worker", instance_id="next_backend")
        replacement.register(now=self.now)
        service = self.service(owner=replacement)
        before = self.facts()
        self.assertEqual(self.resolve(intent, service).status, "prepared")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_OWNER_CHANGED"):
            self.confirm(intent, service)
        self.assertEqual(before, self.facts())
        self.confirm(intent)
        self.assertEqual(self.resolve(intent, service).status, "consumed")

    async def test_missing_receipt_is_integrity_fault_and_read_never_repairs_it(self):
        intent = self.prepare()
        self.confirm(intent)
        with self.f.db.transaction() as tx:
            tx.execute("DELETE FROM command_receipts WHERE scope='create_run:session'")
            tx.commit()
        before = self.facts()
        with self.assertRaisesRegex(StorageError, "RUN_CREATION_RECEIPT_CORRUPT"):
            self.resolve(intent)
        self.assertEqual(before, self.facts())
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    async def test_maintenance_and_real_sql_fault_keep_unconsumed_intent(self):
        intent = self.prepare()
        with self.health.lifecycle.hold_ingress():
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                self.confirm(intent)
        original = self.f.service.recheck
        def broken(tx, *args):
            original(tx, *args)
            tx.execute("SELECT * FROM missing_creation_intent_source").fetchall()
        with patch.object(self.f.service, "recheck", side_effect=broken):
            with self.assertRaises(sqlite3.OperationalError):
                self.confirm(intent)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.f.count("runs"), 0)

    async def test_revoke_racing_confirmation_wins_before_final_creation_transaction(self):
        intent = self.prepare()
        original = self.f.service.prepare_profiled
        def revoke_after_preflight(*args, **kwargs):
            prepared = original(*args, **kwargs)
            self.intents.revoke(intent.id, digest=intent.sha256, confirmation_scope="native_document")
            return prepared
        with patch.object(self.f.service, "prepare_profiled", side_effect=revoke_after_preflight):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_REVOKED"):
                self.confirm(intent)
        self.assertEqual(self.resolve(intent).status, "revoked")
        self.assertEqual(self.f.count("runs"), 0)
        self.assertEqual(self.f.count("command_receipts"), 0)

    async def test_expiry_during_creation_rolls_back_all_new_facts(self):
        intent = self.prepare(ttl_seconds=1)
        before = self.facts()
        original = self.f.service._messages.create
        def expire_after_message(*args, **kwargs):
            message = original(*args, **kwargs)
            self.now += timedelta(seconds=1)
            return message
        with patch.object(self.f.service._messages, "create", side_effect=expire_after_message):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_EXPIRED"):
                self.confirm(intent)
        self.assertEqual(before, self.facts())
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_confirmation_cannot_be_reused_for_another_intent(self):
        first = self.prepare()
        second = self.intents.prepare("other_session", self.f.request, idempotency_key="second",
            confirmation_scope="native_document")
        self.confirm(first)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_CONFIRMATION_REUSED"):
            self.confirm(second)
        self.assertEqual(self.resolve(second).status, "prepared")
        self.assertEqual(self.f.count("runs"), 1)

    async def test_tool_availability_revision_after_confirmation_preflight_refuses_creation(self):
        intent = self.prepare()
        original = self.f.service.prepare_profiled
        def revoke_after_preflight(*args, **kwargs):
            prepared = original(*args, **kwargs)
            with self.f.db.transaction() as tx:
                self.f.metadata.set_availability(tx, self.f.tool, expected_revision=2, status="disabled",
                    evidence_ref=self.f.evidence, occurred_at=self.now.isoformat())
                tx.commit()
            return prepared
        with patch.object(self.f.service, "prepare_profiled", side_effect=revoke_after_preflight):
            with self.assertRaisesRegex(RunCreationError, "TOOL_AVAILABILITY_CHANGED"):
                self.confirm(intent)
        self.assertEqual(self.f.count("runs"), 0)

    async def test_missing_original_backend_file_broadcasts_storage_fault_before_return(self):
        intent = self.prepare()
        original = Path.lstat
        def missing_checkpoint(path, *args, **kwargs):
            if path == self.f.root / "checkpoints.sqlite3":
                return original(self.f.root / "missing-original-checkpoint", *args, **kwargs)
            return original(path, *args, **kwargs)
        for action in (lambda: self.confirm(intent), lambda: self.prepare(key="another"),
                       lambda: self.intents.revoke(intent.id, digest=intent.sha256, confirmation_scope="native_document")):
            with patch.object(Path, "lstat", new=missing_checkpoint):
                with self.assertRaisesRegex(StorageError, "RUN_CREATION_OWNER_STORAGE_UNAVAILABLE") as caught:
                    action()
            self.assertIsInstance(caught.exception.__cause__, FileNotFoundError)
            self.assertEqual(self.health.snapshot().status, "storage_fault")
            self.assertEqual(self.resolve(intent).status, "prepared")
            self.health.finish_reconcile(self.health.begin_reconcile())
        self.assertEqual(self.f.count("runs"), 0)

    async def test_corrupt_persisted_document_is_storage_fault_not_request_refusal(self):
        intent = self.prepare()
        with self.f.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_creation_intent")
            tx.execute("UPDATE run_creation_intents SET document=? WHERE id=?",
                ('{"corruption":"' + "x" * (8 * 1024 * 1024) + '"}', intent.id))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "RUN_CREATION_INTENT_CORRUPT"):
            self.resolve(intent)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.f.count("runs"), 0)


if __name__ == "__main__":
    unittest.main()
