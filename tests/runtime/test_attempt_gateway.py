"""Explicit new Gateway over real sources/receipts and offline ChatModels.

Run, role origin and optional pre-101 history are storage fixtures. The checkpoint
callback is a fixed prepared-step boundary, not the production RunGraph owner.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict
from functools import partial
import sqlite3
import threading
import unittest
from unittest.mock import patch

import httpx

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import ContractError, loads
from devflow.agent.role_output import role_output_schema
from devflow.agent.role_instructions import role_instruction
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.repositories.accounting import read_loop_accounting
from devflow.runtime.model_dispatch import GenericModelDispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.common.errors import StorageError
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_attempt_dispatch as support


setUpModule = support.setUpModule


class AttemptGatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = support.AttemptDispatchTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.setUp()
        original = support.insert_loop_run
        with patch.object(support, "insert_loop_run", partial(original,
                graph_version=LOGICAL_RUN_GRAPH_VERSION, state_schema_version=LOGICAL_RUN_STATE_VERSION)):
            self.f.configure_loop()
        self.s = self.f.f
        self.response_kind, self.sent = "complete", []
        self.body_entered, self.body_release = asyncio.Event(), asyncio.Event()
        self.close_entered, self.close_release = asyncio.Event(), asyncio.Event()
        self.close_release.set()
        self.gateway = self.make_gateway()
        self.addAsyncCleanup(self.cleanup)
        self.role = ModelRoleRequest("generic_one", "actor", self.s.trigger_id)
        context = self.s.build(exposure=self.s.expose(tools=()))
        registered = self.s.register(context)
        instruction = role_instruction("actor")
        publication = self.s.store.publish_raw(self.s.identity.run_id, instruction.content)
        spec = self.s.dispatches[context.assembly_sha256]
        with self.s.db.transaction() as tx:
            tx.execute("INSERT INTO agent_configurations VALUES(?,'{}','{}',?)",
                       (self.s.identity.run_id, self.s.now.isoformat()))
            SqliteArtifactRegistry(self.s.db).register(tx, publication, kind="context_instruction", created_at=self.s.now.isoformat())
            tx.execute("INSERT INTO agent_role_configurations VALUES(?,?,?,?,?,?,?,?,?)",
                (self.s.identity.run_id, "actor", spec.content.decode(), spec.sha256, publication.reference.artifact_id,
                 instruction.sha256, instruction.version, instruction.expected_schema, self.s.now.isoformat()))
            tx.execute("INSERT INTO agent_role_requests VALUES(?,?,?,?,?,?,?,?,?,?)",
                (self.role.request_id, self.s.identity.run_id, self.role.role,
                 canonical_bytes(asdict(self.s.identity)).decode(), '{"fixture":"original role origin"}',
                 self.role.purpose_ref, None, 0, 0, self.s.now.isoformat()))
            tx.commit()
        step = self.s.request(context, registered)
        step["model_step_id"] = self.role.request_id
        self.preparation = self.gateway.register_logical_step(self.s.identity, self.role, step,
            expected_output_schema=role_output_schema("actor"), basis=self.s.basis(context),
            input_token_bound=context.measurement.input_tokens, counter_version=context.measurement.counter_version)
        self.step = self.preparation.step

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def make_gateway(self, *, protocol=ModelProtocol.ATTEMPT_V1):
        base = self.f.make_dispatch()
        owner = self

        class Transport(httpx.AsyncBaseTransport):
            def __init__(self):
                self.closes = 0

            async def handle_async_request(self, request):
                owner.sent.append(request)
                if owner.response_kind == "blocked":
                    owner.body_entered.set()
                    await owner.body_release.wait()
                if owner.response_kind == "retry":
                    return httpx.Response(429, headers={"Retry-After": "2"},
                        json={"error": {"message": "offline rate limit", "type": "rate_limit_error"}})
                result = {"status": "completed", "output": [{"type": "message", "role": "assistant",
                    "status": "completed", "content": [{"type": "output_text", "text": "original response"}]}]}
                if owner.response_kind != "no_usage":
                    result["usage"] = {"input_tokens": 13, "output_tokens": 7}
                return httpx.Response(200, json=result)

            async def aclose(self):
                owner.close_entered.set()
                await owner.close_release.wait()
                self.closes += 1

        def transport(spec):
            value = Transport()
            self.f.transports.append(value)
            return value

        async def checkpoint(identity, prepared):
            self.assertEqual(identity, self.s.identity)
            self.assertEqual(prepared, self.step)

        dispatch = GenericModelDispatch(self.s.sources, artifacts_factory=base.artifacts_factory,
            credentials_factory=base.credentials_factory, http_transport_factory=transport)
        return ModelGateway(self.s.db, self.s.scheduler, self.s.store, dispatch.factory,
            protocol=protocol, provider_check=dispatch.check, source_check=self.s.sources.source_check,
            tool_check=self.s.sources.tool_check, checkpoint_check=checkpoint,
            clock=lambda: self.s.now, jitter=lambda: 0, retirement_timeout=0.05)

    async def cleanup(self):
        self.body_release.set()
        self.close_release.set()
        self.gateway.stop_all()
        self.assertTrue(await self.gateway.drain(10))

    def facts(self):
        with self.s.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def accounting(self):
        with self.s.db.snapshot() as reader:
            return read_loop_accounting(reader, self.s.identity.run_id)

    async def test_completed_request_rebuild_reuses_original_response_and_count(self):
        result = await self.gateway.request_once(self.s.identity, self.step)
        self.assertEqual(result.kind, "accepted", result)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(self.accounting()["consumed"]["model_attempts"], 1)
        self.assertEqual(self.accounting()["consumed"]["tokens"], 20)
        self.assertEqual(self.accounting()["reserved"], {"tokens": 0, "active_seconds": 0})
        with self.s.db.snapshot() as reader:
            attempt = reader.execute("SELECT * FROM model_attempts WHERE run_id=?", (self.s.identity.run_id,)).fetchone()
            request, output = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_result(output, request=request)
            self.assertEqual(request["contract_version"], "model-attempt.v1")
            self.assertIsNotNone(attempt["local_retirement_ref"])
        before = self.facts()
        self.gateway = self.make_gateway()
        self.assertEqual(await self.gateway.request_once(self.s.identity, self.step), result)
        self.assertEqual(self.facts(), before)
        self.assertEqual((len(self.sent), len(self.f.credentials.bindings), self.f.transports[0].closes), (1, 1, 1))

    def seed_retired_history(self, count=100):
        # Exact retired storage history, not 100 network calls or a production recovery.
        with self.s.db.transaction() as tx:
            row = tx.execute("SELECT * FROM model_steps WHERE id=?", (self.step.model_step_id,)).fetchone()
            for number in range(1, count + 1):
                request = {"contract_version": "model-attempt.v1", "step": loads(row["request"]),
                    "attempt_id": f"history_{number}", "attempt_no": number,
                    "execution_epoch": self.s.identity.execution_epoch, "request_id": f"history_request_{number}",
                    "budget_reservation_id": f"history_reservation_{number}", "credential_ref": self.s.binding.credential_ref}
                validate_attempt_request(request)
                tx.execute("INSERT INTO model_attempts(id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,"
                    "request_id,request,status,reserved_tokens,reserved_seconds,reserved_at) "
                    "VALUES(?,?,?,?,?,?,?,?,'failed',0,0,?)",
                    (request["attempt_id"], self.s.identity.run_id, row["id"], number, self.s.identity.execution_epoch,
                     self.s.scheduler.worker_id, request["request_id"], canonical_bytes(request).decode(), self.s.now.isoformat()))
                tx.execute("INSERT INTO model_retirements VALUES(?,?,?,?,1,1,?)",
                    (f"history_retirement_{number}", request["attempt_id"], self.s.identity.execution_epoch,
                     self.s.scheduler.worker_id, self.s.now.isoformat()))
                result = self.gateway._fallback(request, "MODEL_RATE_LIMITED", unsent=True)
                result.update(status="failed", finish_reason="error")
                validate_attempt_result(result, request=request)
                tx.execute("UPDATE model_attempts SET local_retirement_ref=?,local_finished_at=?,retry_at=?,retry_ref=?,"
                    "error_code='MODEL_RATE_LIMITED',result=?,usage=?,measurement_quality='measured' WHERE id=?",
                    (f"history_retirement_{number}", self.s.now.isoformat(), self.s.now.isoformat(), f"history_retry_{number}",
                     canonical_bytes(result).decode(), canonical_bytes(result["usage"]).decode(), request["attempt_id"]))
            tx.execute("UPDATE budget_accounts SET model_attempts=? WHERE run_id=?", (count, self.s.identity.run_id))
            tx.execute("UPDATE model_steps SET status='retry_wait' WHERE id=?", (self.step.model_step_id,))
            tx.commit()

    async def test_attempt_101_retry_keeps_one_logical_loop_and_original_backoff(self):
        self.seed_retired_history()
        self.response_kind = "retry"
        result = await self.gateway.request_once(self.s.identity, self.step)
        self.assertEqual(result.kind, "retry_wait", result)
        with self.s.db.snapshot() as reader:
            row = reader.execute("SELECT * FROM model_attempts WHERE id=?", (result.attempt_id,)).fetchone()
            original_request, retry_at = loads(row["request"]), row["retry_at"]
            self.assertEqual(original_request["attempt_no"], 101)
            self.assertIsNotNone(row["local_retirement_ref"])
        before = self.facts()
        self.gateway = self.make_gateway()
        self.assertEqual(await self.gateway.request_once(self.s.identity, self.step), result)
        self.assertFalse(self.gateway.retry_ready(self.s.identity, self.step, result))
        self.assertEqual(self.facts(), before)
        self.s.now = self.s.now.fromisoformat(retry_at.replace("Z", "+00:00"))
        self.assertTrue(self.gateway.retry_ready(self.s.identity, self.step, result))
        self.response_kind = "complete"
        accepted = await self.gateway.request_once(self.s.identity, self.step)
        self.assertEqual(accepted.kind, "accepted", accepted)
        with self.s.db.snapshot() as reader:
            latest = reader.execute("SELECT request FROM model_attempts WHERE id=?", (accepted.attempt_id,)).fetchone()
            self.assertEqual(loads(latest[0])["attempt_no"], 102)
            self.assertEqual(loads(latest[0])["step"]["input_ref"], original_request["step"]["input_ref"])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(self.accounting()["consumed"]["model_attempts"], 102)
        self.assertEqual((len(self.sent), len(self.f.credentials.bindings)), (2, 2))

    async def test_cancelled_passive_waiter_keeps_cleanup_and_reservations_until_close(self):
        self.response_kind = "blocked"
        self.close_release.clear()
        waiter = asyncio.create_task(self.gateway.request_once(self.s.identity, self.step))
        await asyncio.wait_for(self.body_entered.wait(), 10)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        await asyncio.wait_for(self.close_entered.wait(), 5)
        self.gateway.signal_stop(self.s.identity)
        self.assertFalse(await self.gateway.drain_run(self.s.identity, 0.02))
        with self.s.db.snapshot() as reader:
            self.assertIsNone(reader.execute("SELECT local_retirement_ref FROM model_attempts").fetchone()[0])
            self.assertIsNotNone(reader.execute("SELECT 1 FROM workspace_claims WHERE run_id=?", (self.s.identity.run_id,)).fetchone())
        self.assertGreater(self.accounting()["reserved"]["tokens"], 0)
        self.close_release.set()
        self.assertTrue(await self.gateway.drain_run(self.s.identity, 10))
        with self.s.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)
            self.assertIsNone(reader.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
            self.assertIsNone(reader.execute("SELECT retry_ref FROM model_attempts").fetchone()[0])
        self.assertEqual(self.accounting()["reserved"], {"tokens": 0, "active_seconds": 0})
        self.assertEqual((len(self.sent), self.f.transports[0].closes), (1, 1))

    async def test_missing_usage_late_evidence_changes_only_original_charge_once(self):
        self.response_kind = "no_usage"
        result = await self.gateway.request_once(self.s.identity, self.step)
        self.assertEqual(result.kind, "accepted", result)
        charge = self.accounting()["consumed"]["tokens"]
        self.assertGreater(charge, 20)
        usage = {"input_tokens": 13, "output_tokens": 7, "cached_input_tokens": 0, "measurement_quality": "measured"}
        self.gateway.record_usage(result.attempt_id, "late_bill", revision=2, usage=usage)
        before = self.facts()
        self.gateway.record_usage(result.attempt_id, "late_bill", revision=2, usage=usage)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.accounting()["consumed"]["tokens"], 20)
        self.assertEqual((len(self.sent), self.accounting()["consumed"]["logical_steps"]), (1, 1))

    async def test_old_protocol_and_missing_receipt_refuse_before_factory(self):
        old = self.make_gateway(protocol=ModelProtocol.GENERIC_V2)
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_LIMITS_PROTOCOL_MISMATCH"):
            await old.request_once(self.s.identity, self.step)
        self.assertEqual(self.facts(), before)
        with self.s.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=?",
                       ("logical_step:" + self.s.identity.run_id,))
            tx.commit()
        before = self.facts()
        with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
            await self.gateway.request_once(self.s.identity, self.step)
        self.assertEqual(self.facts(), before)
        self.assertEqual((self.sent, self.f.credentials.bindings, self.f.transports), ([], [], []))

    async def test_new_request_result_and_artifact_cannot_enter_old_protocol(self):
        result = await self.gateway.request_once(self.s.identity, self.step)
        self.assertEqual(result.kind, "accepted", result)
        with self.s.db.snapshot() as reader:
            row = reader.execute("SELECT request,result FROM model_attempts WHERE id=?", (result.attempt_id,)).fetchone()
        request, output = loads(row["request"]), loads(row["result"])
        old = self.make_gateway(protocol=ModelProtocol.GENERIC_V2)
        for kind, value in (("ModelAttemptRequest", request), ("ModelAttemptResult", output)):
            with self.subTest(kind=kind), self.assertRaises((AdmissionDenied, ContractError)):
                old._validate(kind, value)
        foreign = deepcopy(output)
        foreign["attempt_no"] += 1
        with self.assertRaises(ContractError):
            self.gateway._verify_result(request, foreign)
        self.assertEqual(len(self.sent), 1)

    async def test_actual_accounting_event_failure_rolls_back_attempt_and_step_cas(self):
        with self.s.db.transaction() as tx:
            tx.execute("CREATE TRIGGER fail_attempt_event BEFORE INSERT ON run_events WHEN NEW.schema_version=3 "
                       "BEGIN SELECT RAISE(ABORT,'injected attempt event failure'); END")
            tx.commit()
        before = self.facts()
        with self.assertRaises(sqlite3.IntegrityError):
            await self.gateway.request_once(self.s.identity, self.step)
        self.assertEqual(self.facts(), before)
        self.assertEqual((self.sent, self.f.credentials.bindings, self.f.transports), ([], [], []))
        with self.s.db.transaction() as tx:
            tx.execute("DROP TRIGGER fail_attempt_event")
            tx.commit()
        self.assertEqual((await self.gateway.request_once(self.s.identity, self.step)).kind, "accepted")
        self.assertEqual(self.accounting()["consumed"]["model_attempts"], 1)

    async def test_concurrent_reservations_and_original_send_fence_keep_one_attempt(self):
        barrier = threading.Barrier(2)

        def reserve():
            barrier.wait(10)
            return self.gateway._reserve(self.s.identity, self.step)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(reserve) for _ in range(2)]
            outcomes = [future.result(30) for future in futures]
        request = next(value for value in outcomes if isinstance(value, dict))
        refused = next(value for value in outcomes if not isinstance(value, dict))
        self.assertEqual(refused.kind, "unavailable")
        self.assertEqual(self.accounting()["consumed"]["model_attempts"], 1)
        with self.s.db.transaction() as tx:
            tx.execute("UPDATE provider_configuration_heads SET revoked_at=? WHERE config_id=?",
                       (self.s.now.isoformat(), self.s.binding.config_id))
            tx.commit()
        result = await self.gateway._execute(self.s.identity, request, asyncio.Event())
        self.assertEqual(result.kind, "stale")
        self.assertEqual((self.sent, self.f.credentials.bindings), ([], []))
        self.assertEqual(self.accounting()["consumed"]["tokens"], 0)
        self.assertEqual(self.accounting()["reserved"], {"tokens": 0, "active_seconds": 0})
        with self.s.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)

    async def test_original_late_result_settles_after_epoch_replacement_without_adoption(self):
        self.response_kind = "blocked"
        waiter = asyncio.create_task(self.gateway.request_once(self.s.identity, self.step))
        await asyncio.wait_for(self.body_entered.wait(), 10)
        with self.s.db.transaction() as tx:
            tx.execute("UPDATE runs SET execution_epoch=execution_epoch+1,version=version+1 WHERE id=?",
                       (self.s.identity.run_id,))
            tx.commit()
        self.body_release.set()
        result = await asyncio.wait_for(waiter, 10)
        self.assertEqual(result.kind, "stale", result)
        with self.s.db.snapshot() as reader:
            attempt = reader.execute("SELECT * FROM model_attempts WHERE id=?", (result.attempt_id,)).fetchone()
            self.assertIsNotNone(attempt["local_retirement_ref"])
            self.assertIsNone(attempt["retry_ref"])
            self.assertIsNone(reader.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
        self.assertEqual(self.accounting()["consumed"]["tokens"], 20)
        self.assertEqual(self.accounting()["reserved"], {"tokens": 0, "active_seconds": 0})
        before = self.facts()
        self.assertEqual((await self.gateway.request_once(self.s.identity, self.step)).kind, "stale")
        self.assertEqual(self.facts(), before)
        self.assertEqual((len(self.sent), self.f.transports[0].closes), (1, 1))
