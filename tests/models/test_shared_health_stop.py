"""Two actual SDK owners share storage and a fault gate, without paid I/O.

Source/checkpoint admission are explicit fixture callbacks. No root graph or
terminal service is executed; this tests shared-fault delivery and retained work.
"""

import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import sqlite3
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.agent.role_output import role_output_schema
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models import DeepSeekProvider, OpenAIProvider
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.context import SourceGuard
from devflow.runtime.ports.control import PauseCommand
from devflow.application.common.credentials import ProviderBinding
from devflow.runtime.ports.model import ModelBinding
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes
from tests.models.provider_fixtures import Schemas, wrapper
from tests.models.streaming_fixtures import event
from tests.models.test_owned_graph_stop import ClosingStream, CountedTransport
from tests.runtime.support import RuntimeFixture


class SharedHealthStopTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_runtime()
        self.owners = []
        self.tasks = []

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.addAsyncCleanup(self.cleanup_owners)

    async def cleanup_owners(self):
        for owner in self.owners:
            owner["gateway"].stop_all()
            owner["wire"].release.set()
            owner["wire"].close_release.set()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for owner in self.owners:
            self.assertTrue(await owner["gateway"].drain_run(owner["identity"], timeout=5))

    async def owner(self, provider_id, session, *, delayed_close):
        now = datetime.now(timezone.utc)
        profile = {"provider_id": provider_id, "model_id": "offline", "config_version": 1,
            "adapter_version": "shared-health-v1", "capability_version": "text-v1",
            "api_profile": "openai.responses.v1" if provider_id == "openai" else "deepseek.chat-completions.v1"}
        binding = ProviderBinding("shared_" + provider_id, 1, provider_id, profile["api_profile"],
                                  "https://provider.test/v1", "fixture_" + provider_id)
        configurations = SqliteProviderConfigurations(self.db)
        configurations.register(binding, expected_version=None)
        creation = {"text": "Inspect workspace", "execution_mode": "controlled_local",
            "model": {key: profile[key] for key in ("provider_id", "model_id", "api_profile")},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared_run = self.service.prepare(session, creation, binding=binding, catalog=self.catalog,
            graph_version="shared-health-v1", state_schema_version=1, capabilities=frozenset())
        run = self.service.create(session, creation, idempotency_key="create_" + session, prepared=prepared_run)
        identity = self.scheduler.schedule(run["id"])
        context = {"run_id": run["id"], "workspace_id": run["workspace_id"],
            "execution_epoch": identity.execution_epoch, "based_input_seq": 0, "context_revision": 0}

        async def register(record):
            self.assertEqual(record.run_id, run["id"])
            with self.db.transaction() as tx:
                SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=now.isoformat())
                tx.commit()

        artifacts = RunModelArtifacts(run["id"], reader=self.store, writer=self.store, register=register)
        reference = await artifacts.write(canonical_bytes({"schema_version": 2, "context": context,
            "model_profile": profile, "messages": [wrapper()]}), classification="restricted_raw")
        guard = SourceGuard("assembly_" + provider_id, sha256(canonical_bytes(context)).hexdigest(),
                            sha256(b"[]").hexdigest(), "a" * 64, ())
        basis = DecisionBasis(run["id"], identity.execution_epoch, 0, 0, guard, "b" * 64)
        request = {"context": context, "model_step_id": "step_" + provider_id, "expected_step_version": 1,
            "input_ref": reference, "input_hash": reference["sha256"], "model_profile": profile,
            "max_output_tokens": 100, "timeout_seconds": 10, "tools": []}
        model = ModelBinding(binding.endpoint, binding.credential_ref, profile, thinking=provider_id == "deepseek")
        reads, requests, providers = [], [], []

        def secret(reference):
            reads.append(reference)
            return "fixture-private-secret"

        credentials = BoundModelCredentials(binding, model,
            PersistentCredentialResolver(configurations, secret_reader=secret))
        if provider_id == "openai":
            frames = [event({"type": "response.created", "sequence_number": 0,
                "response": {"id": "shared_stream", "model": "offline", "status": "in_progress", "output": []}}, "response.created")]
        else:
            frames = [event({"id": "shared_stream", "model": "offline", "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": "partial",
                    "reasoning_content": "private fixture"}, "finish_reason": None}]})]
        wire = ClosingStream(frames)
        if delayed_close:
            wire.close_release.clear()

        def response(http_request):
            requests.append(http_request)
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)

        transport = CountedTransport(response)

        def factory(attempt):
            self.assertEqual(attempt["step"]["model_step_id"], request["model_step_id"])
            provider_type = OpenAIProvider if provider_id == "openai" else DeepSeekProvider
            provider = provider_type(model, artifacts=artifacts, credentials=credentials, tool_schemas=Schemas(),
                transport=OpenAISDKTransport(http_transport=transport, streaming=True))
            providers.append(provider)
            return provider

        def source_check(tx, actual_basis, server_now):
            self.assertEqual(actual_basis, basis)
            tx.execute("SELECT 1")

        async def checkpoint_check(actual_identity, step):
            self.assertEqual((actual_identity, step), (identity, prepared))

        gateway = ModelGateway(self.db, self.scheduler, self.store, factory, source_check=source_check,
            checkpoint_check=checkpoint_check, jitter=lambda: 0, retirement_timeout=0.05 if delayed_close else 2)
        prepared = gateway.register_step(identity, "request_" + provider_id, request, role="actor",
            expected_output_schema=role_output_schema("actor"), basis=basis,
            input_token_bound=50, counter_version="bytes-v1")
        unsent = gateway.register_step(identity, "next_request_" + provider_id,
            {**request, "model_step_id": "next_step_" + provider_id}, role="actor",
            expected_output_schema=role_output_schema("actor"), basis=basis,
            input_token_bound=50, counter_version="bytes-v1")
        owner = {"gateway": gateway, "identity": identity, "prepared": prepared, "wire": wire,
            "transport": transport, "requests": requests, "providers": providers, "reads": reads, "unsent": unsent}
        self.owners.append(owner)
        task = asyncio.create_task(gateway.request_once(identity, prepared))
        self.tasks.append(task)
        await asyncio.wait_for(wire.entered.wait(), 5)
        return owner

    async def check_shared_fault(self, first_provider):
        target = await self.owner(first_provider, "first", delayed_close=False)
        other = await self.owner("deepseek" if first_provider == "openai" else "openai", "third", delayed_close=True)
        identity = target["identity"]
        self.scheduler.set_pause(PauseCommand(identity.run_id, 0, "pause", "pause"))
        coordinator = GraphCoordinator(self.scheduler, lambda _: self.fail("This fixture must not create a graph"))
        tools = ReadOnlyToolGateway(self.scheduler, self.service, self.catalog_manager.metadata, self.store, bindings=())
        service = RunPauseService(self.scheduler, coordinator=coordinator, models=target["gateway"], tools=tools)
        with patch.object(tools, "wait_quiescent", new=AsyncMock(side_effect=sqlite3.OperationalError("fixture fault"))):
            with self.assertRaisesRegex(sqlite3.OperationalError, "fixture fault"):
                await asyncio.wait_for(service.confirm_pause(identity, expected_pause_generation=1, timeout=60), 2)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(coordinator._closed)
        self.assertTrue(tools._closed)
        for owner in self.owners:
            self.assertTrue(owner["gateway"]._closed)
            await asyncio.wait_for(owner["wire"].closing.wait(), 2)
            self.assertFalse(owner["wire"].release.is_set())
        self.assertFalse(other["wire"].closed)
        self.assertFalse(await other["gateway"].drain_run(other["identity"], timeout=0.01))
        waiter = asyncio.create_task(other["gateway"].drain_run(other["identity"], timeout=10))
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        outcomes = await asyncio.wait_for(asyncio.gather(*self.tasks), 5)
        self.assertEqual((outcomes[0].kind, outcomes[1].kind, outcomes[1].error_code),
                         ("stale", "unavailable", "MODEL_RETIREMENT_UNVERIFIED"))
        with self.db.snapshot() as connection:
            before = connection.execute("SELECT id,request,status,local_retirement_ref FROM model_attempts WHERE run_id=?",
                                         (other["identity"].run_id,)).fetchone()
            self.assertEqual(before["status"], "unknown")
            self.assertIsNone(before["local_retirement_ref"])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT count(*) FROM pause_confirmations").fetchone()[0], 0)
        other["wire"].close_release.set()
        for owner in self.owners:
            self.assertTrue(await owner["gateway"].drain_run(owner["identity"], timeout=5))
            with self.db.transaction() as tx:
                facts = owner["gateway"].retirement_check(tx, owner["identity"])
                self.assertEqual(len(facts["attempts"]), 1)
                self.assertEqual((facts["attempts"][0]["request_task_done"], facts["attempts"][0]["provider_closed"]), (1, 1))
            self.assertEqual((len(owner["requests"]), len(owner["reads"]), len(owner["providers"])), (1, 1, 1))
            self.assertTrue(owner["wire"].closed)
            self.assertEqual(owner["transport"].close_count, 1)
            self.assertEqual(owner["gateway"].budget(owner["identity"].run_id)["consumed"]["tokens"], 150)
            self.assertEqual(owner["gateway"].budget(owner["identity"].run_id)["reserved"]["tokens"], 0)
        with self.db.snapshot() as connection:
            after = connection.execute("SELECT id,request FROM model_attempts WHERE run_id=?",
                                        (other["identity"].run_id,)).fetchone()
            self.assertEqual(tuple(after), (before["id"], before["request"]))
            original = [dict(row) for row in connection.execute("SELECT * FROM model_attempts ORDER BY id")]
            self.assertEqual(len(original), 2)
            self.assertEqual({row["run_id"]: row["status"] for row in original},
                {target["identity"].run_id: "cancelled", other["identity"].run_id: "unknown"})
            self.assertTrue(all(row["local_retirement_ref"] is not None for row in original))
            self.assertTrue(all(loads(row["result"])["continuation_ref"] is None for row in original))
            self.assertEqual(connection.execute("SELECT count(*) FROM model_steps WHERE accepted_attempt_id IS NOT NULL").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type IN ('run.finished','run.paused')").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 2)
            self.assertEqual({tuple(row) for row in connection.execute("SELECT status,pause_status FROM runs")},
                             {("running", "requested"), ("running", "active")})
        self.assertTrue(self.health.finish_reconcile(self.health.begin_reconcile()))
        for owner in self.owners:
            with self.assertRaisesRegex(AdmissionDenied, "MODEL_LOCAL_STOPPING"):
                await owner["gateway"].request_once(owner["identity"], owner["unsent"])
            self.assertTrue(await owner["gateway"].drain_run(owner["identity"], timeout=5))
        with self.db.snapshot() as connection:
            self.assertEqual([dict(row) for row in connection.execute("SELECT * FROM model_attempts ORDER BY id")], original)
        self.assertEqual([len(owner["requests"]) for owner in self.owners], [1, 1])

    async def test_openai_pause_fault_stops_other_deepseek_owner(self):
        await self.check_shared_fault("openai")

    async def test_deepseek_pause_fault_stops_other_openai_owner(self):
        await self.check_shared_fault("deepseek")


if __name__ == "__main__":
    unittest.main()
