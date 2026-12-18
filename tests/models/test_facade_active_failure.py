"""Both SDK roots retain their original cleanup and active-time failure cause."""

import asyncio
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.failure import RunFailureService
from devflow.application.common.errors import AdmissionDenied
from tests.integration.test_graph_retirement import checkpoint_counts
from tests.models.test_facade_active_time import FacadeActiveTimeContract
from tests.models.test_owned_graph_stop import OwnedGraphStopContract
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeActiveFailureContract:
    streaming = True
    asyncSetUp = OwnedGraphStopContract.asyncSetUp
    http_transport = OwnedGraphStopContract.http_transport
    start_stream = OwnedGraphStopContract.start_stream
    open_graph = FacadeActiveTimeContract.open_graph
    facts = FacadeActiveTimeContract.facts

    def setUp(self):
        FacadeActiveTimeContract.setUp(self)
        self.delay_close = True

    def response(self, spec, request):
        result = OwnedGraphStopContract.response(self, spec, request)
        wire = self.wire

        def release_original():
            self.gateway.signal_stop(self.identity)
            self.coordinator.signal_stop(self.identity)
            wire.close_release.set()
            wire.release.set()

        self.addCleanup(release_original)
        return result

    def persisted(self):
        with self.db.snapshot() as connection:
            result = {table: [dict(row) for row in connection.execute(
                "SELECT * FROM " + table + " WHERE run_id=? ORDER BY rowid", (self.identity.run_id,))]
                for table in ("model_attempts", "budget_accounts", "active_time_runs", "active_time_intervals",
                              "run_events", "messages", "role_candidates", "workspace_claims")}
            for table in ("model_usage_evidence", "model_retirements"):
                result[table] = [dict(row) for row in connection.execute(
                    "SELECT evidence.* FROM " + table + " evidence JOIN model_attempts attempt "
                    "ON attempt.id=evidence.attempt_id WHERE attempt.run_id=? ORDER BY evidence.rowid",
                    (self.identity.run_id,))]
            return result

    async def test_exhaustion_retains_original_owner_until_cleanup_and_replays_without_clocks(self):
        step, active = await self.start_stream()
        failure = RunFailureService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("b_active_stream_v1", 1))
        before = self.facts()
        original = self.persisted()["model_attempts"][0]
        due = before["interval"]["origin_ns"] + before["limit_ns"]
        self.elapsed_ns = due - 1
        with self.assertRaisesRegex(AdmissionDenied, "RUN_ACTIVE_TIME_NOT_DUE"):
            failure.request_active_failure(self.identity)
        self.assertEqual(self.facts(), before)
        self.assertFalse(active.done())
        self.assertFalse(self.wire.closing.is_set())

        self.elapsed_ns = due
        intent = failure.request_active_failure(self.identity)
        origin = intent["origin"]
        self.assertEqual((origin["error_code"], origin["total_ns"], origin["limit_ns"]),
                         ("RUN_ACTIVE_TIME_EXCEEDED", before["limit_ns"], before["limit_ns"]))
        self.assertEqual((origin["interval_id"], origin["owner_token"], origin["high_water_ns"]),
                         (before["interval"]["id"], before["interval"]["owner_token"], due))
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_DRAIN_UNVERIFIED"):
            await failure.settle_failure(self.identity, timeout=0.02)
        await asyncio.wait_for(self.wire.closing.wait(), 5)
        retained = self.persisted()
        self.assertEqual(len(retained["workspace_claims"]), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in retained["run_events"]))
        self.assertFalse(any(row["usage_class"] == "run_result" for row in retained["messages"]))
        self.assertIsNone(retained["model_attempts"][0]["local_retirement_ref"])
        self.assertFalse(self.wire.closed)

        entered = asyncio.Event()
        drain = self.gateway.drain_run

        async def tracked_drain(*args, **kwargs):
            entered.set()
            return await drain(*args, **kwargs)

        with patch.object(self.gateway, "drain_run", side_effect=tracked_drain):
            waiter = asyncio.create_task(failure.settle_failure(self.identity, timeout=10))
            await asyncio.wait_for(entered.wait(), 5)
            settlement = failure._settlements[self.identity]
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertFalse(settlement.done())
            self.assertFalse(active.cancelled())
            self.assertEqual(self.persisted(), retained)
            self.elapsed_ns = due + 6_000_000_000
            self.wire.close_release.set()
            result = await failure.settle_failure(self.identity, timeout=10)
            self.assertEqual(await settlement, result)
        await active

        final = self.persisted()
        measured = self.facts()
        self.assertEqual((measured["total_ns"], measured["interval"]["id"], measured["interval"]["close_reason"]),
                         (before["limit_ns"] + 6_000_000_000, origin["interval_id"], "terminal"))
        self.assertEqual(len(final["active_time_intervals"]), 1)
        self.assertEqual(len(final["model_attempts"]), 1)
        attempt = final["model_attempts"][0]
        self.assertEqual((attempt["id"], attempt["request"], attempt["model_step_id"]),
                         (original["id"], original["request"], step.model_step_id))
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(attempt["charged_tokens"], original["reserved_tokens"])
        self.assertGreater(attempt["charged_tokens"], 0)
        self.assertIsNone(attempt["retry_ref"])
        self.assertIsNone(attempt["retry_at"])
        outcome = loads(attempt["result"])
        self.assertEqual(outcome["error_code"], "MODEL_CANCELLED")
        self.assertFalse(outcome["response_complete"])
        self.assertIsNone(outcome["continuation_ref"])
        self.assertEqual((len(final["model_usage_evidence"]), len(final["model_retirements"])), (1, 1))
        self.assertEqual((final["role_candidates"], final["workspace_claims"]), ([], []))
        account = final["budget_accounts"][0]
        self.assertEqual((account["active_seconds"], account["reserved_seconds"], account["consumed_tokens"],
                          account["reserved_tokens"]),
                         (measured["total_ns"] / 1_000_000_000, 0, original["reserved_tokens"], 0))
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()
            self.assertEqual((run["status"], run["stop_reason"], run["cancel_requested_at"], run["result_message_id"]),
                             ("failed", "RUN_ACTIVE_TIME_EXCEEDED", None, result["result_message_id"]))
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps WHERE id=?",
                                                 (step.model_step_id,)).fetchone()[0])
        finished = [row for row in final["run_events"] if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(loads(finished[0]["payload"])["validation_status"], "not_run")
        formal = [row for row in final["messages"] if row["usage_class"] == "run_result" and row["status"] == "final"]
        self.assertEqual([row["id"] for row in formal], [result["result_message_id"]])
        record = SqliteArtifactRegistry(self.db).get_artifact(result["evidence_ref"])
        evidence = loads(self.store.read_internal(record.reference, run_id=self.identity.run_id))
        self.assertEqual(evidence["origin"], origin)
        self.assertEqual(evidence["basis"]["models"]["attempts"][0]["id"], original["id"])
        self.assertTrue(self.wire.closed)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual([transport.close_count for transport in self.transports], [1])

        position = await self.driver.inspect()
        counts = await checkpoint_counts(self.saver)
        with patch.object(self.timer, "_clock", side_effect=AssertionError("receipt must not measure")), \
                patch.object(self.scheduler, "clock", side_effect=AssertionError("receipt must not redate")), \
                patch.object(self.coordinator, "drain_for_termination", side_effect=AssertionError("receipt must not drain")), \
                patch.object(self.coordinator, "_factory", side_effect=AssertionError("receipt must not create driver")):
            self.assertEqual(failure.request_active_failure(self.identity), intent)
            self.assertEqual(await failure.settle_failure(self.identity), result)
        self.assertEqual(self.facts(), measured)
        self.assertEqual(self.persisted(), final)
        self.assertEqual(await self.driver.inspect(), position)
        self.assertEqual(await checkpoint_counts(self.saver), counts)


class OpenAIFacadeActiveFailureTests(FacadeActiveFailureContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeActiveFailureTests(FacadeActiveFailureContract, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
