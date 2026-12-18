"""Last-slot report application over the actual logical graph and two stores.

Run/config creation is A79's explicit SQL fixture. The four semantic roles use
real ChatOpenAI with offline HTTP; this is not public creation or a tool run.
"""

import asyncio
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import validate_attempt_result
from contracts.validation import loads
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime import finalization
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.finalization import RunFinalizer
from devflow.agent.state.logical_model import PreparedLogicalModel
from devflow.application.common.errors import StorageError
from tests.runtime import test_attempt_agent_runtime as support
from tests.runtime import test_logical_preparation as preparation_support


setUpModule = support.setUpModule


class LogicalCompletionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = self.fixture = support.AttemptAgentRuntimeTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        insert = preparation_support.insert_loop_run

        def four_slots(*args, **kwargs):
            return insert(*args, **dict(kwargs, max_loops=4))

        with patch.object(preparation_support, "insert_loop_run", side_effect=four_slots):
            f.setUp()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def close_original_graph(self):
        f = self.fixture
        try:
            self.assertTrue(await f.gateway.drain(timeout=5))
        finally:
            try:
                self.assertTrue(await f.coordinator.drain_cleanup())
            finally:
                # All original adapters get their drain attempt before an
                # assertion can interrupt cleanup of another retained adapter.
                results = await asyncio.gather(
                    *(driver.stop_and_drain(timeout=5) for driver in f.drivers),
                    return_exceptions=True,
                )
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
                    self.assertTrue(result.driver_stopped and result.writers_stopped)
                f.drivers.clear()

    def model_facts(self):
        f = self.fixture
        return tuple(f.rows(table) for table in (
            "model_steps", "model_attempts", "model_retirements", "agent_role_requests",
        )), f.preparations()

    def terminal_facts(self):
        f = self.fixture
        return tuple(f.rows(table) for table in (
            "runs", "messages", "run_events", "artifacts", "command_receipts", "workspace_claims",
            "graph_segments",
        )), f.accounting()

    def assert_active(self):
        f = self.fixture
        with f.db.snapshot() as db:
            self.assertEqual(tuple(db.execute(
                "SELECT status,result_message_id FROM runs WHERE id=?", (f.identity.run_id,),
            ).fetchone()), ("running", None))
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                (f.identity.run_id,)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE run_id=? AND usage_class='run_result'",
                (f.identity.run_id,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts WHERE run_id=? AND kind='run_terminal_evidence'",
                (f.identity.run_id,)).fetchone()[0], 0)

    async def test_last_allowed_report_reopens_and_finalizes_without_fifth_step(self):
        f = self.fixture
        async with open_checkpoint_store(f.path) as f.saver:
            try:
                await f.start_graph()
                with patch.object(f.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop policy")):
                    position = await f.until(lambda p: p.next_nodes == ("dispatch_decision",) and len(f.requests) == 4)
                self.assertEqual([role for role, _ in f.requests], ["planner", "actor", "evaluator", "reporter"])
                preparations = f.preparations()
                self.assertEqual(len(preparations), 4)
                self.assertTrue(all(isinstance(value, PreparedLogicalModel) for value in preparations))
                self.assertEqual([value.ordinal for value in preparations], [1, 2, 3, 4])
                self.assertEqual([value.max_loops for value in preparations], [4] * 4)
                self.assertEqual(preparations[-1].request.role, "reporter")
                steps, attempts = f.rows("model_steps"), f.rows("model_attempts")
                self.assertEqual((len(steps), len(attempts)), (4, 4))
                self.assertEqual([step["accepted_attempt_id"] for step in steps], [row["id"] for row in attempts])
                for row in attempts:
                    request, result = loads(row["request"]), loads(row["result"])
                    validate_attempt_result(result, request=request)
                    self.assertEqual((request["contract_version"], request["attempt_no"], result["status"], row["status"]),
                                     ("model-attempt.v1", 1, "completed", "completed"))
                    self.assertTrue(row["local_retirement_ref"])
                self.assertEqual([row["kind"] for row in f.rows("role_candidates")],
                                 ["plan_proposal", "step_candidate", "accept_step", "final_report"])
                original_candidates = f.rows("role_candidates")
                self.assertEqual(f.rows("agent_completion_candidates"), [])
                self.assert_active()
                model_facts = self.model_facts()
                original_account = f.accounting()
                checkpoints = await f.checkpoint_rows()
            finally:
                await self.close_original_graph()

        # Reconstruct services only after every original local owner has drained.
        f.rebuild_runtime()
        async with open_checkpoint_store(f.path) as f.saver:
            try:
                f.coordinator_for_store()
                self.assertEqual(await f.driver_factory(f.identity).inspect(), position)
                self.assertEqual(await f.checkpoint_rows(), checkpoints)
                self.assertEqual(self.model_facts(), model_facts)
                self.assertEqual(f.accounting(), original_account)
                self.assertEqual(f.rows("role_candidates"), original_candidates)
                with patch.object(f.runtime, "_build", side_effect=AssertionError("Completion rebuilt context")), \
                        patch.object(f.gateway, "request_once", side_effect=AssertionError("Completion sent another model request")), \
                        patch.object(f.runtime, "prepare_logical_model_step", side_effect=AssertionError("Completion requested a fifth slot")), \
                        patch.object(f.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop policy")):
                    await f.until(lambda p: p.kind == "completion_candidate")
                self.assertEqual(f.position.next_nodes, ("completion_gate",))
                self.assertEqual(self.model_facts(), model_facts)
                self.assertEqual([row["kind"] for row in f.rows("role_candidates")],
                                 ["plan_proposal", "step_candidate", "accept_step", "final_report"])
                self.assertEqual(f.rows("role_candidates"), original_candidates)
                candidates = f.rows("agent_completion_candidates")
                self.assertEqual(len(candidates), 1)
                candidate_id = candidates[0]["id"]
                self.assertEqual(candidates[0]["model_step_id"], preparations[-1].step.model_step_id)
                segments = f.rows("graph_segments")
                self.assertTrue(all(row["status"] == "settled" for row in segments))
                self.assertEqual(len(segments), original_account["consumed"]["graph_steps"] + 2)
                completion_account = dict(original_account,
                    consumed=dict(original_account["consumed"], graph_steps=len(segments)))
                self.assertEqual(f.accounting(), completion_account)
                segment_id = segments[-1]["id"]
                finalizer = RunFinalizer(f.scheduler, f.runtime.ledger, f.store,
                    verify_completion=f.driver.verify_completion_candidate,
                    projection_policy=ApprovalRedactionPolicy("logical-completion-test-v1", 1))
                self.assert_active()
                terminal_before = self.terminal_facts()
                final_checkpoints = await f.checkpoint_rows()
                event = finalization._event

                def fail_finished(tx, run_id, kind, payload, now):
                    if kind == "run.finished":
                        raise StorageError("injected terminal transaction failure")
                    return event(tx, run_id, kind, payload, now)

                with patch.object(finalization, "_event", side_effect=fail_finished), \
                        self.assertRaisesRegex(StorageError, "injected terminal transaction failure"):
                    await finalizer.complete(f.identity, segment_id=segment_id, candidate_id=candidate_id)
                self.assert_active()
                self.assertEqual(self.terminal_facts(), terminal_before)
                self.assertEqual(self.model_facts(), model_facts)
                self.assertEqual(await f.checkpoint_rows(), final_checkpoints)

                outcome = await finalizer.complete(f.identity, segment_id=segment_id, candidate_id=candidate_id)
                self.assertEqual(outcome["status"], "succeeded")
                with f.db.snapshot() as db:
                    run = db.execute("SELECT * FROM runs WHERE id=?", (f.identity.run_id,)).fetchone()
                    self.assertEqual((run["status"], run["result_message_id"]),
                                     ("succeeded", outcome["result_message_id"]))
                    self.assertIsNone(run["stop_reason"])
                    self.assertIsNone(run["cancel_requested_at"])
                    messages = db.execute("SELECT * FROM messages WHERE run_id=? AND usage_class='run_result'",
                                          (f.identity.run_id,)).fetchall()
                    self.assertEqual(len(messages), 1)
                    message = messages[0]
                    self.assertEqual((message["id"], message["role"], message["status"], message["content"]),
                                     (outcome["result_message_id"], "assistant", "final", None))
                    self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                                                (f.identity.run_id,)).fetchone()[0], 0)
                    finished = db.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'",
                                          (f.identity.run_id,)).fetchall()
                    self.assertEqual(len(finished), 1)
                    self.assertEqual(loads(finished[0]["payload"])["validation_status"], "not_run")
                self.assertEqual(f.store.read_projection(message["content_ref"], run_id=f.identity.run_id),
                                 b"Requirement explained.")
                self.assertEqual(self.model_facts(), model_facts)
                self.assertEqual(await f.checkpoint_rows(), final_checkpoints)
                terminal_after = self.terminal_facts()
                with patch.object(finalizer, "_verify", side_effect=AssertionError("Receipt replay read graph")), \
                        patch.object(f.store, "publish_projection", side_effect=AssertionError("Receipt replay published")), \
                        patch.object(f.store, "publish_raw", side_effect=AssertionError("Receipt replay published")):
                    self.assertEqual(await finalizer.complete(f.identity, segment_id=segment_id, candidate_id=candidate_id), outcome)
                self.assertEqual(self.terminal_facts(), terminal_after)
                self.assertEqual(self.model_facts(), model_facts)
                self.assertEqual(await f.checkpoint_rows(), final_checkpoints)
                self.assertEqual((len(f.requests), len(f.credential_reads)), (4, 4))
                account = f.accounting()
                self.assertEqual(account, completion_account)
                self.assertEqual(tuple(account["consumed"][key] for key in ("logical_steps", "model_attempts", "tokens")),
                                 (4, 4, 80))
                self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0.0})
                self.assertEqual(f.rows("tool_calls"), [])
                self.assertFalse(any(row["type"] == "budget.updated" for row in f.rows("run_events")))
            finally:
                await self.close_original_graph()


if __name__ == "__main__":
    unittest.main()
