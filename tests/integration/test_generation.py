"""Native generation uses actual creation receipts, scoped memory and original owners."""

import asyncio
from hashlib import sha256
import os
import sqlite3
import threading
import unittest
from unittest.mock import patch

from contracts.desktop_v1 import desktop_to_json
from contracts.validation import loads
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.api.desktop import DesktopSession, DrainFacts
from devflow.api.generation import CAPABILITY
from tests.support.conversations import conversation_service
from devflow.infrastructure.sqlite.database import request_digest
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.runtime.generation import GenerationService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import SecretValue
from devflow.application.common.errors import StorageError
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.runtime.run_credentials import RunCredentialStore
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.runtime.runs import _encode
from tests.api.test_desktop import VERSIONS, startup
from tests.integration.test_execution_shutdown import _Fixture


class GenerationFixture:
    async def setup_generation(self):
        self.f = _Fixture(self)
        await self.f.asyncSetUp()
        f = self.f
        session = conversation_service(f.db).create_session(workspace_id=f.run["workspace_id"], title="Native generation")
        config = f.runs.configuration(f.run["id"])
        self.intents = RunCreationIntentService(f.runs, TrustedRunProfiles((f.profiled,)), f.backend)
        self.credentials = RunCredentialStore(f.scheduler, self.intents,
            configurations=SqliteProviderConfigurations(f.scheduler.database))
        self.owner = f.build(secret_reader=None, credential_store=self.credentials)
        self.shutdown = ExecutionShutdown(self.owner)

        async def stop_local():
            self.assertTrue(await self.owner.stop_and_drain())
            return DrainFacts(True, True, True, True, True, True, True)

        self.lifecycle = DesktopLifecycle(f.db, f.health, f.lease, stop_local,
            instance_id=f.backend.instance_id, execution=self.shutdown)
        self.lifecycle.reconcile()
        self.session = DesktopSession(f.health, self.lifecycle, versions=VERSIONS, capabilities=(CAPABILITY,))
        self.service = GenerationService(self.owner, self.intents, self.shutdown, instance_id=self.session._instance_id)
        self.request = {"instance_id": self.session._instance_id, "session_id": session["id"],
            "idempotency_key": "native-create", "confirmation_scope": "original_document",
            "request": {"text": "Explain the original requirement", "execution_mode": "controlled_local",
                        "model": config["model"], "budget": config["budget"]}}
        self.secret_marker = "generation-private-test-marker"

    async def prepare(self):
        return await self.service.prepare(self.request)

    async def confirm(self, reference):
        return await self.service.confirm(reference, confirmation_id="confirmation_original",
            secret=SecretValue(self.secret_marker))

    async def eventually(self, predicate):
        async with asyncio.timeout(30):
            while not predicate():
                await asyncio.sleep(0.01)

    def assert_no_secret(self):
        forbidden = (self.secret_marker.encode(), sha256(self.secret_marker.encode()).hexdigest().encode())
        for value in forbidden:
            self.assertNotIn(value, str(self.f.durable()).encode())
            for path in (self.f.root / "artifacts").rglob("*"):
                if path.is_file():
                    self.assertNotIn(value, path.read_bytes())


