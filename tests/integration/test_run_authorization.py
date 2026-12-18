"""Native-confirmed Runs use the original send, physical claim and retirement fences."""

import asyncio
from dataclasses import asdict
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from tests.support.conversations import conversation_service
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.model_dispatch import _OwnedProvider
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.run_authorization_service import RunAuthorizationService
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.executor import ToolExecutor
from devflow.tools.readonly import ReadOnlyTools
from tests.support.workspace_registration import workspace_registration_service
from tests.integration import test_execution_owner


@unittest.skipUnless(os.name == "nt", "Uses the real Windows owner and native read adapter")
class AuthorizationExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = test_execution_owner.ExecutionOwnerTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        await self.f.asyncSetUp()
        f = self.f
        external = tempfile.TemporaryDirectory()
        self.addCleanup(external.cleanup)
        self.repo = Path(external.name)
        (self.repo / "note.txt").write_text("original native bytes", encoding="utf-8")
        workspace = workspace_registration_service(f.db, observe_root=f.runs._observe_root).create(name="external", root=str(self.repo))
        session = conversation_service(f.db).create_session(workspace_id=workspace["id"], title="Confirmed")["id"]
        config = f.runs.configuration(f.run["id"])
        request = {"text": "Explain the original requirement", "execution_mode": "controlled_local",
                   "model": config["model"], "budget": config["budget"]}
        self.legacy = f.run
        self.intents = RunCreationIntentService(f.runs, TrustedRunProfiles((f.profiled,)), f.backend)
        self.intent = self.intents.prepare(session, request, idempotency_key="confirmed", confirmation_scope="native_document")
        f.run = self.intents.confirm(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="native_document", confirmation_id="native_confirmation")
        self.owner = f.build()
        self.cancel = RunCancellationService(f.scheduler, f.store, coordinator=self.owner.coordinator,
            models=self.owner.models, tools=self.owner.tools,
            projection_policy=ApprovalRedactionPolicy("native_grant_test_v1", 1))
        self.authority = RunAuthorizationService(self.intents, self.cancel)

    def revoke(self):
        f = self.f
        self.revoke_version = f.runs.get(f.run["id"])["version"]
        return self.authority.revoke(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="native_document", expected_run_version=self.revoke_version, idempotency_key="withdraw")

    async def test_native_start_refuses_legacy_and_reserved_model_cannot_pass_final_send(self):
        f, owner = self.f, self.owner
        with self.assertRaisesRegex(AdmissionDenied, "RUN_NATIVE_CONFIRMATION_REQUIRED"):
            owner.start_confirmed(self.legacy["id"])
        f.assert_unstarted(self.legacy["id"])
        factory = owner.models._factory
        def revoke_after_reservation(request):
            provider = factory(request)
            f.transports[-1].release_close.set()
            self.assertEqual(f.rows("model_attempts")[0]["status"], "reserved")
            # Isolate the durable fence from the in-memory stop notification.
            with patch.object(self.cancel, "signal_stop"):
                self.revoke()
            return provider
        with patch.object(owner.models, "_factory", side_effect=revoke_after_reservation):
            driver = owner.start_confirmed(f.run["id"])
            outcome = await asyncio.wait_for(driver.wait(), 90)
        self.assertEqual(outcome.status, "cancelled")
        self.assertEqual(f.http_requests, [])
        attempt = f.rows("model_attempts")[0]
        self.assertEqual(attempt["error_code"], "MODEL_SEND_FENCED")
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertIsNone(f.rows("model_steps")[0]["accepted_attempt_id"])
        self.assertEqual(f.rows("budget_accounts")[0]["consumed_tokens"], 0)
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in f.rows("run_events") if row["type"] == "run.finished"]), 1)

    async def test_complete_result_and_fee_survive_revocation_until_original_provider_cleanup(self):
        f, owner = self.f, self.owner
        closing, release = asyncio.Event(), asyncio.Event()
        self.addCleanup(release.set)
        original_close = _OwnedProvider.aclose
        async def retained_close(provider):
            closing.set()
            await release.wait()
            await original_close(provider)
        with patch.object(_OwnedProvider, "aclose", new=retained_close):
            driver = owner.start_confirmed(f.run["id"])
            await asyncio.wait_for(f.entered.wait(), 90)
            f.transports[0].release_close.set()
            f.release_request.set()
            # Gateway calls this cleanup only after the actual Provider result.
            await asyncio.wait_for(closing.wait(), 20)
            response = self.revoke()
            self.assertEqual(response["status"], "cancelling")
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(driver.wait(), 0.03)
            self.assertEqual(len(f.rows("workspace_claims")), 1)
            self.assertFalse(any(row["type"] == "run.finished" for row in f.rows("run_events")))
            release.set()
            outcome = await asyncio.wait_for(driver.wait(), 40)
        self.assertEqual(outcome.status, "cancelled")
        self.assertEqual(len(f.http_requests), 1)
        attempt = f.rows("model_attempts")[0]
        self.assertIsNotNone(attempt["response_ref"])
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertIsNone(f.rows("model_steps")[0]["accepted_attempt_id"])
        self.assertEqual(f.rows("budget_accounts")[0]["consumed_tokens"], 20)
        self.assertEqual(f.rows("budget_accounts")[0]["reserved_tokens"], 0)
        before = f.durable()
        replay = self.authority.revoke(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="native_document", expected_run_version=self.revoke_version, idempotency_key="withdraw")
        self.assertEqual(replay, response)
        self.assertEqual(before, f.durable())
        self.assertEqual(f.rows("workspace_claims"), [])

    def prepared_read(self):
        f = self.f
        identity = f.scheduler.schedule(f.run["id"])
        # Fixed trusted tool plan: this test exercises the physical Gateway,
        # independently of model proposal parsing and the graph's tool mapping.
        gateway = ReadOnlyToolGateway(f.scheduler, f.runs, f.catalog_manager.metadata, f.store, bindings=f.bindings)
        self.addAsyncCleanup(gateway.drain)
        self.cancel = RunCancellationService(f.scheduler, f.store, coordinator=self.owner.coordinator,
            models=self.owner.models, tools=gateway, projection_policy=ApprovalRedactionPolicy("native_grant_test_v1", 1))
        self.authority = RunAuthorizationService(self.intents, self.cancel)
        source = f.store.publish_raw(f.run["id"], b'{"trusted_plan":"read note.txt"}')
        with f.db.transaction() as tx:
            f.store._registry.register(tx, source, kind="fixed_plan", created_at=f.now.isoformat())
            tx.commit()
        prepared = gateway.prepare(identity, "read", f.actor_tools[0][1],
            {"path": "note.txt", "start_line": 1, "max_lines": 20}, based_input_seq=0, context_revision=0,
            source_ref=asdict(source.reference))
        return identity, gateway, prepared

    async def test_reserved_tool_revocation_prevents_physical_read_and_keeps_not_started_fact(self):
        identity, gateway, prepared = self.prepared_read()
        execute = ToolExecutor.execute
        async def revoke_at_claim(executor, catalog, invocation):
            self.assertEqual(self.f.rows("tool_calls")[0]["status"], "started")
            with patch.object(self.cancel, "signal_stop"):
                self.revoke()
            return await execute(executor, catalog, invocation)
        with patch.object(ToolExecutor, "execute", new=revoke_at_claim), \
                patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("No physical read")):
            result = await gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        self.assertFalse(result.adopted)
        self.assertIsNotNone(self.f.rows("tool_calls")[0]["reservation_id"])
        self.assertEqual(self.f.rows("tool_observations"), [])
        self.assertEqual(gateway.result(identity, "read"), result)

    async def test_completed_native_read_is_retained_but_not_adopted_after_revoke(self):
        identity, gateway, prepared = self.prepared_read()
        read = ReadOnlyTools.read_file
        def revoke_after_read(native, arguments):
            result = read(native, arguments)
            with patch.object(self.cancel, "signal_stop"):
                self.revoke()
            return result
        with patch.object(ReadOnlyTools, "read_file", new=revoke_after_read):
            result = await gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)
        self.assertEqual(len(self.f.rows("tool_observations")), 1)
        before = self.f.durable()
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("No replay")):
            self.assertEqual(await gateway.execute(prepared), result)
        self.assertEqual(before, self.f.durable())
        self.assertEqual(len(self.f.rows("workspace_claims")), 1)
        self.assertEqual(self.f.http_requests, [])
