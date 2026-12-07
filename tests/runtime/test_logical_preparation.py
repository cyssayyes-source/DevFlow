"""Real source/Gateway transactions over explicit new Run records, without dispatch."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import sqlite3
import threading
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.context.documents_v2 import decode_context_document
from devflow.context.meter import ByteEstimatePolicy
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.context import CapacityPolicy
from devflow.runtime.ports.logical_model import (
    LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION, ModelLoopLimit, PreparedLogicalModel,
)
from devflow.runtime.ports.model import ModelBinding
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.tools.validation import canonical_bytes
from tests.runtime.loop_limits_support import insert_loop_run
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class LogicalPreparationTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_runtime()
        template = self.new_run(session="third")
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO sessions VALUES('loop_session','two','Loop',NULL,'2026-12-07T00:00:00Z')")
            tx.commit()
        identifier = insert_loop_run(self.db, template["id"], max_loops=2,
            graph_version=LOGICAL_RUN_GRAPH_VERSION, state_schema_version=LOGICAL_RUN_STATE_VERSION,
            session_id="loop_session")
        self.run = {"id": identifier, "workspace_id": "two"}
        self.now = datetime.now(timezone.utc)
        with self.db.transaction() as tx:
            original = loads(tx.execute("SELECT input_snapshot FROM run_inputs WHERE run_id=?",
                                       (template["id"],)).fetchone()[0])
            message = dict(original["trigger_message"], id="loop_trigger", run_id=identifier, session_id="loop_session")
            message = MessageRepository(self.db).create(tx, message)
            configuration = tx.execute("SELECT config_hash FROM run_configurations WHERE run_id=?",
                                       (identifier,)).fetchone()[0]
            content = canonical_bytes(dict(original, run_id=identifier, trigger_message=message, config_hash=configuration))
            tx.execute("INSERT INTO run_inputs VALUES(?,?,?,?,?)",
                       (identifier, message["id"], "[]", content.decode(), sha256(content).hexdigest()))
            tx.commit()
        self.identity = self.scheduler.schedule(identifier)
        self.tool_bindings, self.actor_tools = (), ()
        self.profile = {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
            "config_version": 1, "adapter_version": "agent-runtime-test-v1", "capability_version": "text-only-v1"}
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile)
        self.capacity = CapacityPolicy(100000, 90000, 1000, 1000)
        self.policy = ByteEstimatePolicy(sha256(canonical_bytes(self.profile)).hexdigest(), "fixture-v1", 1, 1024, 32, 64)
        self.requests, self.transports, self.credential_reads = [], [], []
        self.configurations = SqliteProviderConfigurations(self.db)
        self.resolver = PersistentCredentialResolver(self.configurations, secret_reader=self.secret)
        self.requirements = PlanRequirements(frozenset({"explain"}),
            (AcceptanceCriterion("coherent", "semantic", "original_request"),), frozenset(), frozenset(), 4)
        self.loop_policy = LoopPolicy("fixture", 1, 20, 3, 3, 3, 3, 3, 3)
        self.rebuild_runtime()
        specs = []
        for role in ("planner", "actor", "evaluator", "reporter"):
            publication = self.sources.prepare_exposure(identifier, model_profile=self.profile, role=role, tools=())
            with self.db.transaction() as tx:
                exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
                tx.commit()
            specs.append(FrozenModelDispatchSpec.create(run_id=identifier, provider_binding=self.binding,
                model_binding=self.model, role=role, tool_catalog=self.catalog, tool_exposure_ref=asdict(exposure.reference),
                max_output_tokens=1000, timeout_seconds=10, streaming=False, capacity=self.capacity, estimate_policy=self.policy))
        self.specs = tuple(specs)
        self.runtime.configure(self.identity, requirements=self.requirements, loop_policy=self.loop_policy, dispatches=self.specs)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def role_request(self, identifier, *, role="planner"):
        # Explicit source ledger setup; this test does not claim GraphCoordinator dispatch.
        request = ModelRoleRequest(identifier, role, "loop_trigger")
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO agent_role_requests VALUES(?,?,?,?,?,?,?,?,?,?)",
                (identifier, self.identity.run_id, role, canonical_bytes(asdict(self.identity)).decode(),
                 canonical_bytes({"storage_fixture": identifier}).decode(), request.purpose_ref,
                 None, 0, 0, self.now.isoformat()))
            tx.commit()
        return request

    async def prepare(self, request):
        return await self.runtime.prepare_logical_model_step(self.identity, request)

    def counts(self):
        with self.db.snapshot() as connection:
            return tuple(connection.execute("SELECT (SELECT count(*) FROM model_steps WHERE run_id='loop'),"
                "(SELECT count(*) FROM command_receipts WHERE scope='logical_step:loop'),"
                "(SELECT count(*) FROM model_attempts WHERE run_id='loop'),"
                "(SELECT count(*) FROM artifacts WHERE run_id='loop'),"
                "(SELECT count(*) FROM generic_context_assemblies WHERE run_id='loop')").fetchone())

    def registered_arguments(self, request):
        with self.db.transaction() as tx:
            original = self.runtime._request(tx, self.identity, request)
            spec, instruction = self.runtime._settings(tx, self.identity, request.role)
        self.runtime._build(self.identity, original, spec, instruction)
        with self.db.transaction() as tx:
            row = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=?", (request.request_id,)).fetchone()
            basis = self.sources.basis_for(tx, request.request_id, self.identity)
            registered = self.sources._registered(tx, row)
            measurement = decode_context_document("ContextManifest", row["manifest"].encode())["measurement"]
            value = spec.document()
            step = {"contract_version": "model.v2", "context": loads(row["context"]),
                "model_profile": value["model_binding"]["profile"], "role": request.role,
                "tool_catalog": value["tool_catalog"], "tool_exposure_ref": value["tool_exposure_ref"],
                "tool_exposure_digest": value["tool_exposure_ref"]["sha256"],
                "model_step_id": request.request_id, "expected_step_version": 1,
                "input_ref": asdict(registered.input_ref), "input_hash": registered.input_ref.sha256,
                "max_output_tokens": value["max_output_tokens"], "timeout_seconds": value["timeout_seconds"]}
        from devflow.agent.role_instructions import role_instruction
        return step, dict(expected_output_schema=role_instruction(request.role).expected_schema,
            basis=basis, input_token_bound=measurement["input_tokens"], counter_version=measurement["counter_version"])

    async def test_original_ordinals_replay_at_limit_without_new_material_or_io(self):
        first, second, extra = [self.role_request(name) for name in ("first", "second", "extra")]
        one, two = await self.prepare(first), await self.prepare(second)
        self.assertEqual((one.ordinal, two.ordinal), (1, 2))
        self.assertEqual((one.max_loops, two.max_loops), (2, 2))
        with self.db.snapshot() as connection:
            self.assertEqual(one.limits_ref, connection.execute(
                "SELECT config_hash FROM run_configurations WHERE run_id='loop'").fetchone()[0])
        before = self.counts()
        with patch.object(self.runtime, "_build", side_effect=AssertionError("limit built input")):
            limit = await self.prepare(extra)
        self.assertIsInstance(limit, ModelLoopLimit)
        self.assertEqual(limit.consumed_loops, 2)
        self.assertEqual(self.counts(), (2, 3, *before[2:]))
        self.rebuild_runtime()
        with patch.object(self.runtime, "_build", side_effect=AssertionError("replay built input")):
            self.assertEqual(await self.prepare(first), one)
            self.assertEqual(await self.prepare(second), two)
            self.assertEqual(await self.prepare(extra), limit)
        self.assertEqual(self.counts(), (2, 3, *before[2:]))
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))

    async def test_last_slot_is_atomic_for_same_and_distinct_requests(self):
        await self.prepare(self.role_request("first"))
        left, right = self.role_request("left"), self.role_request("right")
        left_input, right_input = self.registered_arguments(left), self.registered_arguments(right)
        barrier = threading.Barrier(3)

        def register(request, arguments):
            barrier.wait(10)
            return self.gateway.register_logical_step(self.identity, request, arguments[0], **arguments[1])

        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(register, request, arguments) for request, arguments in (
                (left, left_input), (left, left_input), (right, right_input))]
            results = [future.result(30) for future in futures]
        self.assertEqual(results[0], results[1])
        self.assertEqual(sum(isinstance(item, PreparedLogicalModel) for item in (results[0], results[2])), 1)
        self.assertEqual(sum(isinstance(item, ModelLoopLimit) for item in (results[0], results[2])), 1)
        self.assertEqual(self.counts()[:3], (2, 3, 0))

    async def test_receipt_and_step_rollback_together(self):
        request = self.role_request("failed")
        step, arguments = self.registered_arguments(request)
        before = self.counts()
        original = SqliteUnitOfWork.store_receipt

        def fail(tx, scope, *args, **kwargs):
            result = original(tx, scope, *args, **kwargs)
            if scope == "logical_step:loop":
                raise RuntimeError("after actual receipt insert")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", fail):
            with self.assertRaisesRegex(RuntimeError, "actual receipt"):
                self.gateway.register_logical_step(self.identity, request, step, **arguments)
        self.assertEqual(self.counts(), before)
        result = self.gateway.register_logical_step(self.identity, request, step, **arguments)
        self.assertEqual(result.ordinal, 1)

    async def test_actual_commit_failure_rolls_back_receipt_and_step_and_faults(self):
        request = self.role_request("failed_commit")
        step, arguments = self.registered_arguments(request)
        before = self.counts()
        def fail(tx):
            # The deferred FK violation is detected by SQLite's actual COMMIT.
            tx.execute("PRAGMA defer_foreign_keys=ON")
            tx.execute("INSERT INTO budget_accounts(run_id) VALUES('missing_run')")
            return original(tx)
        original = SqliteUnitOfWork.commit
        with patch.object(SqliteUnitOfWork, "commit", fail):
            with self.assertRaises(sqlite3.IntegrityError):
                self.gateway.register_logical_step(self.identity, request, step, **arguments)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.gateway._closed)

    async def test_cancelled_and_superseded_steps_are_not_refunded(self):
        requests = [self.role_request(name) for name in ("one", "two", "three")]
        steps = [await self.prepare(request) for request in requests[:2]]
        with self.db.transaction() as tx:
            for prepared, status in zip(steps, ("cancelled", "superseded")):
                tx.execute("UPDATE model_steps SET status=? WHERE id=?", (status, prepared.step.model_step_id))
            tx.commit()
        self.assertIsInstance(await self.prepare(requests[2]), ModelLoopLimit)
        self.assertEqual(await self.prepare(requests[0]), steps[0])

    async def test_old_entry_cannot_bypass_limit_and_fresh_source_is_required(self):
        request = self.role_request("one")
        step, arguments = self.registered_arguments(request)
        before = self.counts()
        with self.assertRaisesRegex(AdmissionDenied, "LOGICAL_MODEL_PREPARATION_REQUIRED"):
            self.gateway.register_step(self.identity, request.request_id, step, role=request.role, **arguments)
        with self.assertRaisesRegex(AdmissionDenied, "LOGICAL_MODEL_PREPARATION_REQUIRED"):
            await self.runtime.prepare_model_step(self.identity, request)
        with self.assertRaisesRegex(AdmissionDenied, "ROLE_REQUEST_MISMATCH"):
            await self.prepare(replace(request, purpose_ref="foreign"))
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id='loop'")
            tx.commit()
        with self.assertRaises(AdmissionDenied):
            await self.prepare(request)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_at_limit_still_checks_current_role_and_control(self):
        await self.prepare(self.role_request("one"))
        await self.prepare(self.role_request("two"))
        actor = self.role_request("actor", role="actor")
        extra = self.role_request("extra")
        before = self.counts()
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_STEP_REQUIRED"):
            await self.prepare(actor)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET pause_status='paused' WHERE id='loop'")
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await self.prepare(extra)
        self.assertEqual(self.counts(), before)

    async def test_revoked_provider_cannot_record_new_limit_but_original_receipt_replays(self):
        first, second, extra = [self.role_request(name) for name in ("first", "second", "extra")]
        original = await self.prepare(first)
        await self.prepare(second)
        self.configurations.revoke(self.binding.config_id, expected_version=self.binding.config_version)
        before = self.counts()
        with patch.object(self.runtime, "_build", side_effect=AssertionError("revoked source built context")):
            with self.assertRaisesRegex(AdmissionDenied, "PROVIDER_BINDING_REVOKED"):
                await self.prepare(extra)
            self.assertEqual(await self.prepare(first), original)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_corrupt_original_receipt_closes_shared_health(self):
        request = self.role_request("one")
        await self.prepare(request)
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='logical_step:loop'")
            tx.commit()
        with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
            await self.prepare(request)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.gateway._closed)

    async def test_missing_receipt_and_type_substitution_never_recount(self):
        request = self.role_request("one")
        prepared = await self.prepare(request)
        with self.db.transaction() as tx:
            row = dict(tx.execute("SELECT * FROM command_receipts WHERE scope='logical_step:loop'").fetchone())
        wrong = loads(row["response_body"])
        wrong["preparation"]["identity"]["execution_epoch"] = True
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body=? WHERE scope='logical_step:loop'",
                       (canonical_bytes(wrong).decode(),))
            tx.commit()
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
                self.gateway.logical_steps.prior(tx, self.identity, request)
        with self.db.transaction() as tx:
            tx.execute("DELETE FROM command_receipts WHERE scope='logical_step:loop'")
            tx.commit()
        with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
            await self.prepare(request)
        self.assertEqual(self.counts()[:3], (1, 0, 0))
        self.assertEqual(prepared.ordinal, 1)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    async def test_changed_prepared_input_conflicts_without_charging_again(self):
        request = self.role_request("one")
        step, arguments = self.registered_arguments(request)
        result = self.gateway.register_logical_step(self.identity, request, step, **arguments)
        changed = deepcopy(step)
        changed["timeout_seconds"] += 1
        with self.assertRaises(IdempotencyConflict):
            self.gateway.register_logical_step(self.identity, request, changed, **arguments)
        self.assertEqual(await self.prepare(request), result)
        self.assertEqual(self.counts()[:3], (1, 1, 0))
        self.assertEqual(self.health.snapshot().status, "healthy")
