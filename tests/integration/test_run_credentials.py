"""Original AgentExecutionOwner uses and retires one native-confirmed credential."""

import asyncio
import os
import unittest
from unittest.mock import patch

from tests.support.conversations import conversation_service
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import SecretValue
from devflow.application.common.errors import StorageError
from devflow.runtime.run_authorization_service import RunAuthorizationService
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.runtime.run_credentials import RunCredentialStore
from devflow.application.runs.profiles import TrustedRunProfiles
from tests.integration import test_execution_owner


@unittest.skipUnless(os.name == "nt", "Uses actual Windows backend identity and retained execution")
class RunCredentialExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = test_execution_owner.ExecutionOwnerTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        await self.f.asyncSetUp()
        f = self.f
        session = conversation_service(f.db).create_session(workspace_id=f.run["workspace_id"], title="Native")
        config = f.runs.configuration(f.run["id"])
        request = {"text": "Explain the original requirement", "execution_mode": "controlled_local",
                   "model": config["model"], "budget": config["budget"]}
        self.intents = RunCreationIntentService(f.runs, TrustedRunProfiles((f.profiled,)), f.backend)
        self.intent = self.intents.prepare(session["id"], request, idempotency_key="create-native",
                                           confirmation_scope="original_document")
        f.run = self.intents.confirm(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="original_document", confirmation_id="original_confirmation")
        self.credentials = RunCredentialStore(f.scheduler, self.intents,
            configurations=SqliteProviderConfigurations(f.scheduler.database))
        self.owner = f.build(secret_reader=None, credential_store=self.credentials)

    def install(self):
        return self.credentials.install(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="original_document", confirmation_id="original_confirmation",
            secret=SecretValue("scoped-native-secret"))

    async def test_missing_memory_cannot_schedule_and_confirm_receipt_does_not_start(self):
        f, owner = self.f, self.owner
        before = f.durable()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_UNAVAILABLE"):
            owner.start_confirmed(f.run["id"])
        self.assertEqual(f.durable(), before)
        self.assertEqual(owner._handles, {})
        self.install()
        installed = f.durable()
        with patch.object(owner, "start_confirmed", side_effect=AssertionError("No implicit start")):
            self.assertEqual(self.intents.resolve(self.intent.id, digest=self.intent.sha256,
                confirmation_scope="original_document").run, f.run)
            self.assertEqual(self.intents.confirm(self.intent.id, digest=self.intent.sha256,
                confirmation_scope="original_document", confirmation_id="original_confirmation"), f.run)
        self.assertEqual(f.durable(), installed)
        self.assertTrue(await owner.stop_and_drain())
        self.assertEqual(self.credentials.state(f.run["id"]), "unavailable")
        self.assertEqual(self.credentials._entries, {})
        self.assertEqual((f.http_requests, f.credential_reads), ([], []))

    async def test_actual_sdk_cleanup_keeps_blocked_slot_until_original_drain(self):
        f, owner = self.f, self.owner
        self.install()
        driver = owner.start_confirmed(f.run["id"])
        await asyncio.wait_for(f.entered.wait(), 90)
        self.assertEqual(f.http_requests[0].headers["authorization"], "Bearer scoped-native-secret")
        self.assertEqual(f.credential_reads, [])
        shutdown = ExecutionShutdown(owner)
        self.assertFalse(await shutdown.stop("close-native", timeout=0.03))
        await asyncio.wait_for(f.transports[0].closing.wait(), 10)
        self.assertEqual(self.credentials.state(f.run["id"]), "blocked")
        self.assertIn(f.run["id"], self.credentials._entries)
        self.assertEqual(len(f.rows("workspace_claims")), 1)
        waiter = asyncio.create_task(shutdown.stop("close-native", timeout=5))
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertIn(f.run["id"], self.credentials._entries)
        f.transports[0].release_close.set()
        self.assertTrue(await asyncio.wait_for(shutdown.finish("close-native"), 40))
        self.assertEqual((await driver.wait()).status, "stopped")
        self.assertEqual(f.runs.get(f.run["id"])["status"], "cancelled")
        self.assertEqual(self.credentials.state(f.run["id"]), "unavailable")
        self.assertEqual(self.credentials._entries, {})
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertEqual((len(f.http_requests), f.transports[0].close_count), (1, 1))
        self.assertNotIn("scoped-native-secret", str(f.durable()))
        for artifact in (f.root / "artifacts").rglob("*"):
            if artifact.is_file():
                self.assertNotIn(b"scoped-native-secret", artifact.read_bytes())
        before = f.durable()
        self.assertEqual(self.intents.resolve(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="original_document").run, f.run)
        self.assertEqual(before, f.durable())

    async def test_queued_revocation_retains_receipt_and_denies_start(self):
        f, owner = self.f, self.owner
        self.install()
        shutdown = ExecutionShutdown(owner)
        authority = RunAuthorizationService(self.intents, shutdown.cancellation)
        response = authority.revoke(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="original_document", expected_run_version=f.run["version"],
            idempotency_key="native-withdraw")
        self.assertEqual(response["status"], "cancelled")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_AUTHORIZATION_REVOKED"):
            owner.start_confirmed(f.run["id"])
        before = f.durable()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_AUTHORIZATION_REVOKED"):
            self.credentials.require_available(f.run["id"])
        self.assertEqual(before, f.durable())
        self.assertEqual(owner._handles, {})
        self.assertEqual((f.http_requests, f.credential_reads), ([], []))
        self.assertTrue(await owner.stop_and_drain())
        self.assertEqual(self.credentials.state(f.run["id"]), "unavailable")

    async def test_start_rejects_corrupt_current_configuration_as_shared_storage_fault(self):
        self.install()
        f = self.f
        with f.db.transaction() as tx:
            tx.execute("INSERT INTO provider_configurations SELECT config_id,2,provider_id,api_profile,"
                "'file://invalid',credential_ref,purpose,trusted_local_development,created_at "
                "FROM provider_configurations WHERE config_id='provider' AND config_version=1")
            tx.execute("UPDATE provider_configuration_heads SET config_version=2 WHERE config_id='provider'")
            tx.commit()
        with self.assertRaisesRegex(StorageError, "EXECUTION_CONFIGURATION_CORRUPT"):
            self.owner.start_confirmed(f.run["id"])
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.owner._closed)
        self.assertEqual(self.owner._handles, {})
        self.assertEqual(self.credentials.state(f.run["id"]), "blocked")
        self.assertEqual((f.http_requests, f.credential_reads), ([], []))


if __name__ == "__main__":
    unittest.main()
