"""Formal cancellation joins the same active SDK and graph owners before release."""

import asyncio
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from tests.models.test_owned_graph_stop import OwnedGraphStopContract
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeCancellationContract:
    streaming = True
    setUp = OwnedGraphStopContract.setUp
    asyncSetUp = OwnedGraphStopContract.asyncSetUp
    http_transport = OwnedGraphStopContract.http_transport
    response = OwnedGraphStopContract.response
    start_stream = OwnedGraphStopContract.start_stream

    async def test_scheduled_run_cancels_before_any_driver_or_model_request(self):
        def forbidden_driver(identity):
            self.fail("Scheduled cancellation must not create a graph driver")

        coordinator = GraphCoordinator(self.scheduler, forbidden_driver,
            human=self.human, inputs=self.runtime.inputs)
        service = RunCancellationService(self.scheduler, self.store, coordinator=coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("b_cancel_unsent_v1", 1))
        command = service.request_cancel(self.identity,
            expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key="before_graph")
        result = await service.settle_cancel(self.identity, command_id=command["command_id"])
        self.assertEqual(result["status"], "cancelled")
        with self.db.transaction() as tx:
            self.assertEqual(coordinator.retirement_check(tx, self.identity)["stopped_drivers"], 0)
            self.assertEqual(coordinator.retirement_check(tx, self.identity)["segments"], [])
            for table in ("graph_segments", "agent_role_requests", "model_steps", "model_attempts", "tool_calls", "budget_accounts"):
                self.assertEqual(tx.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(tx.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(tx.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))
        self.assertEqual(await service.settle_cancel(self.identity, command_id=command["command_id"]), result)

    async def test_terminal_waits_for_original_close_and_reuses_cancel_receipts(self):
        self.delay_close = True
        step, active = await self.start_stream()
        service = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("b_cancel_stream_v1", 1))
        version = self.service.get(self.run["id"])["version"]
        command = service.request_cancel(self.identity, expected_run_version=version, idempotency_key="cancel_stream")
        self.assertEqual(command["status"], "cancelling")
        with self.assertRaisesRegex(AdmissionDenied, "CANCELLATION_DRAIN_UNVERIFIED"):
            await service.settle_cancel(self.identity, command_id=command["command_id"], timeout=0.02)
        await asyncio.wait_for(self.wire.closing.wait(), 5)
        with self.db.snapshot() as connection:
            original = dict(connection.execute("SELECT * FROM model_attempts").fetchone())
            self.assertEqual(original["model_step_id"], step.model_step_id)
            self.assertIsNone(original["local_retirement_ref"])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0])
        self.wire.close_release.set()
        result = await service.settle_cancel(self.identity, command_id=command["command_id"], timeout=10)
        await active
        position = await self.driver.inspect()
        with self.db.snapshot() as connection:
            attempt = dict(connection.execute("SELECT * FROM model_attempts").fetchone())
            self.assertEqual(attempt["id"], original["id"])
            self.assertEqual(attempt["request"], original["request"])
            self.assertIsNotNone(attempt["local_retirement_ref"])
            self.assertEqual(attempt["charged_tokens"], original["reserved_tokens"])
            self.assertIsNone(attempt["retry_ref"])
            outcome = loads(attempt["result"])
            self.assertFalse(outcome["response_complete"])
            self.assertIsNone(outcome["continuation_ref"])
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            self.assertEqual((run["status"], run["result_message_id"]), ("cancelled", result["result_message_id"]))
            events = connection.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchall()
            self.assertEqual(len(events), 1)
            self.assertEqual(loads(events[0][0])["validation_status"], "not_run")
            message = connection.execute("SELECT * FROM messages WHERE id=?", (result["result_message_id"],)).fetchone()
            self.assertEqual((message["status"], message["usage_class"]), ("final", "run_result"))
            counts = tuple(connection.execute("SELECT (SELECT count(*) FROM model_attempts),(SELECT count(*) FROM model_usage_evidence),"
                "(SELECT count(*) FROM model_retirements),(SELECT count(*) FROM run_events),(SELECT count(*) FROM messages)").fetchone())
        artifact = SqliteArtifactRegistry(self.db).get_artifact(result["evidence_ref"])
        evidence = loads(self.store.read_internal(artifact.reference, run_id=self.run["id"]))
        self.assertEqual(evidence["kind"], "owned_cancellation.v1")
        self.assertEqual(evidence["basis"]["models"]["attempts"][0]["id"], original["id"])
        self.assertEqual(evidence["basis"]["models"]["attempts"][0]["charged_tokens"], original["reserved_tokens"])
        self.assertTrue(self.wire.closed)
        self.assertEqual(self.transports[0].close_count, 1)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        with patch.object(self.coordinator, "drain_run", side_effect=AssertionError("receipt must not drain again")):
            self.assertEqual(await service.settle_cancel(self.identity, command_id=command["command_id"]), result)
        self.assertEqual(service.request_cancel(self.identity, expected_run_version=version, idempotency_key="cancel_stream"), command)
        self.assertEqual(await self.driver.inspect(), position)
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT (SELECT count(*) FROM model_attempts),(SELECT count(*) FROM model_usage_evidence),"
                "(SELECT count(*) FROM model_retirements),(SELECT count(*) FROM run_events),(SELECT count(*) FROM messages)").fetchone()), counts)


class OpenAIFacadeCancellationTests(FacadeCancellationContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeCancellationTests(FacadeCancellationContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
