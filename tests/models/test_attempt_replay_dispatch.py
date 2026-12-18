"""Accepted attempt history through a second actual offline ChatModel send.

Run/role origins and prepared checkpoint verification use A76's explicit
fixture. This is not a logical root, tool execution or formal Run completion.
"""

import asyncio
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import unittest
from unittest.mock import patch

import httpx

from contracts.accounting_events_v1 import encode_accounting_event
from contracts.model_attempt_v1 import validate_attempt_result
from contracts.validation import loads
from devflow.agent.decisions import StepCandidate
from devflow.agent.role_output import role_output_schema
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.meter import ByteEstimatePolicy
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.models.attempt_providers import create_attempt_provider
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, GenericModelDispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.ports.context import CapacityPolicy
from devflow.runtime.ports.model import ModelBinding
from devflow.runtime.role_candidates import RoleCandidateContext, RoleCandidateService
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.tools.validation import canonical_bytes
from tests.models.provider_fixtures import Credentials, MemoryArtifacts, RESPONSES
from tests.runtime import test_attempt_gateway as support
from tests.runtime import test_sources_v2 as source_support


setUpModule = support.setUpModule


class _ReplayTransport(httpx.AsyncBaseTransport):
    def __init__(self, owner):
        self.owner, self.closes = owner, 0

    async def handle_async_request(self, request):
        owner = self.owner
        owner.sent.append(request)
        text = canonical_bytes({"kind": "step_candidate", "rationale": f"Accepted round {len(owner.sent)}.",
                                "evidence_ids": []}).decode()
        response = deepcopy(RESPONSES[owner.provider_id])
        if owner.provider_id == "openai":
            response["output"] = [response["output"][0], {
                "type": "message", "id": f"message_{len(owner.sent)}", "role": "assistant",
                "status": "completed", "content": [{"type": "output_text", "text": text}],
            }]
        else:
            response["choices"][0].update(finish_reason="stop", message={
                "role": "assistant", "content": text, "reasoning_content": "original-reasoning-state",
            })
        owner.responses.append(response)
        return httpx.Response(200, json=response)

    async def aclose(self):
        self.closes += 1


class AttemptReplayDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def setup_gateway(self, provider_id):
        self.provider_id = provider_id
        self.sent, self.responses, self.transports, self.gateways, self.checkpoints = [], [], [], [], []
        self.f = support.AttemptGatewayTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.make_gateway = self.make_gateway
        configure = support.support.AttemptDispatchTests.configure_loop

        def configure_provider(fixture):
            configure(fixture, provider_id)

        with patch.object(support.support.AttemptDispatchTests, "configure_loop", configure_provider), \
                patch.object(source_support.GenericSourceTests, "build", self.build_initial):
            self.f.setUp()
        self.addAsyncCleanup(self.drain_gateways)

    def build_initial(self, exposure):
        self.exposure = exposure
        s = self.f.s
        source = s.sources.acquire(s.run["id"], s.trigger_id, kind="trigger", server_now=s.now)
        unit = s.sources.prepare_unit(source, unit_id="trigger", ordinal=0, mandatory=True, server_now=s.now)
        return self.build_context("generic_one", (unit,), (source.source,))

    def build_context(self, identifier, units, sources, replay=None):
        s, exposure = self.f.s, self.exposure
        material = dict(s.sources.load_tool_material(s.run["id"], exposure.reference))
        replay_artifacts = {}
        if replay is not None:
            material.update(replay.tool_artifacts)
            replay_artifacts.update(replay.artifacts)
        binding = ModelBinding(s.binding.endpoint, s.binding.credential_ref, s.profile)
        provider = create_attempt_provider(binding, artifacts=MemoryArtifacts(), credentials=Credentials(),
                                           tool_artifacts=material)
        self.addAsyncCleanup(provider.aclose)
        policy = ByteEstimatePolicy(sha256(canonical_bytes(s.profile)).hexdigest(), "generic-test", 1, 1024, 32, 64)
        capacity = CapacityPolicy(20000, 19000, 100, 0)
        spec = FrozenModelDispatchSpec.create(run_id=s.run["id"], provider_binding=s.binding,
            model_binding=binding, role="actor", tool_catalog=s.catalog, tool_exposure_ref=asdict(exposure.reference),
            max_output_tokens=100, timeout_seconds=5, streaming=False, capacity=capacity, estimate_policy=policy)
        meter = GenericRequestMeter(provider, model_profile=s.profile, role="actor", tool_catalog=s.catalog,
            tool_exposure_ref=asdict(exposure.reference), tool_exposure_digest=exposure.snapshot.sha256,
            max_output_tokens=100, thinking=False, streaming=False, artifacts=replay_artifacts, policy=policy)
        context = GenericContextBuilder(meter, tool_exposure_ref=asdict(exposure.reference)).build(
            assembly_id=identifier, context={"run_id": s.run["id"], "workspace_id": s.run["workspace_id"],
                "execution_epoch": s.identity.execution_epoch, "based_input_seq": 0, "context_revision": 0},
            model_profile=s.profile, role="actor", units=units, sources=sources, exposure=exposure.snapshot,
            capacity=capacity, server_now=s.now)
        s.dispatches[context.assembly_sha256] = spec
        return context

    def make_gateway(self):
        f, s = self.f, self.f.s
        base = f.f.make_dispatch()

        def transport(spec):
            self.assertFalse(spec.document()["streaming"])
            value = _ReplayTransport(self)
            self.transports.append(value)
            return value

        async def checkpoint(identity, step):
            self.assertEqual((identity, step), (s.identity, f.step))
            self.checkpoints.append(step)

        dispatch = GenericModelDispatch(s.sources, artifacts_factory=base.artifacts_factory,
            credentials_factory=base.credentials_factory, http_transport_factory=transport)
        gateway = ModelGateway(s.db, s.scheduler, s.store, dispatch.factory,
            protocol=ModelProtocol.ATTEMPT_V1, provider_check=dispatch.check,
            source_check=s.sources.source_check, tool_check=s.sources.tool_check,
            checkpoint_check=checkpoint, clock=lambda: s.now, jitter=lambda: 0)
        self.gateways.append(gateway)
        return gateway

    async def drain_gateways(self):
        for gateway in self.gateways:
            gateway.stop_all()
        for gateway in self.gateways:
            self.assertTrue(await gateway.drain(5))

    def roles(self):
        s = self.f.s

        def context(tx, identity, source):
            self.assertEqual(identity, s.identity)
            return RoleCandidateContext(source.basis, frozenset())

        return RoleCandidateService(s.scheduler, s.store, context=context, source_check=s.sources.source_check)

    def read_attempt(self, outcome):
        with self.f.s.db.snapshot() as db:
            row = dict(db.execute("SELECT * FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone())
        request, result = loads(row["request"]), loads(row["result"])
        validate_attempt_result(result, request=request)
        self.assertEqual((request["contract_version"], request["attempt_no"]), ("model-attempt.v1", 1))
        self.assertIsNotNone(row["local_retirement_ref"])
        self.assertEqual((row["status"], result["status"]), ("completed", "completed"))
        return row, request, result

    def read_artifact(self, reference):
        return self.f.s.store.read_internal(ArtifactRef(**reference), run_id=self.f.s.identity.run_id)

    def register_next(self, prepared):
        f, s = self.f, self.f.s
        registered = s.register(prepared)
        role = ModelRoleRequest("replay_second", "actor", s.trigger_id)
        with s.db.transaction() as tx:
            tx.execute("INSERT INTO agent_role_requests VALUES(?,?,?,?,?,?,?,?,?,?)", (
                role.request_id, s.identity.run_id, role.role, canonical_bytes(asdict(s.identity)).decode(),
                '{"fixture":"second original role origin"}', role.purpose_ref, None, 0, 0, s.now.isoformat()))
            tx.commit()
        request = s.request(prepared, registered)
        request["model_step_id"] = role.request_id
        preparation = f.gateway.register_logical_step(s.identity, role, request,
            expected_output_schema=role_output_schema("actor"), basis=s.basis(prepared),
            input_token_bound=prepared.measurement.input_tokens, counter_version=prepared.measurement.counter_version)
        f.step = preparation.step

    async def check_replay_send(self, provider_id):
        self.setup_gateway(provider_id)
        f, s = self.f, self.f.s
        first_step = f.step
        first = await f.gateway.request_once(s.identity, first_step)
        self.assertEqual(first.kind, "accepted", first)
        first_row, first_request, first_result = self.read_attempt(first)
        roles = self.roles()
        first_decision = await roles.load_role_decision(s.identity, first)
        self.assertIsInstance(first_decision, StepCandidate)
        replay = s.sources.replay.acquire(s.identity, first_step.model_step_id, server_now=s.now)
        output = loads(self.read_artifact(first_result["response_ref"]))
        continuation = first_result["continuation_ref"]
        original_continuation = self.read_artifact(continuation["artifact"])
        original_response = self.read_artifact(first_result["response_ref"])
        self.assertEqual(output["contract_version"], "model.v2")
        self.assertEqual(output["message"]["continuation_ref"], continuation)
        self.assertEqual(loads(replay.messages), [output["message"]])

        f.gateway.stop_all()
        self.assertTrue(await f.gateway.drain(5))
        s.sources = GenericContextSourceService(s.db, s.store, s.store, catalog=s.native.metadata)
        f.gateway = self.make_gateway()
        before = f.facts()
        self.assertEqual(s.sources.replay.acquire(s.identity, first_step.model_step_id, server_now=s.now), replay)
        material = s.sources.replay.material(s.identity.run_id, (replay.response_ref,), server_now=s.now)
        self.assertEqual(material.artifacts[continuation["artifact"]["artifact_id"]], original_continuation)
        self.assertEqual(f.facts(), before)

        # This assembly depends on the registered original response, not a second
        # direct trigger source. Revocation below therefore traverses its lineage.
        prepared = self.build_context("replay_second", (replay.unit(unit_id="history", ordinal=0, mandatory=True),),
                                      replay.sources, material)
        self.assertNotIn(s.trigger_id, [source.source_id for source in prepared.source_guard.sources])
        self.register_next(prepared)
        second = await f.gateway.request_once(s.identity, f.step)
        self.assertEqual(second.kind, "accepted", second)
        second_row, second_request, second_result = self.read_attempt(second)
        second_decision = await self.roles().load_role_decision(s.identity, second)
        self.assertIsInstance(second_decision, StepCandidate)
        self.assertNotEqual(first_decision, second_decision)
        self.assertNotEqual(second_request["step"]["input_ref"], first_request["step"]["input_ref"])
        self.assertEqual(len(self.sent[1].content), prepared.measurement.request_bytes)
        wire = loads(self.sent[1].content)
        if provider_id == "openai":
            self.assertEqual(wire["input"], self.responses[0]["output"])
            self.assertTrue(wire["input"][0]["encrypted_content"])
        else:
            self.assertEqual(wire["messages"], [self.responses[0]["choices"][0]["message"]])
            self.assertEqual(wire["messages"][0]["reasoning_content"], "original-reasoning-state")
        self.assertEqual(self.read_artifact(continuation["artifact"]), original_continuation)
        self.assertEqual(self.read_artifact(first_result["response_ref"]), original_response)
        self.assertEqual(self.read_attempt(first)[0], first_row)
        last_replay = s.sources.replay.acquire(s.identity, f.step.model_step_id, server_now=s.now)
        before = f.facts()
        self.assertEqual(await f.gateway.request_once(s.identity, f.step), second)
        self.assertEqual(await self.roles().load_role_decision(s.identity, second), second_decision)
        self.assertEqual(s.sources.replay.acquire(s.identity, f.step.model_step_id, server_now=s.now), last_replay)
        self.assertEqual(f.facts(), before)

        with s.db.transaction() as tx:
            s.sources.invalidate(tx, run_id=s.identity.run_id, source_id=s.trigger_id, expected_validity_version=1,
                status="stale", reason="original source withdrawn", actor="runtime", server_now=s.now)
            tx.commit()
        before = f.facts()
        self.assertEqual(await self.roles().load_role_decision(s.identity, second), second_decision)
        for response in (replay, last_replay):
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
                s.sources.replay.material(s.identity.run_id, (response.response_ref,), server_now=s.now)
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            s.sources.replay.acquire(s.identity, f.step.model_step_id, server_now=s.now)
        with s.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            self.roles().decision_check(tx, s.identity, second_decision)
        self.assertEqual(f.facts(), before)
        self.assertEqual(self.read_attempt(second)[0], second_row)
        self.assertEqual((len(self.sent), len(f.f.credentials.bindings)), (2, 2))
        self.assertEqual([transport.closes for transport in self.transports], [1, 1])
        self.assertEqual(self.checkpoints, [first_step, f.step])
        self.assertEqual(f.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(f.accounting()["consumed"]["model_attempts"], 2)
        self.assertEqual(f.accounting()["consumed"]["tokens"], 240)
        with s.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM model_replay_sources").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertIsNone(db.execute("SELECT result_message_id FROM runs WHERE id=?", (s.identity.run_id,)).fetchone()[0])
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (s.identity.run_id,)).fetchone()[0], 1)
            events = db.execute("SELECT * FROM run_events WHERE run_id=? ORDER BY seq", (s.identity.run_id,)).fetchall()
        accounting = []
        for event in events:
            self.assertNotEqual(event["type"], "budget.updated")
            self.assertNotEqual(event["type"], "run.finished")
            if event["type"] == "accounting.updated":
                document = {key: event[key] for key in ("schema_version", "type", "run_id", "seq", "run_version", "occurred_at")}
                document["payload"] = loads(event["payload"])
                encode_accounting_event(document)
                accounting.append(document["payload"])
        self.assertEqual(accounting[-1], f.accounting())

    async def test_openai_original_reasoning_reaches_second_registered_attempt(self):
        await self.check_replay_send("openai")

    async def test_deepseek_original_reasoning_reaches_second_registered_attempt(self):
        await self.check_replay_send("deepseek")


if __name__ == "__main__":
    unittest.main()
