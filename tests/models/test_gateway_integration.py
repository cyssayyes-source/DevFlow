"""Actual ModelCall/SQLite/Gateway/Provider composition with synthetic HTTP.

The root wrapper and role-publication orchestration are explicit test adapters.
This verifies subsystem boundaries, not the production Run or G3 task loop.
"""

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import hashlib
import unittest

import httpx
from langgraph.types import StateSnapshot

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.model_call import compile_model_call_graph
from devflow.agent.role_output import bind_role_output, prepare_role_output, role_output_schema
from devflow.context.builder import canonical_bytes, verify_source_guard
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models import DeepSeekProvider, OpenAIProvider
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.context import SourceGuard
from devflow.runtime.ports.control import PauseCommand
from devflow.application.common.credentials import ProviderBinding
from devflow.runtime.ports.model import ModelBinding
from tests.agent.test_workflows import compile_workflow_root
from tests.models.provider_fixtures import Schemas, wrapper
from tests.runtime.support import RuntimeFixture


class GatewayProviderChecks(RuntimeFixture):
    provider_id = "openai"

    async def asyncSetUp(self):
        self.setup_runtime()
        self.now = datetime.now(timezone.utc)
        self.profile = {"provider_id": self.provider_id, "model_id": "offline", "config_version": 1,
                        "adapter_version": "integration-v1", "capability_version": "text-v1",
                        "api_profile": "openai.responses.v1" if self.provider_id == "openai" else "deepseek.chat-completions.v1"}
        self.binding = ProviderBinding("model-integration", 1, self.provider_id, self.profile["api_profile"],
                                       "https://provider.test/v1", "fixture-secret-ref")
        self.configurations = SqliteProviderConfigurations(self.db)
        self.configurations.register(self.binding, expected_version=None)
        creation = {"text": "Inspect workspace", "execution_mode": "controlled_local",
                    "model": {key: self.profile[key] for key in ("provider_id", "model_id", "api_profile")},
                    "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                               "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                               "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared_run = self.service.prepare("first", creation, binding=self.binding, catalog=self.catalog,
                                            graph_version="model-integration-v1", state_schema_version=1,
                                            capabilities=frozenset())
        self.run = self.service.create("first", creation, idempotency_key="integration", prepared=prepared_run)
        self.identity = self.scheduler.schedule(self.run["id"])
        self.context = {"run_id": self.run["id"], "workspace_id": self.run["workspace_id"],
                        "execution_epoch": self.identity.execution_epoch, "context_revision": 0, "based_input_seq": 0}
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile,
                                  thinking=self.provider_id == "deepseek")
        self.secret_reads = []

        def read_secret(reference):
            self.secret_reads.append(reference)
            return "fixture-private-secret"

        self.credentials = BoundModelCredentials(
            self.binding, self.model, PersistentCredentialResolver(self.configurations, secret_reader=read_secret),
        )
        self.artifacts = RunModelArtifacts(self.run["id"], reader=self.store, writer=self.store, register=self.register)
        await self.prepare_input()
        self.http_calls, self.providers = [], []
        self.http_entered, self.http_release = asyncio.Event(), asyncio.Event()
        self.http_release.set()
        self.http_status = 200
        self.include_usage = True
        self.gateway = self.make_gateway()
        self.prepared = self.gateway.register_step(
            self.identity, "request-model", self.step_request, role="actor",
            expected_output_schema=role_output_schema("actor"), basis=self.basis,
            input_token_bound=self.input_token_bound, counter_version=self.counter_version,
        )
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.driver = self.make_driver()
        self.addAsyncCleanup(self.stop_driver)

    async def prepare_input(self):
        bundle = {"schema_version": 2, "context": self.context, "model_profile": self.profile, "messages": [wrapper()]}
        reference = await self.artifacts.write(canonical_bytes(bundle), classification="restricted_raw")
        guard = SourceGuard("assembly-integration", hashlib.sha256(canonical_bytes(self.context)).hexdigest(),
                            hashlib.sha256(canonical_bytes([])).hexdigest(), "a" * 64, ())
        self.basis = DecisionBasis(self.run["id"], self.identity.execution_epoch, 0, 0, guard, "b" * 64)
        self.step_request = {"context": self.context, "model_step_id": "model-step", "expected_step_version": 1,
                             "input_ref": reference, "input_hash": reference["sha256"], "model_profile": self.profile,
                             "max_output_tokens": 100, "timeout_seconds": 10, "tools": []}
        self.input_token_bound = 50
        self.counter_version = "integration-byte-bound-v1"

    async def register(self, record):
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
            tx.commit()

    def source_check(self, tx, basis, now):
        row = tx.execute("SELECT * FROM runs WHERE id=?", (basis.run_id,)).fetchone()
        context = {"run_id": row["id"], "workspace_id": row["workspace_id"],
                   "execution_epoch": row["execution_epoch"], "based_input_seq": row["applied_input_seq"],
                   "context_revision": row["context_revision"]}
        verify_source_guard(basis.sources, context=context, current_sources=(), server_now=now)

    async def checkpoint_check(self, identity, prepared):
        snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
        pending = [snapshot]
        while pending:
            current = pending.pop()
            if (current.values.get("identity") == asdict(identity)
                    and current.values.get("model_step") == asdict(prepared)):
                return
            pending.extend(task.state for task in current.tasks if isinstance(task.state, StateSnapshot))
        raise AdmissionDenied("MODEL_CHECKPOINT_NOT_PREPARED")

    def make_gateway(self):
        return ModelGateway(self.db, self.scheduler, self.store, self.provider_factory,
                            source_check=self.source_check, checkpoint_check=self.checkpoint_check,
                            clock=lambda: self.now, jitter=lambda: 0)

    async def http_handler(self, request):
        self.http_calls.append(request)
        self.http_entered.set()
        await self.http_release.wait()
        if self.http_status != 200:
            return httpx.Response(self.http_status, json={"error": {"message": "Synthetic rate limit"}})
        text = canonical_bytes({"kind": "step_candidate", "rationale": "Ready for independent verification.",
                                "evidence_ids": []}).decode()
        if self.provider_id == "openai":
            response = {"status": "completed", "output": [{"type": "message", "role": "assistant",
                         "content": [{"type": "output_text", "text": text}]}]}
            usage = {"input_tokens": 20, "output_tokens": 7, "input_tokens_details": {"cached_tokens": 8}}
        else:
            response = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": text,
                         "reasoning_content": "Synthetic private reasoning"}}]}
            usage = {"prompt_tokens": 20, "completion_tokens": 7, "prompt_cache_hit_tokens": 8}
        if self.include_usage:
            response["usage"] = usage
        return httpx.Response(200, json=response)

    def provider_factory(self, request):
        cls = OpenAIProvider if self.provider_id == "openai" else DeepSeekProvider
        provider = cls(self.model, artifacts=self.artifacts, credentials=self.credentials, tool_schemas=Schemas(),
                       transport=OpenAISDKTransport(http_transport=httpx.MockTransport(self.http_handler)))
        self.providers.append(provider)
        return provider

    def make_driver(self):
        graph = compile_workflow_root(self.saver, compile_model_call_graph(self),
                                     ("identity", "model_request"), ("model_step", "model_outcome"))
        return DurableGraphAdapter(graph, self.saver, self.identity)

    async def stop_driver(self):
        self.http_release.set()
        evidence = await self.driver.stop_and_drain(timeout=5)
        self.assertTrue(evidence.driver_stopped)
        self.assertTrue(await self.gateway.drain(timeout=5))

    async def prepare_model_step(self, identity, request):
        self.assertEqual((identity, request.request_id, request.role), (self.identity, self.prepared.request_id, "actor"))
        return self.prepared

    async def request_model_once(self, identity, step):
        return await self.gateway.request_once(identity, step)

    async def model_retry_ready(self, identity, step, outcome):
        return self.gateway.retry_ready(identity, step, outcome)

    async def current_decision_basis(self, identity, step):
        with self.db.transaction() as tx:
            self.source_check(tx, self.basis, self.now)
        return self.basis

    async def load_role_decision(self, identity, outcome):
        role, expected, source = self.gateway.decision_source(identity, outcome)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT request FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone()
        record = SqliteArtifactRegistry(self.db).get_artifact(outcome.response_ref)
        content = self.store.read_internal(record.reference, run_id=self.run["id"])
        prepared = prepare_role_output(role=role, expected_schema=expected, source=source, current_basis=self.basis,
                                       request=loads(row["request"]), response_ref=asdict(record.reference),
                                       response_bytes=content, known_evidence_ids=frozenset())
        registered = await self.artifacts.write(prepared.content, classification="restricted_raw")
        return bind_role_output(prepared, registered_ref=registered, source=source)

    async def before_request(self):
        position = await self.driver.start({"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "model_request": asdict(ModelRoleRequest(self.prepared.request_id, "actor", "purpose-integration"))})
        position = await self.driver.advance(position)
        await self.checkpoint_check(self.identity, self.prepared)
        self.assertFalse(self.http_calls)
        return position

    async def complete(self, position):
        for _ in range(16):
            if position.kind == "completion_candidate":
                return position
            position = await self.driver.advance(position)
        self.fail("Model child did not reach its bounded completion")

    async def test_adoption_and_checkpoint_restart_reuse_exact_response(self):
        position = await self.before_request()
        position = await self.driver.advance(position)
        self.assertEqual(len(self.http_calls), 1)
        outcome = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(outcome.kind, "accepted")
        self.assertTrue(self.providers[0]._closed)
        await self.driver.stop_and_drain(timeout=5)
        self.gateway = self.make_gateway()
        self.driver = self.make_driver()
        self.assertEqual(await self.driver.inspect(), position)
        await self.complete(position)
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared), outcome)
        self.assertEqual((len(self.http_calls), len(self.providers), len(self.secret_reads)), (1, 1, 1))
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 27)
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
            self.assertIsNotNone(attempt["local_retirement_ref"])
            records = connection.execute("SELECT count(*) FROM artifacts WHERE run_id=?", (self.run["id"],)).fetchone()[0]
        self.assertGreaterEqual(records, 4)

    async def test_uncheckpointed_and_revoked_binding_never_dispatch(self):
        with self.assertRaises(AdmissionDenied):
            await self.gateway.request_once(self.identity, self.prepared)
        await self.before_request()
        self.configurations.revoke(self.binding.config_id, expected_version=1)
        with self.assertRaises(AdmissionDenied):
            await self.gateway.request_once(self.identity, self.prepared)
        self.assertFalse(self.http_calls)
        self.assertFalse(self.secret_reads)

    async def test_unknown_usage_retains_conservative_charge_without_regeneration(self):
        self.include_usage = False
        await self.complete(await self.before_request())
        outcome = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(outcome.kind, "accepted")
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"],
                         self.input_token_bound + self.step_request["max_output_tokens"])
        self.assertEqual(len(self.http_calls), 1)

    async def test_rate_limit_requires_new_admission_and_persisted_backoff(self):
        self.http_status = 429
        await self.before_request()
        first = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(first.kind, "retry_wait")
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared), first)
        self.assertFalse(self.gateway.retry_ready(self.identity, self.prepared, first))
        self.now += timedelta(seconds=1)
        self.assertTrue(self.gateway.retry_ready(self.identity, self.prepared, first))
        self.http_status = 200
        second = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(second.kind, "accepted")
        self.assertNotEqual(first.attempt_id, second.attempt_id)
        self.assertEqual((len(self.http_calls), len(self.providers)), (2, 2))
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"],
                         self.input_token_bound + self.step_request["max_output_tokens"] + 27)

    async def test_cancelled_gateway_joins_sdk_and_artifact_lifetime(self):
        await self.before_request()
        self.http_release.clear()
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        await asyncio.wait_for(self.http_entered.wait(), 10)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(await self.gateway.drain(timeout=5))
        self.assertTrue(self.providers[0]._closed)
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
            self.assertEqual(attempt["status"], "cancelled")
            self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(len(self.http_calls), 1)

    async def test_input_change_during_http_settles_usage_without_adoption(self):
        await self.before_request()
        self.http_release.clear()
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        await asyncio.wait_for(self.http_entered.wait(), 10)
        # Controlled race injection, not a production input command implementation.
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=received_input_seq+1 WHERE id=?", (self.run["id"],))
            tx.commit()
        self.http_release.set()
        outcome = await task
        self.assertEqual(outcome.kind, "stale")
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 27)
        with self.assertRaises(AdmissionDenied):
            self.gateway.decision_source(self.identity, outcome)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()
            self.assertIsNone(row[0])
        self.assertEqual(len(self.http_calls), 1)

    async def test_pause_after_request_start_settles_current_attempt_and_blocks_next(self):
        await self.before_request()
        self.http_release.clear()
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        await asyncio.wait_for(self.http_entered.wait(), 10)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause-integration", "pause"))
        self.http_release.set()
        self.assertEqual((await task).kind, "accepted")
        next_request = {**self.step_request, "model_step_id": "paused-next"}
        with self.assertRaises(AdmissionDenied):
            self.gateway.register_step(self.identity, "paused-request", next_request, role="actor",
                expected_output_schema=role_output_schema("actor"), basis=self.basis,
                input_token_bound=self.input_token_bound, counter_version=self.counter_version)
        self.assertEqual(len(self.http_calls), 1)


class OpenAIGatewayIntegrationTests(GatewayProviderChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekGatewayIntegrationTests(GatewayProviderChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
