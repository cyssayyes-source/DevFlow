"""Kill after actual model adoption but before ModelCall saves its node result.

Business/source/artifact/checkpoint stores and SDK adapters are real; only HTTP
responses and the root/runtime composition are fixtures. This tests same-epoch
reentry after a stopped process, not A6 ownership takeover or a production Run.
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import asdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from langgraph.types import StateSnapshot

from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import DecisionBasis, StepCandidate
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.health import HealthGate
from devflow.runtime.ports.agent import ModelOutcome, PreparedModelStep
from devflow.application.common.credentials import ProviderBinding
from devflow.runtime.ports.graph import GraphPosition
from devflow.application.models.ports import ModelBinding
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.sources import ContextSourceService
from tests.models.test_source_gateway_integration import SourceGatewayChecks


class AdoptionHarness(SourceGatewayChecks):
    """Reuse existing integration methods without collecting their test suite."""

    def __init__(self, provider_id, *, allow_dispatch):
        self.provider_id = provider_id
        self.allow_dispatch = allow_dispatch
        self.assertions = unittest.TestCase()
        self.stack = AsyncExitStack()
        self.decisions_loaded = []
        self.detached = False

    def __getattr__(self, name):
        return getattr(self.assertions, name)

    def addCleanup(self, function, *args, **kwargs):
        self.stack.callback(function, *args, **kwargs)

    def addAsyncCleanup(self, function, *args, **kwargs):
        self.stack.push_async_callback(function, *args, **kwargs)

    async def enterAsyncContext(self, manager):
        return await self.stack.enter_async_context(manager)

    async def close(self):
        await self.stack.aclose()

    async def stop_driver(self):
        if not self.detached:
            await super().stop_driver()

    async def http_handler(self, request):
        if not self.allow_dispatch:
            self.fail("Recovered adoption issued another HTTP request")
        return await super().http_handler(request)

    def provider_factory(self, request):
        if not self.allow_dispatch:
            self.fail("Recovered adoption created another Provider")
        return super().provider_factory(request)

    async def load_role_decision(self, identity, outcome):
        decision = await super().load_role_decision(identity, outcome)
        self.decisions_loaded.append(decision)
        return decision

    async def reopen(self, root, identity, now):
        self.root, self.identity, self.now = root, identity, now
        self.lease = self.stack.enter_context(DataDirectoryLease(root))
        self.db = SqliteDatabase(root / "business.sqlite3")
        self.store = LocalArtifactStore(root / "artifacts", SqliteArtifactRegistry(self.db),
                                        catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        with self.db.snapshot() as connection:
            self.run = dict(connection.execute("SELECT * FROM runs WHERE id=?", (identity.run_id,)).fetchone())
            configuration = connection.execute("SELECT config_snapshot FROM run_configurations WHERE run_id=?",
                                               (identity.run_id,)).fetchone()
            step = connection.execute("SELECT * FROM model_steps WHERE run_id=?", (identity.run_id,)).fetchone()
        config = loads(configuration[0])
        self.binding = ProviderBinding(**config["provider_binding"])
        self.step_request = loads(step["request"])
        self.profile = self.step_request["model_profile"]
        self.basis = decode_agent_document(step["basis"].encode(), expected_type=DecisionBasis)
        self.prepared = PreparedModelStep(step["request_id"], step["id"], step["role"], step["input_artifact_id"], step["input_hash"])
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile,
                                  thinking=self.provider_id == "deepseek")
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id=self.run["worker_id"])
        self.sources = ContextSourceService(self.db, self.store, self.store)
        self.configurations = SqliteProviderConfigurations(self.db)
        self.secret_reads, self.http_calls, self.providers = [], [], []

        def read_secret(reference):
            self.secret_reads.append(reference)
            if not self.allow_dispatch:
                self.fail("Recovered adoption resolved credentials again")
            return "fixture-private-secret"

        self.credentials = BoundModelCredentials(
            self.binding, self.model, PersistentCredentialResolver(self.configurations, secret_reader=read_secret),
        )
        self.artifacts = RunModelArtifacts(identity.run_id, reader=self.store, writer=self.store, register=self.register)
        self.http_entered, self.http_release = asyncio.Event(), asyncio.Event()
        self.http_release.set()
        self.http_status, self.include_usage = 200, True
        self.gateway = self.make_gateway()
        self.saver = await self.enterAsyncContext(open_checkpoint_store(root / "checkpoints.sqlite3"))
        self.driver = self.make_driver()
        self.addAsyncCleanup(self.stop_driver)

    def ledger_facts(self):
        with self.db.snapshot() as connection:
            return {
                table: [dict(row) for row in connection.execute("SELECT * FROM " + table).fetchall()]
                for table in ("model_steps", "model_attempts", "model_retirements", "model_usage_evidence",
                              "budget_accounts", "context_source_versions", "context_assemblies", "run_events")
            }


async def adoption_worker(root, encoded_position, timestamp, provider_id):
    expected = decode_graph_document(encoded_position, expected_type=GraphPosition)
    harness = AdoptionHarness(provider_id, allow_dispatch=True)
    try:
        await harness.reopen(root, expected.identity, datetime.fromisoformat(timestamp))
        request = harness.request_model_once

        async def adopted_barrier(identity, step):
            outcome = await request(identity, step)
            harness.assertEqual(outcome.kind, "accepted")
            facts = harness.ledger_facts()
            stored_step, attempt = facts["model_steps"][0], facts["model_attempts"][0]
            harness.assertEqual((stored_step["status"], stored_step["accepted_attempt_id"], stored_step["response_ref"]),
                                ("completed", outcome.attempt_id, outcome.response_ref))
            harness.assertEqual((attempt["status"], attempt["charged_tokens"]), ("completed", 27))
            harness.assertIsNotNone(attempt["local_retirement_ref"])
            harness.assertEqual(len(facts["model_usage_evidence"]), 1)
            harness.assertEqual((len(harness.http_calls), len(harness.secret_reads), len(harness.providers)), (1, 1, 1))
            harness.assertTrue(harness.providers[0]._closed)
            harness.assertEqual(harness.decisions_loaded, [])
            record = SqliteArtifactRegistry(harness.db).get_artifact(outcome.response_ref)
            content = harness.store.read_internal(record.reference, run_id=identity.run_id)
            harness.assertEqual(hashlib.sha256(content).hexdigest(), record.reference.sha256)
            # Only signal after independent committed business/artifact reads.
            # ModelCall.request_once is still awaiting this method's return.
            print(json.dumps({"phase": "adoption_saved", "outcome": asdict(outcome),
                              "response_sha256": record.reference.sha256}), flush=True)
            await asyncio.Event().wait()
            raise AssertionError("The parent did not kill the adoption worker")

        harness.request_model_once = adopted_barrier
        await harness.driver.advance(expected)
        raise AssertionError("The adopted-response barrier was not reached")
    finally:
        await harness.close()


class ModelAdoptionRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_openai_adoption_before_graph_save_reuses_original_attempt(self):
        await self.check_adoption_recovery("openai")

    async def test_deepseek_adoption_before_graph_save_reuses_original_attempt(self):
        await self.check_adoption_recovery("deepseek")

    async def check_adoption_recovery(self, provider_id):
        prepared = AdoptionHarness(provider_id, allow_dispatch=True)
        self.addAsyncCleanup(prepared.close)
        await prepared.asyncSetUp()
        origin = await prepared.before_request()
        self.assertTrue(any(task.node == "request_once" for task in origin.tasks))
        self.assertFalse(prepared.http_calls)
        self.assertFalse(prepared.secret_reads)
        await prepared.stop_driver()
        await prepared.saver.close()
        prepared.detached = True
        prepared.lease.close()

        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tests.models.test_model_adoption_recovery", "--adoption-worker",
            str(prepared.root), encode_graph_document(origin).decode(), prepared.now.isoformat(), provider_id,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            line = await asyncio.wait_for(process.stdout.readline(), 30)
            if not line:
                _, errors = await asyncio.wait_for(process.communicate(), 5)
                self.fail("Adoption worker exited before commit: " + errors.decode("utf-8", errors="replace"))
            signal = loads(line)
            self.assertEqual(signal["phase"], "adoption_saved")
            self.assertIsNone(process.returncode)
        finally:
            if process.returncode is None:
                process.kill()
            await asyncio.wait_for(process.communicate(), 10)
        self.assertNotEqual(process.returncode, 0)

        restored = AdoptionHarness(provider_id, allow_dispatch=False)
        self.addAsyncCleanup(restored.close)
        await restored.reopen(prepared.root, origin.identity, prepared.now)
        self.assertEqual(await restored.driver.inspect(), origin)
        pending = [await restored.driver.graph.aget_state(restored.driver.config, subgraphs=True)]
        while pending:
            snapshot = pending.pop()
            self.assertNotIn("model_outcome", snapshot.values)
            pending.extend(task.state for task in snapshot.tasks if isinstance(task.state, StateSnapshot))
        before = restored.ledger_facts()
        self.assertEqual(len(before["model_attempts"]), 1)
        self.assertEqual(len(before["context_source_versions"]), 1)
        self.assertEqual(len(before["context_assemblies"]), 1)
        outcome = ModelOutcome(**signal["outcome"])
        self.assertEqual(await restored.gateway.request_once(restored.identity, restored.prepared), outcome)
        complete = await restored.complete(origin)
        self.assertEqual(complete.kind, "completion_candidate")
        final_state = (await restored.driver.graph.aget_state(restored.driver.config)).values
        self.assertEqual(final_state["model_outcome"], asdict(outcome))
        self.assertEqual(final_state["identity"], asdict(origin.identity))
        self.assertEqual(len(restored.decisions_loaded), 1)
        decision = restored.decisions_loaded[0]
        self.assertIsInstance(decision, StepCandidate)
        self.assertEqual((decision.source.model_step_id, decision.source.attempt_id, decision.source.response_ref),
                         (outcome.model_step_id, outcome.attempt_id, outcome.response_ref))
        self.assertEqual(decision.source.basis, restored.basis)
        self.assertEqual((restored.http_calls, restored.secret_reads, restored.providers), ([], [], []))
        self.assertEqual(restored.ledger_facts(), before)
        budget = restored.gateway.budget(restored.identity.run_id)
        self.assertEqual((budget["consumed"]["tokens"], budget["reserved"]["tokens"]), (27, 0))
        record = SqliteArtifactRegistry(restored.db).get_artifact(outcome.response_ref)
        content = restored.store.read_internal(record.reference, run_id=restored.identity.run_id)
        self.assertEqual(hashlib.sha256(content).hexdigest(), signal["response_sha256"])


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--adoption-worker":
        asyncio.run(adoption_worker(Path(sys.argv[2]), sys.argv[3].encode(), sys.argv[4], sys.argv[5]))
    else:
        unittest.main()
