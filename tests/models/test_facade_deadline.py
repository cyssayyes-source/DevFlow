"""Fixed Run deadlines retain original SDK cleanup before formal failed results."""

import asyncio
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.failure import RunFailureService
from devflow.application.common.errors import AdmissionDenied
from tests.integration.test_graph_retirement import checkpoint_counts
from tests.models.test_owned_graph_stop import OwnedGraphStopContract
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeDeadlineContract:
    streaming = True
    setUp = OwnedGraphStopContract.setUp
    asyncSetUp = OwnedGraphStopContract.asyncSetUp
    http_transport = OwnedGraphStopContract.http_transport
    response = OwnedGraphStopContract.response
    start_stream = OwnedGraphStopContract.start_stream

    async def test_expired_run_waits_for_original_stream_close_and_never_replays(self):
        self.delay_close = True
        step, active = await self.start_stream()
        failure = RunFailureService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("b_deadline_stream_v1", 1))
        with self.db.snapshot() as connection:
            deadline_text = connection.execute("SELECT deadline_at FROM run_configurations WHERE run_id=?",
                (self.identity.run_id,)).fetchone()[0]
            original = dict(connection.execute("SELECT * FROM model_attempts").fetchone())
        deadline = datetime.fromisoformat(deadline_text.replace("Z", "+00:00"))
        self.scheduler.clock = lambda: deadline - timedelta(microseconds=1)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_DEADLINE_NOT_DUE"):
            failure.request_deadline_failure(self.identity)
        self.assertFalse(active.done())
        self.assertFalse(self.wire.closing.is_set())
        self.scheduler.clock = lambda: deadline
        intent = failure.request_deadline_failure(self.identity)
        self.assertEqual(intent["origin"]["deadline_at"], deadline_text)
        self.assertEqual(intent["origin"]["error_code"], "RUN_DEADLINE_EXCEEDED")
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_DRAIN_UNVERIFIED"):
            await failure.settle_failure(self.identity, timeout=0.02)
        await asyncio.wait_for(self.wire.closing.wait(), 5)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()
            self.assertEqual((row["status"], row["stop_reason"], row["cancel_requested_at"], row["result_message_id"]),
                ("recovery_required", "RUN_DEADLINE_EXCEEDED", None, None))
            attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
            self.assertEqual(attempt["id"], original["id"])
            self.assertIsNone(attempt["local_retirement_ref"])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
        self.assertFalse(self.wire.closed)
        self.wire.close_release.set()
        result = await failure.settle_failure(self.identity, timeout=10)
        await active
        position = await self.driver.inspect()
        counts = await checkpoint_counts(self.saver)
        with self.db.snapshot() as connection:
            attempt = dict(connection.execute("SELECT * FROM model_attempts").fetchone())
            self.assertEqual((attempt["id"], attempt["request"], attempt["model_step_id"]),
                (original["id"], original["request"], step.model_step_id))
            self.assertIsNotNone(attempt["local_retirement_ref"])
            self.assertEqual(attempt["charged_tokens"], original["reserved_tokens"])
            self.assertIsNone(attempt["retry_ref"])
            outcome = loads(attempt["result"])
            self.assertFalse(outcome["response_complete"])
            self.assertIsNone(outcome["continuation_ref"])
            self.assertEqual(outcome["error_code"], "MODEL_CANCELLED")
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()
            self.assertEqual((run["status"], run["stop_reason"], run["cancel_requested_at"], run["result_message_id"]),
                ("failed", "RUN_DEADLINE_EXCEEDED", None, result["result_message_id"]))
            self.assertEqual(connection.execute("SELECT deadline_at FROM run_configurations").fetchone()[0], deadline_text)
            events = connection.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchall()
            self.assertEqual(len(events), 1)
            self.assertEqual(loads(events[0][0])["validation_status"], "not_run")
            message = connection.execute("SELECT * FROM messages WHERE id=?", (result["result_message_id"],)).fetchone()
            self.assertEqual((message["status"], message["usage_class"]), ("final", "run_result"))
            formal = connection.execute("SELECT id FROM messages WHERE run_id=? AND status='final' AND usage_class='run_result'",
                (self.identity.run_id,)).fetchall()
            self.assertEqual([row[0] for row in formal], [result["result_message_id"]])
            self.assertEqual(connection.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)
            original_counts = tuple(connection.execute("SELECT (SELECT count(*) FROM model_attempts),"
                "(SELECT count(*) FROM model_usage_evidence),(SELECT count(*) FROM model_retirements),"
                "(SELECT count(*) FROM run_events),(SELECT count(*) FROM messages)").fetchone())
        artifact = SqliteArtifactRegistry(self.db).get_artifact(result["evidence_ref"])
        evidence = loads(self.store.read_internal(artifact.reference, run_id=self.identity.run_id))
        self.assertEqual(evidence["kind"], "owned_failure.v1")
        self.assertEqual(evidence["origin"], intent["origin"])
        self.assertEqual(evidence["basis"]["models"]["attempts"][0]["id"], original["id"])
        self.assertEqual(evidence["basis"]["models"]["attempts"][0]["charged_tokens"], original["reserved_tokens"])
        self.assertTrue(self.wire.closed)
        self.assertEqual(self.transports[0].close_count, 1)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.scheduler.clock = lambda: deadline - timedelta(days=1)
        self.assertEqual(failure.request_deadline_failure(self.identity), intent)
        with patch.object(self.coordinator, "drain_for_termination", side_effect=AssertionError("receipt must not drain")), \
                patch.object(self.coordinator, "_factory", side_effect=AssertionError("receipt must not make driver")):
            self.assertEqual(await failure.settle_failure(self.identity), result)
        self.assertEqual(await self.driver.inspect(), position)
        self.assertEqual(await checkpoint_counts(self.saver), counts)
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute("SELECT (SELECT count(*) FROM model_attempts),"
                "(SELECT count(*) FROM model_usage_evidence),(SELECT count(*) FROM model_retirements),"
                "(SELECT count(*) FROM run_events),(SELECT count(*) FROM messages)").fetchone()), original_counts)


class OpenAIFacadeDeadlineTests(FacadeDeadlineContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeDeadlineTests(FacadeDeadlineContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
