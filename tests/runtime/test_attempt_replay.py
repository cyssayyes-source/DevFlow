"""New-envelope replay over actual sources, Gateway adoption and immutable rows.

The A77 role/checkpoint fixtures are explicit. The tool case closes an unreserved
original group through ToolCycle; it does not execute a native tool or full graph.
"""

from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.human import HumanWaitService
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.runtime.tool_cycle import ToolCallVerifier, ToolCycleService
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_attempt_role_candidates as support
from tests.runtime import test_sources_v2 as source_support


setUpModule = support.setUpModule


class AttemptReplayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = support.AttemptRoleCandidateTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.setUp()
        self.s = self.f.s

    async def asyncSetUp(self):
        await self.f.asyncSetUp()

    def acquire(self):
        return self.s.sources.replay.acquire(self.s.identity, self.f.f.step.model_step_id, server_now=self.s.now)

    def stored(self):
        with self.s.db.snapshot() as reader:
            return loads(reader.execute("SELECT document FROM model_replay_sources WHERE run_id=?",
                                        (self.s.identity.run_id,)).fetchone()[0])

    async def test_attempt_101_replay_and_next_measured_context_keep_original_continuation(self):
        outcome = await self.f.adopt(large=True)
        await self.f.service().load_role_decision(self.s.identity, outcome)
        replay = self.acquire()
        document = self.stored()
        request = document["binding"]["request"]
        self.assertEqual((request["contract_version"], request["attempt_no"]), ("model-attempt.v1", 101))
        self.assertEqual(document["output"]["contract_version"], "model.v2")
        self.assertEqual(document["binding"]["result"]["continuation_ref"],
                         document["output"]["message"]["continuation_ref"])
        unit = replay.unit(unit_id="original_response", ordinal=1)
        self.assertEqual(len(unit.messages), 1)
        before = self.f.f.facts()
        self.s.sources = GenericContextSourceService(self.s.db, self.s.store, self.s.store, catalog=self.s.native.metadata)
        self.assertEqual(self.acquire(), replay)
        material = self.s.sources.replay.material(self.s.identity.run_id, (replay.response_ref,), server_now=self.s.now)
        for reference in document["material_refs"]:
            self.assertEqual(sha256(material.artifacts[reference["artifact_id"]]).hexdigest(), reference["sha256"])
        self.assertEqual(self.f.f.facts(), before)
        trigger = self.s.sources.acquire(self.s.identity.run_id, self.s.trigger_id, kind="trigger", server_now=self.s.now)
        trigger_unit = self.s.sources.prepare_unit(trigger, unit_id="trigger", ordinal=0, mandatory=True, server_now=self.s.now)
        meter = source_support.GenericRequestMeter
        provider = source_support.GenericOpenAIProvider
        with patch.object(source_support, "GenericRequestMeter", lambda *args, **kwargs:
                meter(*args, **(kwargs | {"artifacts": material.artifacts}))), \
                patch.object(source_support, "GenericOpenAIProvider", lambda *args, **kwargs:
                provider(*args, **(kwargs | {"tool_artifacts": dict(kwargs["tool_artifacts"]) | dict(material.tool_artifacts)}))):
            context = self.s.build(assembly_id="second_context", source=trigger,
                units=(trigger_unit, unit), extra_sources=replay.sources)
        registered = self.s.register(context)
        self.assertTrue(registered.input_ref.artifact_id)
        self.assertEqual(loads(context.input_bytes)["messages"][-1], document["output"]["message"])
        self.assertEqual(len(self.f.http_calls), 1)
        self.assertEqual(self.f.f.accounting()["consumed"]["logical_steps"], 1)

    async def test_incomplete_tool_group_refuses_then_original_closure_replays_whole_group(self):
        self.f.kind = "tools"
        outcome = await self.f.adopt()
        roles = self.f.service()
        decision = await roles.load_role_decision(self.s.identity, outcome)
        group = await roles.load_tool_group(self.s.identity, decision.group_ref)
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_GROUP_INCOMPLETE"):
            self.acquire()
        with self.s.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM model_replay_sources").fetchone()[0], 0)
        verifier = ToolCallVerifier(roles, self.s.sources.source_check)
        gateway = ReadOnlyToolGateway(self.s.scheduler, self.s.service, self.s.native.metadata, self.s.store,
            bindings=self.s.installed.bindings, call_check=verifier)
        self.addAsyncCleanup(gateway.drain)
        cycle = ToolCycleService(self.s.scheduler, roles, gateway, HumanWaitService(self.s.scheduler, self.s.store),
            self.s.store, verifier=verifier, display=ApprovalDisplayService(self.s.db, self.s.store, self.s.store,
                policy=ApprovalRedactionPolicy("attempt-replay-test", 1)))
        InputService(self.s.scheduler, self.s.store).guidance(self.s.identity.run_id,
            {"kind": "guidance", "text": "Do not execute the original read"}, idempotency_key="close_original")
        await cycle.close_tool_group(self.s.identity, group)
        await cycle.verify_tool_group(self.s.identity, group)
        replay = self.acquire()
        unit = replay.unit(unit_id="original_group", ordinal=0)
        self.assertEqual([item["message"]["role"] for item in unit.messages], ["assistant", "tool"])
        tool = unit.messages[1]["message"]
        self.assertEqual((tool["tool_call_id"], tool["tool_outcome"]), ("original_call", "not_executed"))
        self.assertEqual(loads(tool["content"])["facts"]["reason"], "superseded")
        original = self.stored()
        self.assertEqual(original["binding"]["group"]["mapping"]["scope"]["contract_version"], "model.v2")
        with self.s.db.transaction() as tx:
            run = self.s.sources._run(tx, self.s.identity.run_id)
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_GROUP_SPLIT"):
                self.s.sources.replay.expected(tx, run, [replay.response_ref], self.s.now)
        before = self.f.f.facts()
        self.s.sources = GenericContextSourceService(self.s.db, self.s.store, self.s.store, catalog=self.s.native.metadata)
        self.assertEqual(self.acquire(), replay)
        self.assertTrue(self.s.sources.replay.material(self.s.identity.run_id, (replay.response_ref,), server_now=self.s.now).artifacts)
        self.assertEqual(self.f.f.facts(), before)
        with self.s.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
        self.assertEqual(len(self.f.http_calls), 1)

    async def test_registered_replay_cannot_outlive_original_source_validity(self):
        await self.f.adopt()
        replay = self.acquire()
        with self.s.db.transaction() as tx:
            self.s.sources.invalidate(tx, run_id=self.s.identity.run_id, source_id=self.s.trigger_id,
                expected_validity_version=1, status="stale", reason="revoked", actor="runtime", server_now=self.s.now)
            tx.commit()
        before = self.f.f.facts()
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            self.acquire()
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
            self.s.sources.replay.material(self.s.identity.run_id, (replay.response_ref,), server_now=self.s.now)
        self.assertEqual(self.f.f.facts(), before)
        self.assertEqual(len(self.f.http_calls), 1)

    async def test_replay_request_identity_and_cached_binding_remain_exact(self):
        outcome = await self.f.adopt()
        replay = self.acquire()
        for mutation in ("original_request", "original_result", "cached_request", "cached_output"):
            with self.subTest(mutation=mutation), self.s.db.transaction() as tx:
                if mutation == "original_request":
                    request = loads(tx.execute("SELECT request FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone()[0])
                    request["request_id"] = "another_request"
                    tx.execute("DROP TRIGGER immutable_attempt_identity")
                    tx.execute("UPDATE model_attempts SET request=? WHERE id=?", (canonical_bytes(request).decode(), outcome.attempt_id))
                elif mutation == "original_result":
                    result = loads(tx.execute("SELECT result FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone()[0])
                    self.assertIs(result["response_complete"], True)
                    result["response_complete"] = 1
                    tx.execute("DROP TRIGGER immutable_model_attempt_result")
                    tx.execute("UPDATE model_attempts SET result=? WHERE id=?", (canonical_bytes(result).decode(), outcome.attempt_id))
                else:
                    document = loads(tx.execute("SELECT document FROM model_replay_sources WHERE response_ref=?",
                                                (replay.response_ref,)).fetchone()[0])
                    if mutation == "cached_request":
                        document["binding"]["request"]["attempt_no"] += 1
                    else:
                        document["output"]["message"]["message"]["content"] = "invented"
                    tx.execute("DROP TRIGGER immutable_model_replay")
                    tx.execute("UPDATE model_replay_sources SET document=?,binding_hash=? WHERE response_ref=?",
                        (canonical_bytes(document).decode(), sha256(canonical_bytes(document["binding"])).hexdigest(), replay.response_ref))
                with self.assertRaises(AdmissionDenied):
                    self.s.sources.replay.fact(tx, self.s.sources._run(tx, self.s.identity.run_id), replay.response_ref, self.s.now)
        self.assertEqual(self.acquire(), replay)
