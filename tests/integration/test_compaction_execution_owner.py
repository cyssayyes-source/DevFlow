"""Profiled creation and automatic state12 execution using original owners."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import os
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import PlanRequirements
from devflow.context.meter import ByteEstimatePolicy
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION
from devflow.infrastructure.sqlite.repositories.accounting import read_loop_accounting
from devflow.application.context.compaction_automatic import CompactionPolicy
from devflow.runtime.models import ModelProtocol
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.context.ports import CapacityPolicy
from devflow.application.models.ports import ModelBinding
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.tools.validation import canonical_bytes
from tests.context import test_compaction_exchange as exchange
from tests.integration import test_execution_owner as support
from tests.integration import test_logical_execution_owner as logical_support
from tests.runtime.support import RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses ExecutionOwnerTests' real Windows process and workspace")
class CompactionExecutionOwnerTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id, native_read, streaming, question_before_plan = "openai", False, False, False
    closed_turns = False
    history = False
    invalid_summary = False
    wire_response = support.ExecutionOwnerTests.wire_response
    rows = support.ExecutionOwnerTests.rows
    durable = support.ExecutionOwnerTests.durable
    secret = support.ExecutionOwnerTests.secret
    build = support.ExecutionOwnerTests.build
    drain_execution = support.ExecutionOwnerTests.drain_execution
    assert_unstarted = support.ExecutionOwnerTests.assert_unstarted

    async def asyncSetUp(self):
        await support.ExecutionOwnerTests.asyncSetUp(self)

    def create_run(self, original, key, session=None):
        self.original_profile = original
        value = original.document()
        self.profile = value["model_binding"]["profile"] | {"adapter_version": ADAPTER_VERSION}
        self.profiled = FrozenRunProfile.create(profile_id="compaction_owner", profile_version=1,
            provider_binding=self.binding,
            model_binding=ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile),
            catalog=self.catalog, actor_tools=(), capabilities=frozenset({"workspace_read"}),
            graph_version=FALLBACK_GRAPH_VERSION, state_schema_version=FALLBACK_STATE_VERSION,
            max_tool_calls=1, max_output_tokens=1000, timeout_seconds=30, streaming=False,
            capacity=CapacityPolicy(36000, 30000, 1000, 1000) if self.closed_turns else CapacityPolicy(**value["capacity"]),
            estimate_policy=replace(ByteEstimatePolicy(**value["estimate_policy"]),
                profile_sha256=sha256(canonical_bytes(self.profile)).hexdigest()),
            requirements=decode_agent_document(canonical_bytes(value["requirements"]), expected_type=PlanRequirements),
            loop_policy=None, compaction_policy=CompactionPolicy(1, 0))
        self.creation = {"contract_version": "logical-run.v1", "text": "Explain the original requirement",
            "execution_mode": "controlled_local", "model": {name: self.profile[name]
                for name in ("provider_id", "model_id", "api_profile")} | {"configuration_ref": self.binding.config_id},
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 2}}
        self.history_ids = self.seed_history() if self.history else []
        if self.closed_turns:
            with patch.object(self.runs, "_context_selection", "role-budget.v1"):
                return self.runs.create_profiled(session or self.session, self.creation | {"history_selection": "automatic.v1"},
                    idempotency_key=key, profiles=TrustedRunProfiles((self.profiled,)))
        request = self.creation | {"source_message_ids": self.history_ids}
        return self.runs.create_profiled(session or self.session, request, idempotency_key=key,
            profiles=TrustedRunProfiles((self.profiled,)))

    def seed_history(self, prefix="history"):
        # Only historical formal results are seeded. The active Run, profile,
        # role requests, contexts and every execution decision use real services.
        identifiers = []
        statuses = ("failed",) if self.closed_turns else ("failed", "cancelled")
        for index, status in enumerate(statuses):
            prior = self.runs.create_profiled(self.session, self.creation, idempotency_key=f"{prefix}_{index}",
                profiles=TrustedRunProfiles((self.profiled,)))
            content = status + ": unresolved original work. " + "Original detail remains unresolved. " * 240
            identifier = f"{prefix}_result_{index}"
            now = self.now.isoformat()
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET status=?,finished_at=? WHERE id=?", (status, now, prior["id"]))
                MessageRepository(self.db).create(tx, {"id": identifier, "session_id": self.session,
                    "run_id": prior["id"], "role": "assistant", "status": "final", "version": 1,
                    "content": content, "content_hash": sha256(content.encode()).hexdigest(),
                    "content_offset": len(content), "created_at": now, "source_model_step_id": None,
                    "source_attempt_id": None, "source_input_entry_id": None, "based_input_seq": 0,
                    "context_revision": 0, "usage_class": "run_result", "superseded_reason": None})
                tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (identifier, prior["id"]))
                tx.commit()
            identifiers.append(identifier)
        return identifiers

    def construct(self, **kwargs):
        return support.ExecutionOwnerTests.construct(self, **({"model_protocol": ModelProtocol.ATTEMPT_V1} | kwargs))

    def transport(self, spec):
        transport = support.ExecutionOwnerTests.transport(self, spec)
        transport.release_close.set()
        return transport

    def response(self, spec, request):
        if spec.document()["role"] != "compactor":
            return support.ExecutionOwnerTests.response(self, spec, request)
        self.requests.append(("compactor", request))
        attempt = self.rows("model_attempts")[-1]
        document = loads(attempt["request"])
        bundle = loads(self.store.read_internal(ArtifactRef(**document["step"]["input_ref"]), run_id=self.run["id"]))
        data = loads(next(item["message"]["content"] for item in bundle["messages"] if item["message"]["role"] == "user"))
        body = {name: [] for name in ("goals", "constraints", "decisions", "risks", "omissions")}
        body.update(unresolved_work=[{"text": "Original failed and cancelled work remains unresolved.",
            "excerpt_ids": [item["excerpt_id"] for item in data["material"]["excerpts"]]}],
            execution_observations=[item["reference"]["fact_id"] for item in data["facts"]
                                    if item["reference"]["category"] == "execution"],
            validation_observations=[item["reference"]["fact_id"] for item in data["facts"]
                                     if item["reference"]["category"] == "validation"],
            quote_ids=[item["quote_id"] for item in data["material"]["quotations"]])
        result = exchange.response("openai", "{}" if self.invalid_summary else canonical_bytes(body).decode())
        result["model"] = self.profile["model_id"]
        return httpx.Response(200, json=result)

    async def execute(self):
        owner = self.build()
        self.assertIsNone(owner._compaction)
        self.assert_unstarted()
        self.release_request.set()
        driver = owner.start(self.run["id"])
        outcome = await asyncio.wait_for(driver.wait(), 300)
        self.assertIsNotNone(owner._compaction)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual(len(self.rows("model_steps")), 2)
        self.assertEqual(len(self.rows("model_attempts")), 2)
        self.assertTrue(all(row["status"] == "completed" and row["local_retirement_ref"]
                            for row in self.rows("model_attempts")))
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        with self.db.snapshot() as tx:
            account = read_loop_accounting(tx, self.run["id"])
        self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"],
                          account["consumed"]["tokens"]), (2, 2, 40))
        self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        before = self.durable()
        self.assertEqual(await driver.wait(), outcome)
        self.assertIs(owner.start(self.run["id"]), driver)
        self.assertEqual(self.durable(), before)
        self.assertTrue(all(transport.close_count == 1 for transport in self.transports))
        self.assertTrue(await owner.release_terminal(self.run["id"]))
        return owner, driver

    async def test_profiled_state12_without_eligible_history_uses_original_ordinary_steps(self):
        await self.execute()
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        self.assertEqual(self.rows("compaction_model_requests"), [])

    async def test_ordinary_run_after_compaction_uses_only_ordinary_dispatch(self):
        owner, _ = await self.execute()
        self.run = logical_support.LogicalExecutionOwnerTests.create_run(
            self, self.original_profile, "ordinary-after-compaction")
        family = owner._compaction
        self.assertIsNotNone(family)
        with patch.object(family.model_router, "_select", side_effect=AssertionError("Compaction dispatch")):
            driver = owner.start(self.run["id"])
            outcome = await asyncio.wait_for(driver.wait(), 300)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "planner", "actor"])
        self.assertIs(owner._compaction, family)
        self.assertTrue(await owner.release_terminal(self.run["id"]))


class AutomaticCompactionOwnerTests(CompactionExecutionOwnerTests):
    history = True

    # Keep each expensive original-owner scenario distinct.
    test_profiled_state12_without_eligible_history_uses_original_ordinary_steps = None
    test_ordinary_run_after_compaction_uses_only_ordinary_dispatch = None

    async def test_automatic_summary_adopts_useful_successor_under_original_owner(self):
        await self.execute()
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual(len(self.rows("compaction_ready")), 1)
        self.assertEqual(len(self.rows("compaction_successors")), 1)
        self.assertEqual(len(self.rows("compaction_adoptions")), 1)
        self.assertEqual(self.rows("compaction_fallbacks"), [])
        self.assertEqual(self.rows("compaction_candidate_fallbacks"), [])
        self.assertEqual([row["role"] for row in self.rows("agent_decisions")], ["planner"])

    async def test_invalid_summary_uses_registered_fallback_without_successor_or_adoption(self):
        self.invalid_summary = True
        await self.execute()
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual(len(self.rows("compaction_candidate_fallbacks")), 1)
        self.assertEqual(self.rows("compaction_adoptions"), [])
        self.assertEqual(self.rows("compaction_successors"), [])
        ordinary = next(row for row in self.rows("model_steps") if row["role"] == "planner")
        with self.db.snapshot() as tx:
            original = tx.execute("SELECT input_ref FROM generic_context_assemblies WHERE run_id=? AND assembly_id=?",
                                  (self.run["id"], ordinary["request_id"])).fetchone()
        self.assertEqual(ordinary["input_artifact_id"], original[0])


class ClosedTurnOwnerTests(AutomaticCompactionOwnerTests):
    closed_turns = True

    async def test_automatic_summary_adopts_useful_successor_under_original_owner(self):
        await super().test_automatic_summary_adopts_useful_successor_under_original_owner()
        summary = self.rows("compaction_ready")[0]
        binding = loads(summary["binding"])
        view = loads(self.store.read_internal(ArtifactRef(**binding["history_ref"]), run_id=self.run["id"]))
        self.assertEqual(view["format"], "devflow.compaction-history.turns.v2")
        self.assertEqual([item.get("status") for item in view["sources"]], [None, "failed"])
        self.assertTrue(all(item["validation_status"] == "not_run" for item in view["sources"] if "status" in item))
        await self._follow_up()
        self.assertEqual([role for role, _ in self.requests].count("compactor"), 1)

    async def test_incremental_summary_never_summarizes_the_previously_adopted_view(self):
        await self.execute()
        # The previous task just closed. Its formal result is new evidence too.
        previous, = [row["id"] for row in self.rows("messages") if row["usage_class"] == "run_result"]
        next_ids = [previous, *self.seed_history(prefix="additional")]
        await self._follow_up()
        self.assertEqual([role for role, _ in self.requests].count("compactor"), 2)
        record, = self.rows("compaction_contexts")
        selected = loads(record["binding"])["original"]["units"]
        self.assertEqual([unit["message_id"] for unit in selected if "input_entry_id" not in unit], next_ids)
        self.assertTrue(set(self.history_ids).isdisjoint(unit["message_id"] for unit in selected))

    async def _follow_up(self):
        original = self.run["id"]
        with patch.object(self.runs, "_context_selection", "role-budget.v1"):
            self.run = self.runs.create_profiled(self.session, self.creation | {"history_selection": "automatic.v1"},
                idempotency_key="reuse", profiles=TrustedRunProfiles((self.profiled,)))
        owner = self.execution
        driver = owner.start(self.run["id"])
        outcome = await asyncio.wait_for(driver.wait(), 300)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual(outcome.reason, "MODEL_LOOP_LIMIT_REACHED")
        self.assertTrue(await owner.release_terminal(self.run["id"]))
        self.assertNotEqual(self.run["id"], original)
        manifests = [loads(row["manifest"]) for row in self.rows("generic_context_assemblies")]
        self.assertTrue(any(group["kind"] == "summary" and group["preselected"]
                            for manifest in manifests for group in manifest.get("selection", ())))


if __name__ == "__main__":
    unittest.main()
