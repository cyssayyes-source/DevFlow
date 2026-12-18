"""Opt-in reproducer for B-BUG-005; the final trigger assertion currently fails.

The controlled window invokes the exact original dispatch node without a saver
write, then releases the original coordinator to reenter that checkpoint. This
is a same-owner business/checkpoint replay test, not process-death takeover.
"""

import asyncio
from dataclasses import replace
import json
import os
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.logical_run import compile_logical_run_graph
from devflow.runtime.ports.agent import ModelOutcome
from devflow.application.common.errors import AdmissionDenied
from devflow.tools.validation import canonical_bytes
from tests.integration import test_logical_execution_owner as support
from tests.runtime.test_attempt_dispatch import setUpModule


@unittest.skipUnless(os.name == "nt", "Original Windows registered owner")
class LogicalReplanProbe(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = support.LogicalExecutionOwnerTests()
        f = self.f
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        await f.asyncSetUp()
        original_response = f.response

        def response(spec, request):
            if spec.document()["role"] != "actor":
                return original_response(spec, request)
            f.requests.append(("actor", request))
            payload = {"kind": "replan_request", "rationale": "Reorder the original work",
                       "evidence_ids": []}
            return f.wire_response({"status": "completed", "output": [{
                "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": canonical_bytes(payload).decode()}]}],
                "usage": {"input_tokens": 13, "output_tokens": 7}})

        f.response = response
        self.reached, self.release = asyncio.Event(), asyncio.Event()
        self.original_position = None

    async def checkpoints(self):
        return tuple([tuple(await self.f.saver.conn.execute_fetchall(
            "SELECT * FROM " + table + " ORDER BY rowid")) for table in ("checkpoints", "writes")])

    async def test_committed_replan_reenters_original_checkpoint_without_recount(self):
        f = self.f
        owner = f.build()
        original_advance = owner.coordinator.advance
        graph_returns = []

        async def hold_original(position, segment_id, *args, **kwargs):
            if (self.original_position is None and position.next_nodes == ("dispatch_decision",)
                    and len(f.requests) == 2):
                self.original_position = position
                self.reached.set()
                await self.release.wait()
            result = await original_advance(position, segment_id, *args, **kwargs)
            if position == self.original_position:
                graph_returns.append(result)
            return result

        f.release_request.set()
        try:
            with patch.object(owner.coordinator, "advance", side_effect=hold_original), \
                    patch.object(owner.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop gate")), \
                    patch.object(owner.runtime, "persist_loop_update", side_effect=AssertionError("Legacy counter")):
                driver = owner.start(f.run["id"])
                async with asyncio.timeout(240):
                    reached = asyncio.create_task(self.reached.wait())
                    try:
                        await asyncio.wait({reached, driver._task}, return_when=asyncio.FIRST_COMPLETED)
                        self.assertTrue(self.reached.is_set(),
                            driver._task.result() if driver._task.done() else "Missing dispatch boundary")
                    finally:
                        reached.cancel()
                        await asyncio.gather(reached, return_exceptions=True)
                position = self.original_position
                self.assertEqual(driver.position, position)
                original = owner.coordinator._stopped_reader(position).driver
                saved = await original.graph.aget_state(original.config)
                self.assertEqual((saved.next, saved.values["role"]), (("dispatch_decision",), "actor"))
                self.assertEqual(f.rows("agent_replans"), [])
                before_checkpoints = await self.checkpoints()
                first = await original.graph.builder.nodes["dispatch_decision"].runnable.ainvoke(saved.values)
                self.assertEqual(first["route"], "input_sync")
                replan, = f.rows("agent_replans")
                invalidation, = f.rows("agent_plan_invalidations")
                self.assertEqual(first["trigger_ref"], replan["reason_ref"])
                self.assertEqual(invalidation["reason"], "replan_requested")
                self.assertEqual(await self.checkpoints(), before_checkpoints)
                self.assertEqual(f.rows("agent_loop_states"), [])
                self.assertEqual(f.rows("agent_loop_events"), [])
                self.assertEqual([role for role, _ in f.requests], ["planner", "actor"])

                # Reconstruct the B adapter over the actual unchanged saver;
                # no epoch/owner replacement or business history rewrite occurs.
                reopened = DurableGraphAdapter(compile_logical_run_graph(owner.runtime, f.saver,
                    logical_runtime=owner.runtime, retry_resolver=owner.runtime.model_retries,
                    max_tool_calls=1), f.saver, driver.identity)
                try:
                    self.assertEqual(await reopened.inspect(), position)
                finally:
                    stopped = await reopened.stop_and_drain(timeout=5)
                    self.assertTrue(stopped.driver_stopped and stopped.writers_stopped)
                self.assertEqual(await self.checkpoints(), before_checkpoints)

                decision = await owner.runtime.load_role_decision(driver.identity,
                    ModelOutcome(**saved.values["model_outcome"]))
                before = tuple(f.rows("agent_replans"))
                self.assertEqual(await owner.runtime.record_replan(driver.identity, decision), first["trigger_ref"])
                with self.assertRaises(AdmissionDenied):
                    await owner.runtime.record_replan(driver.identity, replace(decision, reason_ref="foreign"))
                self.assertEqual(tuple(f.rows("agent_replans")), before)

                with patch.object(owner.runtime, "_build", side_effect=AssertionError("Context beyond last loop")), \
                        patch.object(owner.models, "request_once", side_effect=AssertionError("Third model request")):
                    self.release.set()
                    outcome = await asyncio.wait_for(driver.wait(), 180)

            self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
            await asyncio.wait_for(driver.supervisor.wait(), 10)
            self.assertEqual(len(graph_returns), 1)
            self.assertEqual(graph_returns[0].next_nodes, ("input_sync",))
            next_planner = f.rows("agent_role_requests")[-1]
            self.assertEqual(next_planner["role"], "planner")
            self.assertEqual(f.rows("agent_replans"), [replan])
            self.assertEqual(f.rows("agent_plan_invalidations"), [invalidation])
            self.assertEqual([role for role, _ in f.requests], ["planner", "actor"])
            self.assertEqual(len(f.http_requests), 2)
            self.assertEqual([item.close_count for item in f.transports], [1, 1])
            self.assertEqual(f.rows("agent_loop_states"), [])
            self.assertEqual(f.rows("agent_loop_events"), [])
            self.assertEqual(f.rows("workspace_claims"), [])
            self.assertEqual(f.rows("tool_calls"), [])
            self.assertEqual(f.rows("agent_completion_candidates"), [])
            self.assertTrue(all(row["status"] == "settled" for row in f.rows("graph_segments")))
            account = f.accounting()
            self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"],
                              account["consumed"]["tokens"]), (2, 2, 40))
            self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0.0})
            self.assertEqual(len([row for row in f.rows("run_events") if row["type"] == "run.finished"]), 1)
            self.assertEqual(f.runs.get(f.run["id"])["validation_status"], "not_run")
            self.assertTrue(await owner.release_terminal(f.run["id"]))
            print(json.dumps({"checkpoint_id": position.checkpoint_id,
                "original_trigger_ref": saved.values["trigger_ref"],
                "committed_replan_reason_ref": replan["reason_ref"],
                "first_dispatch_trigger_ref": first["trigger_ref"],
                "next_planner_purpose_ref": next_planner["purpose_ref"],
                "roles": [role for role, _ in f.requests],
                "replan_rows": len(f.rows("agent_replans")),
                "logical_steps": account["consumed"]["logical_steps"],
                "status": outcome.status, "stop_reason": outcome.reason,
                "claim_count": len(f.rows("workspace_claims")),
                "transport_closes": [item.close_count for item in f.transports]}, sort_keys=True), flush=True)
            self.assertEqual(next_planner["purpose_ref"], replan["reason_ref"])
        finally:
            self.release.set()


if __name__ == "__main__":
    unittest.main()
