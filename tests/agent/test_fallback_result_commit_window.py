"""An accepted original fallback response is not an unknown graph's resume grant."""

import unittest
from hashlib import sha256
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.fallback_run import prepared_fallback
from devflow.agent.graph_adapter import GraphConflict
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from tests.runtime import test_fallback_execution as support


class _AfterResultCommit(RuntimeError):
    pass


class FallbackResultCommitWindowTests(support.FallbackExecutionFixture, unittest.IsolatedAsyncioTestCase):
    async def test_accepted_result_without_node_output_is_preserved_but_cannot_resume_unknown_segment(self):
        prepared = await self.prepared_fallback()
        origin = self.position
        request_once = self.runtime.request_model_once
        committed = []

        async def lose_node_output(identity, step):
            outcome = await request_once(identity, step)
            self.assertEqual(outcome.kind, "accepted")
            attempt, = self.fallback_attempts()
            self.assertEqual(attempt["status"], "completed")
            self.assertIsNotNone(attempt["local_retirement_ref"])
            committed.append(outcome)
            raise _AfterResultCommit("Original result committed before node output")

        with patch.object(self.runtime, "request_model_once", side_effect=lose_node_output):
            with self.assertRaises(_AfterResultCommit):
                await self.next_segment()
        self.assertEqual(len(committed), 1)
        outcome = committed[0]
        self.assertEqual(outcome.model_step_id, prepared.step.model_step_id)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        self.assertEqual(self.receipt(), prepared)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        attempt, = self.fallback_attempts()
        self.assertEqual((attempt["charged_tokens"], attempt["measurement_quality"]), (20, "measured"))
        self.assertEqual(attempt["id"], outcome.attempt_id)
        reference = ArtifactRef(**loads(attempt["result"])["response_ref"])
        response = self.store.read_internal(reference, run_id=self.identity.run_id)
        self.assertEqual(reference.artifact_id, outcome.response_ref)
        self.assertEqual((len(response), sha256(response).hexdigest()), (reference.size_bytes, reference.sha256))

        snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
        child = snapshot.tasks[0].state
        self.assertEqual(child.next, ("request_once",))
        self.assertEqual(child.config["configurable"]["checkpoint_id"], origin.tasks[-1].checkpoint_id)
        self.assertIsNone(child.values["model_outcome"])
        self.assertTrue(child.tasks[0].error)
        original = prepared_fallback(child.values["prepared_fallback"])
        self.assertEqual(original.preparation, prepared)
        self.assertEqual(original.fallback.original_input_ref, self.decision.original_input_ref)
        with self.db.snapshot() as connection:
            segment = connection.execute(
                "SELECT status FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                (self.identity.run_id,)).fetchone()
            self.assertEqual(segment[0], "unknown")
            run = connection.execute("SELECT status FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()
            self.assertEqual(run[0], "recovering")
            step = connection.execute("SELECT accepted_attempt_id,response_ref,status FROM model_steps WHERE id=?",
                (prepared.step.model_step_id,)).fetchone()
            self.assertEqual(tuple(step), (outcome.attempt_id, outcome.response_ref, "completed"))
            self.assertIsNotNone(connection.execute("SELECT 1 FROM workspace_claims WHERE run_id=?",
                (self.identity.run_id,)).fetchone())
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])

        facts = self.immutable_rows()
        graph_rows = self.rows("graph_segments", "workspace_claims")
        checkpoints = await self.checkpoint_rows()
        with patch.object(self.gateway, "_factory", side_effect=AssertionError("Reallocated completed Provider")):
            for _ in range(2):
                repeated = await self.gateway.request_once(self.identity, prepared.step)
                self.assertEqual((repeated.model_step_id, repeated.attempt_id),
                                 (outcome.model_step_id, outcome.attempt_id))
                self.assertEqual((repeated.kind, repeated.error_code), ("stale", "MODEL_CONTEXT_SUPERSEDED"))
                self.assertIsNone(repeated.response_ref)
        with self.assertRaises(GraphConflict):
            await self.driver.verify_fallback_step(self.identity, original)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await self.coordinator.verify_fallback_step(self.identity, original)
        with patch.object(self.coordinator, "_driver", side_effect=AssertionError("Created a new driver")):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_NOT_READY"):
                await self.coordinator.advance(origin, self.segment())
        self.coordinator.stop_all()
        self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=5))
        self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=5))
        self.assertFalse(await self.coordinator.drain_run(self.identity, timeout=5))
        self.assertEqual(self.immutable_rows(), facts)
        self.assertEqual(self.rows(*graph_rows), graph_rows)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
