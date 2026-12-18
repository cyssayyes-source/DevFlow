"""Consumed native confirmations and cancellation share real business transactions."""

from datetime import timedelta
import os
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.inputs import InputService
from devflow.runtime.models import ModelGateway
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.run_authorization_service import RunAuthorizationService
from devflow.runtime.runs import _encode, _hash
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from tests.runtime import test_run_creation_intents


@unittest.skipUnless(os.name == "nt", "Uses the original registered Windows backend")
class RunAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = test_run_creation_intents.CreationIntentTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        await self.f.asyncSetUp()
        self.db, self.runs = self.f.f.db, self.f.f.service
        (self.f.f.root / "artifacts").mkdir()
        self.f.f.store = LocalArtifactStore(self.f.f.root / "artifacts", SqliteArtifactRegistry(self.db))
        self.scheduler = RunScheduler(self.db, self.f.health, self.f.lease, worker_id=self.f.owner.worker_id,
            owner=self.f.owner)
        self.cancel = self.cancellation(self.scheduler)
        self.authority = RunAuthorizationService(self.f.intents, self.cancel)
        self.intent = self.f.prepare()
        self.run = self.f.confirm(self.intent)

    def cancellation(self, scheduler):
        def forbidden(*args):
            raise AssertionError("No execution is required for an authorization transaction")
        coordinator = GraphCoordinator(scheduler, forbidden)
        models = ModelGateway(self.db, scheduler, self.f.f.store, forbidden,
            source_check=forbidden, checkpoint_check=forbidden)
        tools = ReadOnlyToolGateway(scheduler, self.runs, self.f.f.metadata, self.f.f.store, bindings=())
        return RunCancellationService(scheduler, self.f.f.store, coordinator=coordinator,
            models=models, tools=tools, projection_policy=ApprovalRedactionPolicy("grant_tests_v1", 1))

    def revoke(self, version=None, key="withdraw", service=None):
        return (service or self.authority).revoke(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="native_document", expected_run_version=version or self.run["version"],
            idempotency_key=key)

    async def test_expiry_only_limits_confirmation_and_native_gate_rejects_unmarked_runs(self):
        self.f.now += timedelta(days=1)
        with self.db.transaction() as tx:
            self.scheduler.authorize_run(tx, self.run["id"], require_native=True)
        identity = self.scheduler.schedule(self.run["id"])
        with self.db.transaction() as tx:
            self.scheduler.admit(tx, identity)
        legacy = self.runs.create_profiled("other_session", self.f.f.request, idempotency_key="legacy",
            profiles=self.f.fixture.profiles)
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "RUN_NATIVE_CONFIRMATION_REQUIRED"):
                self.scheduler.authorize_run(tx, legacy["id"], require_native=True)
            self.scheduler.authorize_run(tx, legacy["id"])

    async def test_queued_revoke_finishes_once_and_original_creation_receipt_is_still_readable(self):
        inputs = InputService(self.scheduler, self.f.f.store)
        inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Keep the original text"}, idempotency_key="input")
        version = self.runs.get(self.run["id"])["version"]
        response = self.revoke(version)
        self.assertEqual(response["status"], "cancelled")
        before = self.f.facts()
        self.assertEqual(self.revoke(version), response)
        self.assertEqual(self.f.resolve(self.intent).run, self.run)
        self.assertEqual(self.f.facts(), before)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_AUTHORIZATION_REVOKED"):
            self.scheduler.schedule(self.run["id"])
        with self.assertRaises(IdempotencyConflict):
            self.revoke(version, key="replacement")
        self.assertEqual(self.f.facts(), before)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM run_input_entries").fetchone()[0], "not_applied")
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT execution_epoch,worker_id FROM runs WHERE id=?",
                (self.run["id"],)).fetchone()[:], (0, None))

    async def test_schedule_winning_first_uses_original_cancel_receipt_and_keeps_claim(self):
        identity = self.scheduler.schedule(self.run["id"])
        version = self.runs.get(self.run["id"])["version"]
        response = self.revoke(version)
        self.assertEqual(response["status"], "cancelling")
        with self.db.transaction() as tx:
            self.cancel._intent(tx, identity, response["command_id"])
            with self.assertRaisesRegex(AdmissionDenied, "RUN_AUTHORIZATION_REVOKED"):
                self.scheduler.admit(tx, identity)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
        self.assertIn(identity, self.cancel.models._stopped)
        self.assertIn(identity, self.cancel.tools._stopped)
        self.assertEqual(self.revoke(version), response)

    async def test_wrong_native_scope_digest_or_run_version_cannot_withdraw(self):
        before = self.f.facts()
        for scope, digest, version, code in (
            ("foreign_document", self.intent.sha256, self.run["version"], "RUN_CREATION_INTENT_MISMATCH"),
            ("native_document", "0" * 64, self.run["version"], "RUN_CREATION_INTENT_MISMATCH"),
            ("native_document", self.intent.sha256, self.run["version"] + 1, "RUN_VERSION_CONFLICT"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(AdmissionDenied, code):
                self.authority.revoke(self.intent.id, digest=digest, confirmation_scope=scope,
                    expected_run_version=version, idempotency_key="withdraw")
            self.assertEqual(self.f.facts(), before)
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_queued_label_with_original_execution_history_cannot_use_terminal_shortcut(self):
        identity = self.scheduler.schedule(self.run["id"])
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='queued' WHERE id=?",
                (identity.run_id,))
            tx.commit()
        before = self.f.facts()
        with self.assertRaisesRegex(AdmissionDenied, "CANCELLATION_EXECUTION_HISTORY_PRESENT"):
            self.revoke(self.runs.get(identity.run_id)["version"])
        self.assertEqual(self.f.facts(), before)
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_revoke_rollback_includes_cancel_receipt_and_never_publishes_half_authority(self):
        self.scheduler.schedule(self.run["id"])
        before = self.f.facts()
        original = SqliteUnitOfWork.execute
        def fail_after(tx, sql, parameters=()):
            result = original(tx, sql, parameters)
            if sql.startswith("INSERT INTO run_authorization_revocations"):
                raise StorageError("AFTER_REVOCATION_WRITE")
            return result
        with patch.object(SqliteUnitOfWork, "execute", new=fail_after):
            with self.assertRaisesRegex(StorageError, "AFTER_REVOCATION_WRITE"):
                self.revoke(self.runs.get(self.run["id"])["version"])
        self.assertEqual(self.f.facts(), before)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")

    async def test_queued_terminal_write_failure_rolls_back_message_and_revocation(self):
        before = self.f.facts()
        original = self.cancel.messages.create
        def fail_after(*args, **kwargs):
            original(*args, **kwargs)
            raise StorageError("AFTER_FORMAL_MESSAGE")
        with patch.object(self.cancel.messages, "create", side_effect=fail_after):
            with self.assertRaisesRegex(StorageError, "AFTER_FORMAL_MESSAGE"):
                self.revoke()
        self.assertEqual(self.f.facts(), before)

    async def test_other_backend_cannot_schedule_grant_but_can_read_exact_withdrawal_receipt(self):
        replacement = BackendOwner(self.db, self.f.lease, self.f.saver, self.f.probe,
            worker_id="new_worker", instance_id="new_backend")
        replacement.register(now=self.f.now)
        scheduler = RunScheduler(self.db, self.f.health, self.f.lease, worker_id=replacement.worker_id, owner=replacement)
        before = self.f.facts()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_AUTHORIZATION_OWNER_CHANGED"):
            scheduler.schedule(self.run["id"])
        self.assertEqual(self.f.facts(), before)
        original = self.revoke()
        service = RunAuthorizationService(self.f.service(owner=replacement), self.cancellation(scheduler))
        before = self.f.facts()
        with patch.object(service.cancellation, "signal_stop", side_effect=AssertionError("No new owner stop proof")):
            self.assertEqual(self.revoke(service=service), original)
        self.assertEqual(self.f.facts(), before)

    async def test_reverse_intent_binding_prevents_erasing_native_markers(self):
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_configuration")
            row = tx.execute("SELECT config_snapshot FROM run_configurations WHERE run_id=?", (self.run["id"],)).fetchone()
            configuration = loads(row[0])
            del configuration["creation_intent_id"]
            del configuration["creation_intent_hash"]
            encoded = _encode(configuration)
            tx.execute("UPDATE run_configurations SET config_snapshot=?,config_hash=? WHERE run_id=?",
                (encoded, _hash(encoded), self.run["id"]))
            tx.commit()
        before = self.f.facts()
        with self.assertRaisesRegex(StorageError, "RUN_AUTHORIZATION_BINDING_CORRUPT"):
            self.scheduler.schedule(self.run["id"])
        self.assertEqual(self.f.facts(), before)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")

    async def test_malformed_original_cancel_receipt_faults_shared_health(self):
        identity = self.scheduler.schedule(self.run["id"])
        version = self.runs.get(self.run["id"])["version"]
        response = self.revoke(version)
        for content in ("[]", "null", '{"identity":[]}'):
            with self.subTest(content=content):
                with self.db.transaction() as tx:
                    tx.execute("UPDATE command_receipts SET response_body=? WHERE scope=? AND idempotency_key=?",
                        (content, "cancel:" + identity.run_id, response["command_id"]))
                    tx.commit()
                before = self.f.facts()
                with self.assertRaisesRegex(StorageError, "RUN_AUTHORIZATION_RECEIPT_CORRUPT"):
                    self.revoke(version)
                self.assertEqual(self.f.facts(), before)
                self.assertEqual(self.f.health.snapshot().status, "storage_fault")
                self.assertTrue(self.cancel.coordinator._closed)
                self.assertTrue(self.cancel.models._closed)

    async def test_nonobject_revocation_response_is_storage_fault_even_with_matching_hash(self):
        self.revoke()
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_authorization_revocation")
            tx.execute("UPDATE run_authorization_revocations SET response='[]',response_hash=?", (_hash("[]"),))
            tx.commit()
        before = self.f.facts()
        with self.assertRaisesRegex(StorageError, "RUN_AUTHORIZATION_RECEIPT_CORRUPT"):
            self.revoke()
        self.assertEqual(self.f.facts(), before)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
