"""Observation counter reentry over RunGraph and durable SQLite fixture facts.

Model/tool dispatch and the counter ledger use AgentRuntimeFixture. The killed
process and checkpoint store are real; this is not A's ledger or A6 takeover.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from devflow.agent.decisions import DecisionError
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.run_graph import ObservationProgress, compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import GraphIdentity, GraphPosition
from tests.agent.test_run_graph import AgentRuntimeFixture


def forbid_dispatch(runtime):
    stack = ExitStack()
    for method in ("prepare_role_request", "prepare_model_step", "request_model_once", "execute_tool_once"):
        stack.enter_context(patch.object(runtime, method, AsyncMock(side_effect=AssertionError("Unexpected dispatch: " + method))))
    return stack


async def observation_worker(root, encoded_position):
    origin = decode_graph_document(encoded_position, expected_type=GraphPosition)
    runtime = AgentRuntimeFixture(root / "ledger.db")
    persist = runtime.persist_loop_update

    async def committed_barrier(identity, previous, update):
        await persist(identity, previous, update)
        if update.state.events[-1].kind == "observation":
            print(json.dumps({"phase": "observation_committed"}), flush=True)
            await asyncio.Event().wait()

    runtime.persist_loop_update = committed_barrier
    try:
        with forbid_dispatch(runtime):
            async with open_checkpoint_store(root / "graph.db") as saver:
                driver = DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, origin.identity)
                await driver.advance(origin)
    finally:
        runtime.close()


class ObservationRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.runtime = AgentRuntimeFixture(self.root / "ledger.db")
        self.identity = GraphIdentity("run-1", "thread-1", 1, "run-candidate.v1", 1)

    def tearDown(self):
        self.runtime.close()
        self.directory.cleanup()

    def initial(self):
        return {"identity": asdict(self.identity), "trigger_ref": "initial-snapshot",
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}

    def observation_state(self):
        return {**self.initial(), "role": "actor", "step_id": "step-one", "group_ref": "group-one",
                "tool_cycle_result": "ready", "group_evidence_ref": "group-evidence"}

    def driver(self, saver):
        return DurableGraphAdapter(compile_run_graph(self.runtime, saver, max_tool_calls=4), saver, self.identity)

    def action_facts(self):
        return self.runtime.db.execute("SELECT key,value FROM receipts WHERE key!='loop' ORDER BY key").fetchall()

    async def assert_single_observation(self):
        loop, _ = await self.runtime.loop_snapshot(self.identity)
        observations = [event for event in loop.events if event.kind == "observation"]
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0].event_id, "group-one:observation")
        self.assertEqual(observations[0].step_id, "step-one")
        self.assertEqual((observations[0].action_digest, observations[0].preconditions_digest,
                          observations[0].evidence_digest), ("a" * 64, "b" * 64, "c" * 64))
        return loop

    async def test_same_group_and_digests_reuse_count_when_evidence_reference_changes(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            node = compile_run_graph(self.runtime, saver, max_tool_calls=4).builder.nodes["record_observation"].runnable
            state = self.observation_state()
            with forbid_dispatch(self.runtime):
                first = await node.ainvoke(state)
                saved = await self.assert_single_observation()
                self.assertEqual(await node.ainvoke(state), first)
                second = await node.ainvoke({**state, "group_evidence_ref": "group-evidence-republished"})
            self.assertEqual(second["trigger_ref"], "group-evidence-republished")
            self.assertEqual(second["route"], "input_sync")
            self.assertEqual(await self.assert_single_observation(), saved)
            self.assertEqual(len(saved.events), 1)

    async def test_same_group_changed_digest_conflicts_without_increment(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            node = compile_run_graph(self.runtime, saver, max_tool_calls=4).builder.nodes["record_observation"].runnable
            state = self.observation_state()
            await node.ainvoke(state)
            saved = await self.assert_single_observation()
            progress = ObservationProgress("a" * 64, "b" * 64, "c" * 64)
            for field in ("action_digest", "preconditions_digest", "evidence_digest"):
                with self.subTest(field=field), forbid_dispatch(self.runtime), patch.object(
                    self.runtime, "observation_progress", AsyncMock(return_value=replace(progress, **{field: "d" * 64})),
                ), patch.object(self.runtime, "persist_loop_update", AsyncMock(side_effect=AssertionError("Conflicting count persisted"))):
                    with self.assertRaisesRegex(DecisionError, "COUNTER_EVENT_CONFLICT"):
                        await node.ainvoke({**state, "group_evidence_ref": "changed-evidence-" + field})
                    self.assertEqual(await self.assert_single_observation(), saved)
            self.assertEqual(len(saved.events), 1)

    async def test_kill_after_observation_commit_resumes_actual_checkpoint_without_redispatch(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            origin = await driver.start(self.initial())
            for _ in range(40):
                if self.runtime.executed == ["call-one", "call-two"]:
                    break
                origin = await driver.advance(origin)
            else:
                self.fail("Tool group did not reach its persisted final cursor")
            self.assertEqual(self.runtime.model_requests, ["planner", "actor"])
            self.assertTrue(any(task.node == "verify_message_group" for task in origin.tasks))
            self.assertEqual([event.kind for event in (await self.runtime.loop_snapshot(self.identity))[0].events], ["actor_round"])
            facts = self.action_facts()
            drain = await driver.stop_and_drain(timeout=5)
            self.assertTrue(drain.driver_stopped and drain.writers_stopped)
            self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))
        self.runtime.close()

        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "tests.agent.test_observation_recovery", "--observation-worker", str(self.root),
                encode_graph_document(origin).decode(), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            line = await asyncio.wait_for(process.stdout.readline(), timeout=20)
            if not line:
                _, errors = await asyncio.wait_for(process.communicate(), timeout=5)
                self.fail("Observation worker exited before commit: " + errors.decode(errors="replace"))
            self.assertEqual(json.loads(line), {"phase": "observation_committed"})
        finally:
            if process is not None:
                if process.returncode is None:
                    process.kill()
                await asyncio.wait_for(process.communicate(), timeout=10)
            self.runtime = AgentRuntimeFixture(self.root / "ledger.db")
        self.assertNotEqual(process.returncode, 0)
        saved = await self.assert_single_observation()
        self.assertEqual([event.kind for event in saved.events], ["actor_round", "observation"])
        self.assertEqual(self.action_facts(), facts)

        with forbid_dispatch(self.runtime):
            async with open_checkpoint_store(self.root / "graph.db") as saver:
                driver = self.driver(saver)
                current = await driver.inspect()
                self.assertNotEqual(current.checkpoint_id, origin.checkpoint_id)
                self.assertEqual(current.next_nodes, ("record_observation",))
                snapshot = await driver.graph.aget_state(driver.config)
                self.assertEqual(snapshot.values["tool_cycle_result"], "ready")
                self.assertEqual(snapshot.values["group_evidence_ref"], "group-evidence")
                self.assertEqual(snapshot.values["route"], "tools")
                self.assertNotEqual(snapshot.values["trigger_ref"], "group-evidence")
                resumed = await driver.advance(current)
                self.assertEqual(resumed.next_nodes, ("input_sync",))
                values = (await driver.graph.aget_state(driver.config)).values
                self.assertEqual((values["route"], values["trigger_ref"]), ("input_sync", "group-evidence"))
                drain = await driver.stop_and_drain(timeout=5)
                self.assertTrue(drain.driver_stopped and drain.writers_stopped)
                self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))
        self.assertEqual(await self.assert_single_observation(), saved)
        self.assertEqual(self.action_facts(), facts)
        self.assertEqual(self.runtime.model_requests, [])
        self.assertEqual(self.runtime.executed, [])


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--observation-worker":
        asyncio.run(observation_worker(Path(sys.argv[2]), sys.argv[3].encode()))
    else:
        unittest.main()
