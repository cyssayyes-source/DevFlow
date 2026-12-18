"""Both fixed profiles terminate actual mandatory overflow without provider I/O."""

import asyncio
from dataclasses import asdict
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import ContextError
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.failure import RunFailureService
from devflow.application.common.errors import AdmissionDenied
from tests.context.test_facade_capacity import FacadeCapacityContract
from tests.integration.test_graph_retirement import checkpoint_counts
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeFailureContract(AgentRuntimeFixture):
    streaming = True

    def setUp(self):
        FacadeCapacityContract.setUp(self)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_original_capacity_error_commits_failed_result_without_replaying_unknown_graph(self):
        await self.open_graph()
        service = RunFailureService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("b-capacity-failure-v1", 1))
        with self.db.snapshot() as db:
            configurations = [dict(row) for row in db.execute("SELECT * FROM agent_role_configurations ORDER BY role")]
        with self.assertRaises(ContextError) as rejected:
            for _ in range(8):
                await self.next_segment()
        self.assertEqual(rejected.exception.code, "CONTEXT_LIMIT_EXCEEDED")
        writes = await checkpoint_counts(self.saver)
        with self.db.snapshot() as db:
            segments = [dict(row) for row in db.execute("SELECT * FROM graph_segments ORDER BY rowid")]
            unknown = [row for row in segments if row["status"] == "unknown"]
            self.assertEqual(len(unknown), 1)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        intent = service.request_failure(self.identity)
        self.assertEqual(intent["origin"]["error_code"], "CONTEXT_LIMIT_EXCEEDED")
        with patch.object(self.coordinator, "_factory", side_effect=AssertionError("Failure cannot construct a replacement graph")):
            result = await service.settle_failure(self.identity)
        self.assertEqual(result["status"], "failed")
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        self.assertFalse(await self.coordinator.drain_run(self.identity))
        with self.db.snapshot() as db:
            run = db.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            self.assertEqual((run["status"], run["stop_reason"], run["cancel_requested_at"], run["result_message_id"]),
                ("failed", "CONTEXT_LIMIT_EXCEEDED", None, result["result_message_id"]))
            self.assertEqual([dict(row) for row in db.execute("SELECT * FROM graph_segments ORDER BY rowid")], segments)
            self.assertEqual([dict(row) for row in db.execute("SELECT * FROM agent_role_configurations ORDER BY role")], configurations)
            for table in ("generic_context_assemblies", "model_steps", "model_attempts", "model_usage_evidence",
                          "budget_accounts", "tool_calls", "agent_completion_candidates", "workspace_claims"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            records = db.execute("SELECT * FROM graph_terminal_retirements").fetchall()
            self.assertEqual(len(records), 1)
            retirement = records[0]
            for field in ("run_id", "execution_epoch", "worker_id", "request_hash"):
                self.assertEqual(retirement[field], unknown[0][field])
            self.assertEqual(retirement["segment_id"], unknown[0]["id"])
            self.assertEqual((retirement["evidence_ref"], retirement["result_message_id"]),
                (result["evidence_ref"], result["result_message_id"]))
            proof = loads(retirement["proof"])
            self.assertEqual(proof["status"], "unknown")
            self.assertFalse(proof["never_dispatched"])
            self.assertEqual(proof["failure_code"], "CONTEXT_LIMIT_EXCEEDED")
            drain = proof["drain"]["value"]
            self.assertEqual(drain["identity"], asdict(self.identity))
            self.assertTrue(drain["driver_stopped"] and drain["writers_stopped"])
            self.assertEqual((drain["pending_writes"], drain["write_failures"]), (0, 0))
            events = db.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchall()
            self.assertEqual(len(events), 1)
            finished = loads(events[0][0])
            self.assertEqual((finished["status"], finished["validation_status"], finished["result_message_id"]),
                ("failed", "not_run", result["result_message_id"]))
            message = db.execute("SELECT * FROM messages WHERE id=?", (result["result_message_id"],)).fetchone()
            self.assertEqual((message["role"], message["status"], message["usage_class"]), ("assistant", "final", "run_result"))
            for field in ("source_attempt_id", "source_model_step_id"):
                self.assertIsNone(message[field])
            counts = tuple(db.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                "(SELECT count(*) FROM artifacts),(SELECT count(*) FROM command_receipts)").fetchone())
        registry = SqliteArtifactRegistry(self.db)
        evidence_record = registry.get_artifact(result["evidence_ref"])
        self.assertEqual(evidence_record.reference.classification, "restricted_raw")
        evidence = loads(self.store.read_internal(evidence_record.reference, run_id=self.run["id"]))
        self.assertEqual((evidence["kind"], evidence["error_code"]), ("owned_failure.v1", "CONTEXT_LIMIT_EXCEEDED"))
        self.assertEqual(evidence["basis"]["identity"], asdict(self.identity))
        self.assertEqual(evidence["basis"]["models"]["attempts"], [])
        self.assertEqual(evidence["basis"]["tools"]["calls"], [])
        self.assertIsNone(evidence["basis"]["budget"])
        result_record = registry.get_artifact(message["content_ref"])
        summary = self.store.read_internal(result_record.reference, run_id=self.run["id"]).decode()
        self.assertIn("CONTEXT_LIMIT_EXCEEDED", summary)
        with patch.object(self.coordinator, "drain_for_termination", side_effect=AssertionError("Terminal receipt cannot drain again")):
            self.assertEqual(await service.settle_failure(self.identity), result)
            self.assertEqual(service.request_failure(self.identity), intent)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
            await self.next_segment()
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        with self.db.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                "(SELECT count(*) FROM artifacts),(SELECT count(*) FROM command_receipts)").fetchone()), counts)


class OpenAIFacadeFailureTests(FacadeFailureContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeFailureTests(FacadeFailureContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
