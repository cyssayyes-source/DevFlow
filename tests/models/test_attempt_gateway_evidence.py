"""New-envelope stream evidence through A76's actual Gateway and accounting.

Run/role origins and the checkpoint callback retain A76's explicit fixture
boundary. No production logical root, role publication or Run terminal result
is claimed. Both installed ChatModels run only against local HTTP transports.
"""

import asyncio
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import unittest
from unittest.mock import patch

import httpx

from contracts.accounting_events_v1 import encode_accounting_event
from contracts.model_attempt_v1 import encode_attempt_document, validate_attempt_result
from contracts.validation import loads
from devflow.agent.role_output import RoleOutputError
from devflow.agent.role_output_attempt import prepare_attempt_role_output
from devflow.agent.role_output_v2 import prepare_generic_role_output
from devflow.runtime.model_dispatch import GenericModelDispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.tools.validation import canonical_bytes
from tests.models.streaming_fixtures import WireStream, chunks
from tests.runtime import test_attempt_gateway as support
from tests.runtime import test_sources_v2 as source_support


setUpModule = support.setUpModule


class _HeldStreamTransport(httpx.AsyncBaseTransport):
    def __init__(self, owner):
        self.owner = owner
        self.closes = 0

    async def handle_async_request(self, request):
        owner = self.owner
        owner.f.sent.append(request)
        text = canonical_bytes({"kind": "step_candidate", "rationale": "Original stream completed.",
                                "evidence_ids": []}).decode()
        complete = owner.mode == "complete" or owner.provider_id == "deepseek"
        frames = chunks(owner.provider_id, text=text, complete=complete, done=owner.mode == "complete")
        wire = WireStream(frames)
        owner.wires.append(wire)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=wire)

    async def aclose(self):
        self.owner.f.close_entered.set()
        await self.owner.f.close_release.wait()
        self.closes += 1


class AttemptGatewayEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def setup_gateway(self, provider_id):
        self.provider_id, self.mode, self.wires, self.checkpoints = provider_id, "partial", [], []
        self.gateways = []
        self.f = support.AttemptGatewayTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.make_gateway = self.make_gateway
        configure = support.support.AttemptDispatchTests.configure_loop
        build = source_support.GenericSourceTests.build

        def configure_provider(fixture):
            configure(fixture, provider_id)

        def build_stream(fixture, *args, **kwargs):
            return build(fixture, *args, **(kwargs | {"streaming": True}))

        # Select fixture variants before their immutable source/spec preparation.
        # No production constructor, validator, transport or timeout is patched.
        with patch.object(support.support.AttemptDispatchTests, "configure_loop", configure_provider), \
                patch.object(source_support.GenericSourceTests, "build", build_stream):
            self.f.setUp()
        self.addAsyncCleanup(self.drain_gateways)

    async def drain_gateways(self):
        self.f.close_release.set()
        for gateway in self.gateways:
            gateway.stop_all()
        for gateway in self.gateways:
            self.assertTrue(await gateway.drain(5))

    def make_gateway(self, *, protocol=ModelProtocol.ATTEMPT_V1):
        f = self.f
        s = f.s
        base = f.f.make_dispatch(streaming=True)

        def transport(spec):
            self.assertTrue(spec.document()["streaming"])
            value = _HeldStreamTransport(self)
            f.f.transports.append(value)
            return value

        async def checkpoint(identity, step):
            self.assertEqual((identity, step), (s.identity, f.step))
            self.checkpoints.append((identity, step))

        dispatch = GenericModelDispatch(s.sources, artifacts_factory=base.artifacts_factory,
            credentials_factory=base.credentials_factory, http_transport_factory=transport)
        gateway = ModelGateway(s.db, s.scheduler, s.store, dispatch.factory,
            protocol=protocol, provider_check=dispatch.check, source_check=s.sources.source_check,
            tool_check=s.sources.tool_check, checkpoint_check=checkpoint, clock=lambda: s.now,
            jitter=lambda: 0, retirement_timeout=0.05)
        self.gateways.append(gateway)
        return gateway

    def attempt(self, attempt_id):
        with self.f.s.db.snapshot() as reader:
            return dict(reader.execute("SELECT * FROM model_attempts WHERE id=?", (attempt_id,)).fetchone())

    def assert_unpublished(self):
        f, s = self.f, self.f.s
        with s.db.snapshot() as reader:
            for table in ("role_candidates", "role_tool_groups", "role_tool_mappings", "tool_calls"):
                self.assertEqual(reader.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(reader.execute("SELECT result_message_id FROM runs WHERE id=?", (s.identity.run_id,)).fetchone()[0], None)
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (s.identity.run_id,)).fetchone()[0], 1)
            self.assertIsNone(reader.execute("SELECT 1 FROM run_events WHERE run_id=? AND type='run.finished'",
                                             (s.identity.run_id,)).fetchone())
            self.assertEqual(reader.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (s.identity.run_id,)).fetchone()[0], 1)
            self.assertEqual(reader.execute("SELECT count(*) FROM command_receipts WHERE scope=?",
                                            ("logical_step:" + s.identity.run_id,)).fetchone()[0], 1)
        self.assertEqual(f.accounting()["consumed"]["logical_steps"], 1)

    def assert_accounting_events(self):
        f, s = self.f, self.f.s
        with s.db.snapshot() as reader:
            rows = reader.execute("SELECT * FROM run_events WHERE run_id=? ORDER BY seq", (s.identity.run_id,)).fetchall()
        self.assertEqual([row["seq"] for row in rows], list(range(1, len(rows) + 1)))
        events = []
        for row in rows:
            self.assertNotEqual(row["type"], "budget.updated")
            if row["type"] != "accounting.updated":
                continue
            event = {key: row[key] for key in ("schema_version", "type", "run_id", "seq", "run_version", "occurred_at")}
            event["payload"] = loads(row["payload"])
            encode_accounting_event(event)
            self.assertEqual(event["schema_version"], 3)
            self.assertEqual(event["payload"]["consumed"]["logical_steps"], 1)
            events.append(event)
        self.assertTrue(events)
        self.assertEqual(events[-1]["payload"], f.accounting())
        return events

    def read_artifact(self, reference):
        s = self.f.s
        with s.db.snapshot() as reader:
            row = reader.execute("SELECT run_id,content_hash,size,classification FROM artifacts WHERE id=?",
                                 (reference["artifact_id"],)).fetchone()
        self.assertEqual(tuple(row), (s.identity.run_id, reference["sha256"], reference["size_bytes"], "restricted_raw"))
        return s.store.read_internal(ArtifactRef(**reference), run_id=s.identity.run_id)

    def assert_partial(self, row, *, cancelled):
        request, result = loads(row["request"]), loads(row["result"])
        validate_attempt_result(result, request=request)
        self.assertEqual(result["contract_version"], "model-attempt.v1")
        self.assertEqual(result["attempt_no"], 1)
        self.assertEqual(row["status"], "unknown" if cancelled else "failed")
        self.assertEqual(result["status"], "cancelled" if cancelled else "failed")
        self.assertEqual(result["error_code"], "MODEL_CANCELLED" if cancelled else "MODEL_STREAM_INCOMPLETE")
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["continuation_ref"])
        self.assertIsNotNone(row["local_retirement_ref"])
        evidence = loads(self.read_artifact(result["response_ref"]))
        self.assertNotIn("message", evidence)
        self.assertEqual(self.read_artifact(evidence["transport"]["raw_ref"]), b"".join(self.wires[0].frames))
        self.assertTrue(self.wires[0].closed)
        if cancelled or self.provider_id == "deepseek":
            self.assertEqual(result["usage"]["measurement_quality"], "measured")
            self.assertEqual(row["charged_tokens"], 120)
        else:
            self.assertEqual(result["usage"]["measurement_quality"], "unknown")
            self.assertIsNone(result["usage"]["input_tokens"])
            self.assertEqual(row["charged_tokens"], row["reserved_tokens"])
        self.assertEqual(self.f.accounting()["reserved"], {"tokens": 0, "active_seconds": 0})
        return request, result

    async def check_retry(self, provider_id):
        self.setup_gateway(provider_id)
        f, s = self.f, self.f.s
        original = await f.gateway.request_once(s.identity, f.step)
        self.assertEqual((original.kind, original.error_code), ("retry_wait", "MODEL_STREAM_INCOMPLETE"))
        first = self.attempt(original.attempt_id)
        first_request, partial = self.assert_partial(first, cancelled=False)
        self.assertIsNotNone(first["retry_at"])
        self.assertEqual(first["retry_ref"], original.retry_ref)
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_RESPONSE_NOT_ADOPTED"):
            f.gateway.decision_source(s.identity, original)
        self.assert_unpublished()
        self.assert_accounting_events()
        before = f.facts()
        f.gateway.stop_all()
        self.assertTrue(await f.gateway.drain(5))
        f.gateway = self.make_gateway()
        self.assertEqual(await f.gateway.request_once(s.identity, f.step), original)
        self.assertFalse(f.gateway.retry_ready(s.identity, f.step, original))
        self.assertEqual(f.facts(), before)
        self.assertEqual(len(self.checkpoints), 2)
        s.now = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        self.assertTrue(f.gateway.retry_ready(s.identity, f.step, original))
        self.mode = "complete"
        accepted = await f.gateway.request_once(s.identity, f.step)
        self.assertEqual(accepted.kind, "accepted", accepted)
        second = self.attempt(accepted.attempt_id)
        request, result = loads(second["request"]), loads(second["result"])
        validate_attempt_result(result, request=request)
        self.assertEqual(request["attempt_no"], 2)
        self.assertEqual(request["step"]["input_ref"], first_request["step"]["input_ref"])
        self.assertEqual(request["step"]["input_hash"], first_request["step"]["input_hash"])
        self.assertEqual(request["step"]["model_step_id"], first_request["step"]["model_step_id"])
        self.assertGreater(request["step"]["expected_step_version"], first_request["step"]["expected_step_version"])
        self.assertEqual(self.attempt(original.attempt_id), first)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["response_complete"])
        self.assertIsNotNone(second["local_retirement_ref"])
        self.assertEqual(second["charged_tokens"], 120)
        role, expected_schema, source = f.gateway.decision_source(s.identity, accepted)
        arguments = dict(role=role, expected_schema=expected_schema, source=source, current_basis=source.basis,
            request=request, response_ref=result["response_ref"], response_bytes=self.read_artifact(result["response_ref"]),
            known_evidence_ids=frozenset())
        candidate = prepare_attempt_role_output(**arguments)
        self.assertEqual(candidate.kind, "step_candidate")
        self.assertEqual(candidate.request_sha256, sha256(encode_attempt_document("ModelAttemptRequest", request)).hexdigest())
        with self.assertRaises(RoleOutputError):
            prepare_generic_role_output(**arguments)
        with self.assertRaises(RoleOutputError):
            prepare_attempt_role_output(**(arguments | {"request": first_request, "response_ref": partial["response_ref"],
                "response_bytes": self.read_artifact(partial["response_ref"]),
                "source": replace(source, attempt_id=original.attempt_id, response_ref=partial["response_ref"]["artifact_id"])}))
        self.assert_unpublished()
        account = f.accounting()
        self.assertEqual(account["consumed"]["model_attempts"], 2)
        self.assertEqual(account["consumed"]["tokens"], first["charged_tokens"] + second["charged_tokens"])
        self.assert_accounting_events()
        before = f.facts()
        f.gateway.stop_all()
        self.assertTrue(await f.gateway.drain(5))
        f.gateway = self.make_gateway()
        self.assertEqual(await f.gateway.request_once(s.identity, f.step), accepted)
        self.assertEqual(f.gateway.decision_source(s.identity, accepted), (role, expected_schema, source))
        self.assertEqual(f.facts(), before)
        self.assertEqual(len(self.checkpoints), 3)
        self.assertEqual((len(f.sent), len(f.f.credentials.bindings)), (2, 2))
        self.assertEqual([transport.closes for transport in f.f.transports], [1, 1])
        self.assertTrue(all(wire.closed for wire in self.wires))

    async def check_close_cancellation(self, provider_id):
        self.setup_gateway(provider_id)
        self.mode = "complete"
        f, s = self.f, self.f.s
        f.close_release.clear()
        waiter = asyncio.create_task(f.gateway.request_once(s.identity, f.step))
        try:
            await asyncio.wait_for(f.close_entered.wait(), 15)
            self.assertTrue(self.wires[0].closed)
            self.assertGreater(f.accounting()["reserved"]["tokens"], 0)
            f.gateway.signal_stop(s.identity)
            await asyncio.sleep(0)
            f.gateway.signal_stop(s.identity)
            self.assertFalse(await f.gateway.drain_run(s.identity, 0.02))
            outcome = await asyncio.wait_for(asyncio.shield(waiter), 5)
            self.assertEqual((outcome.kind, outcome.error_code), ("unavailable", "MODEL_RETIREMENT_UNVERIFIED"))
            pending = self.attempt(outcome.attempt_id)
            self.assertEqual(pending["status"], "unknown")
            self.assertIsNone(pending["local_retirement_ref"])
            self.assertIsNone(pending["result"])
            self.assertEqual(f.f.transports[0].closes, 0)
            self.assertGreater(f.accounting()["reserved"]["tokens"], 0)
            with s.db.snapshot() as reader:
                self.assertEqual(reader.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 0)
            before = f.facts()
            self.assertFalse(await f.gateway.drain_run(s.identity, 0.02))
            self.assertEqual(f.facts(), before)
        finally:
            f.close_release.set()
            await asyncio.gather(waiter, return_exceptions=True)
        outcome = await waiter
        self.assertNotEqual(outcome.kind, "accepted")
        self.assertTrue(await f.gateway.drain_run(s.identity, 5))
        row = self.attempt(outcome.attempt_id)
        self.assert_partial(row, cancelled=True)
        self.assertIsNone(row["retry_ref"])
        self.assertIsNone(row["retry_at"])
        with s.db.snapshot() as reader:
            step = reader.execute("SELECT * FROM model_steps WHERE id=?", (f.step.model_step_id,)).fetchone()
            self.assertIsNone(step["accepted_attempt_id"])
            self.assertIsNone(step["response_ref"])
            self.assertEqual(reader.execute("SELECT count(*) FROM model_usage_evidence WHERE attempt_id=?", (row["id"],)).fetchone()[0], 1)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_retirements WHERE attempt_id=?", (row["id"],)).fetchone()[0], 1)
        self.assert_unpublished()
        self.assertEqual(f.accounting()["consumed"]["tokens"], 120)
        self.assert_accounting_events()
        before = f.facts()
        f.gateway.signal_stop(s.identity)
        self.assertTrue(await f.gateway.drain_run(s.identity, 5))
        self.assertEqual(f.facts(), before)
        self.assertEqual((len(f.sent), len(f.f.credentials.bindings), len(self.checkpoints)), (1, 1, 1))
        self.assertEqual([transport.closes for transport in f.f.transports], [1])

    async def test_openai_partial_retires_retries_same_step_and_prepares_only_accepted_role(self):
        await self.check_retry("openai")

    async def test_deepseek_missing_done_retires_measured_usage_and_retries_same_step(self):
        await self.check_retry("deepseek")

    async def test_openai_received_usage_waits_for_original_client_close_before_settlement(self):
        await self.check_close_cancellation("openai")

    async def test_deepseek_received_usage_waits_for_original_client_close_before_settlement(self):
        await self.check_close_cancellation("deepseek")


if __name__ == "__main__":
    unittest.main()
