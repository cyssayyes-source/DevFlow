"""The last allowed model step retains its actual native read through accounting."""

import asyncio
import os
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.application.common.artifacts import ArtifactRef
from tests.integration import test_logical_execution_owner as logical
from tests.models import test_execution_owner_read as native
from tests.runtime.support import RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses the original Windows owner and native workspace")
class LogicalExecutionReadTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id, native_read, streaming, question_before_plan = "openai", True, False, False
    asyncSetUp = native.ExecutionReadContract.asyncSetUp
    create_run = logical.LogicalExecutionOwnerTests.create_run
    construct = logical.LogicalExecutionOwnerTests.construct
    accounting = logical.LogicalExecutionOwnerTests.accounting
    build = native.ExecutionReadContract.build
    rows = native.ExecutionReadContract.rows
    durable = native.ExecutionReadContract.durable
    response = native.ExecutionReadContract.response
    wire_response = native.ExecutionReadContract.wire_response
    secret = native.ExecutionReadContract.secret
    transport = native.ExecutionReadContract.transport
    drain_execution = native.ExecutionReadContract.drain_execution

    async def test_last_model_loop_finishes_original_native_read_before_limit(self):
        self.assertEqual(self.catalog["version"], 18)
        self.assertEqual(self.profiled.document()["actor_tools"][0]["tool"]["version"], 18)
        with self.db.snapshot() as reader:
            self.assertEqual(tuple(reader.execute(
                "SELECT budget_limits,deadline_at FROM run_configurations WHERE run_id=?",
                (self.run["id"],)).fetchone()), (None, None))
        owner = self.build()
        self.assertEqual((self.requests, self.credential_reads), ([], []))
        self.assertEqual(self.rows("workspace_claims"), [])
        with patch.object(owner.runtime, "loop_snapshot", side_effect=AssertionError("Legacy loop gate")), \
                patch.object(owner.runtime, "persist_loop_update", side_effect=AssertionError("Legacy counters")), \
                patch.object(owner.runtime, "observation_progress", wraps=owner.runtime.observation_progress) as observed:
            driver = owner.start(self.run["id"])
            original_loop, original_watch = driver._task, driver.supervisor._task
            result = await asyncio.wait_for(driver.wait(), 360)
        self.assertEqual((result.status, result.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"), repr(result))
        self.assertEqual(result.position.next_nodes, ("loop_limit_gate",))
        self.assertIs(driver._task, original_loop)
        self.assertIs(driver.supervisor._task, original_watch)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        self.assertEqual((len(self.http_requests), len(self.credential_reads)), (2, 2))
        self.assertEqual([transport.close_count for transport in self.transports], [1, 1])
        attempts, steps = self.rows("model_attempts"), self.rows("model_steps")
        self.assertEqual((len(attempts), len(steps)), (2, 2))
        for attempt in attempts:
            request, output = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(output, request=request)
            self.assertEqual(attempt["status"], "completed")
            self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual({step["accepted_attempt_id"] for step in steps}, {row["id"] for row in attempts})
        calls, mappings, groups = self.rows("tool_calls"), self.rows("role_tool_mappings"), self.rows("tool_group_results")
        self.assertEqual((len(calls), len(mappings), len(groups)), (1, 1, 1))
        self.assertEqual((calls[0]["status"], mappings[0]["provider_call_id"]), ("succeeded", "original_native_call"))
        self.assertEqual(mappings[0]["call_id"], calls[0]["id"])
        tool_result = owner.tools.result(driver.identity, calls[0]["id"])
        self.assertTrue(tool_result.adopted)
        material = loads(self.store.read_internal(ArtifactRef(**tool_result.result["data_ref"]), run_id=self.run["id"]))
        self.assertEqual(material["data"]["lines"], ["first", "verified second"])
        self.assertEqual((self.repo / "hello.txt").read_bytes(), self.fixture_contents)
        observed.assert_awaited_once_with(driver.identity, mappings[0]["group_ref"], groups[0]["evidence_ref"])
        stored = await self.saver.aget_tuple({"configurable": {
            "thread_id": driver.identity.graph_thread_id, "checkpoint_ns": "",
            "checkpoint_id": result.position.checkpoint_id}})
        self.assertIsNotNone(stored)
        values = stored.checkpoint["channel_values"]
        self.assertEqual((values["group_ref"], values["group_evidence_ref"], values["tool_cycle_result"]),
                         (mappings[0]["group_ref"], groups[0]["evidence_ref"], "ready"))
        self.assertEqual(self.rows("agent_loop_events"), [])
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        account = self.accounting()
        self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"],
                          account["consumed"]["tokens"]), (2, 2, 40))
        self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0.0})
        self.assertEqual(self.rows("agent_loop_states"), [])
        accounts = self.rows("budget_accounts")
        self.assertEqual(len(accounts), 1)
        self.assertEqual((accounts[0]["model_attempts"], accounts[0]["consumed_tokens"],
                          accounts[0]["reserved_tokens"], accounts[0]["reserved_seconds"]), (2, 40, 0, 0))
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)
        self.assertEqual(self.runs.get(self.run["id"])["validation_status"], "not_run")
        before = self.durable()
        self.assertIs(owner.start(self.run["id"]), driver)
        self.assertEqual(await driver.wait(), result)
        self.assertEqual(owner.tools.result(driver.identity, calls[0]["id"]), tool_result)
        self.assertTrue(await owner.release_terminal(self.run["id"], timeout=60))
        self.assertEqual(self.durable(), before)
        self.assertEqual((len(self.http_requests), len(self.credential_reads)), (2, 2))
        self.assertEqual(self.runs.get(self.other_run_id)["status"], "queued")


if __name__ == "__main__":
    unittest.main()
