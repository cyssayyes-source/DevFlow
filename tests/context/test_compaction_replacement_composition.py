"""Actual retained model replay survives optional formal-history replacement."""

from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.runtime import compaction_replacement as replacement
from devflow.runtime.model_dispatch import CompactionModelDispatch, GenericModelDispatch
from devflow.application.common.errors import AdmissionDenied
from tests.context import test_compaction_exchange as exchange_support
from tests.runtime import test_compaction_execution as execution_support
from tests.runtime import test_compaction_replacement as support


_OPAQUE = "original-planner-encrypted-continuation"


class _FixtureDispatch(CompactionModelDispatch):
    """Explicitly combine the two existing dispatches for this candidate graph."""

    def _load(self, request):
        if request["step"]["role"] == "compactor":
            return super()._load(request)
        return GenericModelDispatch._load(self, request)

    def _check_spec(self, spec, request):
        if request["step"]["role"] == "compactor":
            return super()._check_spec(spec, request)
        return GenericModelDispatch._check_spec(self, spec, request)


class CompactionReplacementCompositionTests(support._Fixture, unittest.IsolatedAsyncioTestCase):
    history_padding = "Original historical detail remains unresolved. " * 180

    def rebuild_runtime(self):
        # The reused source fixture is summary-only. Change its constructor
        # selection, without patching either production dispatch or verifier.
        with patch.object(execution_support, "CompactionModelDispatch", _FixtureDispatch):
            super().rebuild_runtime()

    def response(self, spec, request):
        if spec.document()["role"] == "compactor":
            return super().response(spec, request)
        self.assertEqual(spec.document()["role"], "planner")
        self.requests.append(("planner", request))
        payload = {"kind": "plan_proposal", "steps": [{
            "step_id": "explain", "ordinal": 1, "objective": "Explain the original requirement",
            "goal_ids": ["explain"], "depends_on": [], "required": True,
            "acceptance": [asdict(item) for item in self.requirements.acceptance],
            "constraints": [], "capabilities": [],
        }]}
        result = exchange_support.response("openai", canonical_bytes(payload).decode())
        result.update(id="original_planner_response", model=self.profile["model_id"])
        result["output"].insert(0, {"id": "original_reasoning", "type": "reasoning",
                                   "summary": [], "encrypted_content": _OPAQUE})
        self.planner_output = deepcopy(result["output"])
        return httpx.Response(200, json=result)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # No selection exists at the first route: the actual planner executes,
        # its plan is accepted, and the next ordinary request belongs to actor.
        boundaries = []
        for _ in range(14):
            await self.next_segment()
            snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
            boundaries.append((self.position.next_nodes, snapshot.values.get("role"),
                               snapshot.values.get("control_reason"), snapshot.values.get("model_outcome")))
            outcome = snapshot.values.get("model_outcome")
            if outcome is not None:
                self.assertEqual(outcome["kind"], "accepted", boundaries)
            if self.position.next_nodes == ("compaction_route",):
                if snapshot.values.get("role") == "actor":
                    break
        else:
            self.fail(f"Original planner did not reach actor preparation: {boundaries}")
        self.assertEqual([role for role, _ in self.requests], ["planner"])
        with self.db.snapshot() as connection:
            planner = connection.execute("SELECT * FROM model_steps WHERE run_id='loop' AND role='planner'").fetchone()
            self.assertEqual(planner["status"], "completed")
            self.planner_step_id = planner["id"]
            self.assertIsNotNone(planner["accepted_attempt_id"])
        self.planner_replay = self.sources.replay.acquire(self.identity, self.planner_step_id, server_now=self.now)

    def attempt(self):
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT a.* FROM model_attempts a JOIN model_steps s ON s.id=a.model_step_id "
                                      "WHERE a.run_id='loop' AND s.role='compactor'").fetchall()
        self.assertEqual(len(rows), 1)
        return dict(rows[0])

    async def test_original_opaque_replay_survives_replacement_and_still_requires_its_artifact(self):
        await self.prepare_ready()
        self.assertEqual(self.ready.request.original_request.role, "actor")
        self.assertEqual((self.ready.preparation.ordinal, self.ready.preparation.max_loops), (2, 2))
        original_rows = self.originals()
        checkpoints = await self.checkpoint_rows()
        before_replay = canonical_bytes(loads(self.planner_replay.messages))
        replay_messages = loads(before_replay)
        self.assertEqual(len(replay_messages), 1)
        continuation = replay_messages[0]["continuation_ref"]
        self.assertIsNotNone(continuation)
        material = self.sources.replay.material("loop", (self.planner_replay.response_ref,), server_now=self.now)
        retained_artifacts = dict(material.artifacts)
        self.assertIn(continuation["artifact"]["artifact_id"], retained_artifacts)
        self.assertTrue(any(_OPAQUE.encode() in content for content in retained_artifacts.values()))
        calls = []
        measure = replacement.measure_dispatch

        def measured(*args, **kwargs):
            value = measure(*args, **kwargs)
            provider = kwargs["provider"]
            replay = dict(kwargs["replay_artifacts"])
            projected = provider.project_history(args[1], artifacts=replay)
            calls.append((provider, canonical_bytes(args[1]), replay, projected, value))
            return value

        with patch.object(replacement, "measure_dispatch", side_effect=measured):
            result = await self.replacement.evaluate(self.position)
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0][0], calls[1][0])
        self.assertEqual(result.disposition, "useful")
        self.assertEqual(calls[0][2], retained_artifacts)
        self.assertEqual(calls[1][2], retained_artifacts)
        self.assertEqual((calls[0][4], calls[1][4]),
                         (result.original_measurement, result.replacement_measurement))
        self.assertLess(result.replacement_measurement.input_tokens, result.original_measurement.input_tokens)
        self.assertLess(result.replacement_measurement.request_bytes, result.original_measurement.request_bytes)
        candidate_bytes = self.store.read_internal(result.input_ref, run_id="loop")
        original = loads(self.store.read_internal(self.material.original.input_ref, run_id="loop"))
        candidate = loads(candidate_bytes)
        evaluation = loads(self.store.read_internal(result.evaluation_ref, run_id="loop"))
        self.assertEqual(sha256(candidate_bytes).hexdigest(), result.input_ref.sha256)
        start, end = evaluation["original_message_interval"]
        self.assertEqual(end - start, 2)
        self.assertEqual(candidate["messages"][:start], original["messages"][:start])
        self.assertEqual(candidate["messages"][start + 1:], original["messages"][end:])
        self.assertEqual({key: value for key, value in candidate.items() if key != "messages"},
                         {key: value for key, value in original.items() if key != "messages"})
        for bundle in (original, candidate):
            replay = [item for item in bundle["messages"] if item["continuation_ref"] is not None]
            self.assertEqual(canonical_bytes(replay), before_replay)
        for projected in (calls[0][3], calls[1][3]):
            for item in self.planner_output:
                self.assertIn(item, projected)
        history = candidate["messages"][start]
        self.assertEqual(history["message"]["role"], "user")
        self.assertIsNone(history["continuation_ref"])
        self.assertNotIn(_OPAQUE, history["message"]["content"])
        self.assertEqual(history["message"]["content"].encode(),
                         self.store.read_internal(self.ready.history_ref, run_id="loop"))
        self.assertEqual(self.sources.replay.acquire(self.identity, self.planner_step_id, server_now=self.now),
                         self.planner_replay)
        self.assertEqual(self.originals(), original_rows)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        stable = self.rows(*original_rows, "artifacts", "command_receipts")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("replacement republished")):
            self.assertEqual(await self.replacement.evaluate(self.position), result)
        self.assertEqual(self.rows(*stable), stable)

        # Only the authorized read result is missing. The original artifact and
        # registered replay stay intact; no synthetic continuation is supplied.
        read = self.store.read_internal
        missing = []
        identifier = continuation["artifact"]["artifact_id"]

        def absent(reference, **kwargs):
            if reference.artifact_id == identifier:
                missing.append(identifier)
                raise AdmissionDenied("ORIGINAL_CONTINUATION_UNAVAILABLE")
            return read(reference, **kwargs)

        with patch.object(self.store, "read_internal", side_effect=absent), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("missing replay republished")):
            with self.assertRaisesRegex(AdmissionDenied, "ORIGINAL_CONTINUATION_UNAVAILABLE"):
                await self.replacement.evaluate(self.position)
        self.assertTrue(missing)
        self.assertEqual(self.rows(*stable), stable)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual([role for role, _ in self.requests], ["planner", "compactor"])
        self.assertEqual((len(self.credential_reads), [item.closes for item in self.transports]), (2, [1, 1]))
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        with self.db.snapshot() as connection:
            attempts = connection.execute("SELECT charged_tokens,local_retirement_ref FROM model_attempts "
                                          "WHERE run_id='loop' ORDER BY rowid").fetchall()
            self.assertEqual([row["charged_tokens"] for row in attempts], [20, 20])
            self.assertTrue(all(row["local_retirement_ref"] for row in attempts))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id='loop'").fetchone()[0], 1)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs WHERE id='loop'").fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM model_steps WHERE role='actor'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