@unittest.skipUnless(os.name == "nt", "Uses original Windows owner and actual SQLite stores")
class GenerationTests(GenerationFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await self.setup_generation()

    async def test_prepare_replay_and_start_failure_preserve_only_original_receipt(self):
        prepared = await self.prepare()
        self.assertNotEqual(prepared["intent"]["instance_id"], prepared["instance_id"])
        before = self.f.durable()
        second = await self.prepare()
        self.assertEqual(before, self.f.durable())
        self.assertEqual(prepared["intent"], second["intent"])
        self.assertEqual(second["status"]["worker_state"], "not_received")
        self.assertEqual(prepared["provider_binding"]["endpoint"], self.f.binding.endpoint)
        with patch.object(self.owner, "start_confirmed", side_effect=AdmissionDenied("EXECUTION_PROFILE_UNSUPPORTED")):
            result = await self.confirm(prepared["intent"])
        self.assertEqual((result["state"], result["worker_state"], result["execution"]), ("consumed", "finished", "failed"))
        self.assertEqual((result["run"]["status"], result["credential_state"]), ("queued", "installed"))
        self.assertEqual(self.owner._handles, {})
        before = self.f.durable()
        with self.assertRaisesRegex(AdmissionDenied, "GENERATION_ALREADY_RECEIVED"):
            await self.confirm(prepared["intent"])
        replacement = GenerationService(self.owner, self.intents, self.shutdown, instance_id="new_connection")
        old = replacement.resolve(prepared["intent"])
        self.assertEqual(old["run"], result["run"])
        self.assertEqual((old["worker_state"], old["execution"]), ("unavailable", "unavailable"))
        with self.assertRaisesRegex(AdmissionDenied, "GENERATION_ALREADY_RECEIVED"):
            await replacement.confirm(prepared["intent"], confirmation_id="different_confirmation",
                secret=SecretValue("replacement-secret"))
        self.assertEqual(before, self.f.durable())
        self.assertEqual(self.f.health.snapshot().status, "healthy")
        self.assert_no_secret()

    async def test_lost_reply_keeps_original_confirmation_and_actual_sdk_cleanup(self):
        prepared = await self.prepare()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.intents.confirm

        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(20):
                raise AssertionError("Original confirmation worker was not released")
            return original(*args, **kwargs)

        with patch.object(self.intents, "confirm", side_effect=blocked):
            caller = asyncio.create_task(self.confirm(prepared["intent"]))
            await self.eventually(entered.is_set)
            caller.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await caller
            status = self.service.resolve(prepared["intent"])
            self.assertEqual((status["state"], status["worker_state"], status["operation_pending"]), ("prepared", "running", True))
            with self.assertRaisesRegex(AdmissionDenied, "GENERATION_OPERATION_PENDING"):
                await self.confirm(prepared["intent"])
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_EXECUTION_OWNER_BUSY"):
                self.owner.capture_idle()
            release.set()
            await self.eventually(lambda: not self.owner._control_tasks)
        result = self.service.resolve(prepared["intent"])
        self.assertEqual((result["state"], result["execution"], result["worker_state"]), ("consumed", "started", "finished"))
        self.f.run = result["run"]
        await asyncio.wait_for(self.f.entered.wait(), 90)
        self.assertEqual(self.f.http_requests[0].headers["authorization"], "Bearer " + self.secret_marker)
        self.assertFalse(await self.shutdown.stop("native-exit", timeout=0.02))
        await asyncio.wait_for(self.f.transports[0].closing.wait(), 10)
        self.assertEqual(self.credentials.state(result["run"]["id"]), "blocked")
        self.f.transports[0].release_close.set()
        self.assertTrue(await asyncio.wait_for(self.shutdown.finish("native-exit"), 45))
        self.assertEqual(self.service.resolve(prepared["intent"])["run"], result["run"])
        self.assertEqual(self.f.runs.get(result["run"]["id"])["status"], "cancelled")
        self.assertEqual((len(self.f.http_requests), self.f.transports[0].close_count, self.f.credential_reads), (1, 1, []))
        self.assert_no_secret()

    async def test_cancelled_original_worker_joins_thread_and_never_reinstalls(self):
        prepared = await self.prepare()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.intents.confirm

        def committed(*args, **kwargs):
            result = original(*args, **kwargs)
            entered.set()
            if not release.wait(20):
                raise AssertionError("Original confirmation worker was not released")
            return result

        with patch.object(self.intents, "confirm", side_effect=committed):
            caller = asyncio.create_task(self.confirm(prepared["intent"]))
            await self.eventually(entered.is_set)
            owned, = self.owner._control_tasks
            owned.cancel()
            await asyncio.sleep(0)
            owned.cancel()
            self.assertFalse(owned.done())
            self.assertEqual(self.service.resolve(prepared["intent"])["state"], "consumed")
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await caller
        status = self.service.resolve(prepared["intent"])
        self.assertEqual((status["credential_state"], status["execution"], status["error_code"]),
                         ("absent", "not_started", "GENERATION_OPERATION_INTERRUPTED"))
        self.assertEqual(self.owner._handles, {})
        before = self.f.durable()
        with self.assertRaisesRegex(AdmissionDenied, "GENERATION_ALREADY_RECEIVED"):
            await self.confirm(prepared["intent"])
        self.assertEqual(before, self.f.durable())
        self.assertEqual(self.f.http_requests, [])

    async def test_revoke_unused_and_consumed_uses_current_version_not_historical_receipt(self):
        prepared = await self.prepare()
        result = await self.service.revoke(prepared["intent"], expected_run_version=None, idempotency_key="unused-revoke")
        self.assertEqual((result["state"], result["authorization"], result["run"]), ("revoked", "revoked", None))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREATION_INTENT_REVOKED"):
            await self.confirm(prepared["intent"])
        self.request["idempotency_key"] = "second-native"
        prepared = await self.prepare()
        with patch.object(self.owner, "start_confirmed", side_effect=AdmissionDenied("EXECUTION_OWNER_CAPACITY")):
            consumed = await self.confirm(prepared["intent"])
        with self.assertRaisesRegex(AdmissionDenied, "RUN_VERSION_REQUIRED"):
            await self.service.revoke(prepared["intent"], expected_run_version=None, idempotency_key="consumed-revoke")
        result = await self.service.revoke(prepared["intent"], expected_run_version=consumed["run"]["version"],
                                           idempotency_key="consumed-revoke")
        self.assertEqual(result["authorization"], "revoked")
        self.assertEqual(result["run"], consumed["run"])
        self.assertEqual(self.f.runs.get(result["run"]["id"])["status"], "cancelled")
        self.assertEqual(self.f.http_requests, [])

    async def test_shutdown_keeps_committed_worker_until_return_and_forbids_install(self):
        prepared = await self.prepare()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.intents.confirm

        def committed(*args, **kwargs):
            result = original(*args, **kwargs)
            entered.set()
            if not release.wait(20):
                raise AssertionError("Original confirmation worker was not released")
            return result

        with patch.object(self.intents, "confirm", side_effect=committed):
            caller = asyncio.create_task(self.confirm(prepared["intent"]))
            await self.eventually(entered.is_set)
            self.assertFalse(await self.shutdown.stop("confirm-exit", timeout=0.02))
            self.assertTrue(self.owner._control_tasks)
            self.f.saver._require_open()
            self.f.lease.require_held()
            caller.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await caller
            release.set()
            self.assertTrue(await asyncio.wait_for(self.shutdown.finish("confirm-exit"), 15))
        status = self.service.resolve(prepared["intent"])
        self.assertEqual((status["state"], status["run"]["status"], status["credential_state"], status["execution"]),
                         ("consumed", "queued", "absent", "not_started"))
        self.assertEqual(self.f.runs.get(status["run"]["id"])["status"], "cancelled")
        self.assertEqual((self.owner._handles, self.owner._control_tasks, self.f.http_requests), ({}, set(), []))
        self.assert_no_secret()

    async def test_corrupt_original_receipt_and_source_sql_fault_close_shared_owner(self):
        prepared = await self.prepare()
        with patch.object(self.owner, "start_confirmed", side_effect=AdmissionDenied("EXECUTION_OWNER_CAPACITY")):
            await self.confirm(prepared["intent"])
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=?",
                       ("generation_confirm:" + prepared["intent"]["intent_id"],))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "GENERATION_RECEIPT_CORRUPT"):
            self.service.resolve(prepared["intent"])
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.owner._closed)
        self.assertEqual(self.f.http_requests, [])

    async def test_rebuilt_service_rejects_conflicting_persistent_confirmation(self):
        prepared = await self.prepare()
        with patch.object(self.owner, "start_confirmed", side_effect=AdmissionDenied("EXECUTION_OWNER_CAPACITY")):
            await self.confirm(prepared["intent"])
        with self.f.db.transaction() as tx:
            scope = "generation_confirm:" + prepared["intent"]["intent_id"]
            receipt = tx.execute("SELECT response_body FROM command_receipts WHERE scope=?", (scope,)).fetchone()
            body = loads(receipt["response_body"]) | {"confirmation_id": "changed_confirmation"}
            request = {"intent": prepared["intent"], "confirmation_id": "changed_confirmation"}
            tx.execute("UPDATE command_receipts SET response_body=?,request_hash=? WHERE scope=?",
                       (_encode(body), request_digest(request), scope))
            tx.commit()
        replacement = GenerationService(self.owner, self.intents, self.shutdown, instance_id="replacement_connection")
        with self.assertRaisesRegex(StorageError, "GENERATION_RECEIPT_CORRUPT"):
            replacement.resolve(prepared["intent"])
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.owner._closed)
        self.assertEqual(self.f.http_requests, [])


if __name__ == "__main__":
    unittest.main()
