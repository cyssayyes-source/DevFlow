"""Repeated real read observations must reach RunGraph's no-progress route.

Only HTTP responses and node orchestration are fixtures. Sources, SDK adoption,
tool mappings, Windows reads and AgentLedger counters use actual services.
This exercises record_observation, not the full production Run or A6 takeover.
"""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import json
import os
import unittest
from unittest.mock import patch

from devflow.agent.decisions import loop_limits_reached
from devflow.agent.run_graph import compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.agent_ledger import AgentLedger
from devflow.tools.readonly import ReadOnlyTools
from tests.runtime import test_tool_progress as progress_support


class ObservationLedgerRuntime:
    """Expose only the actual ledger capabilities used by this production node."""

    def __init__(self, ledger):
        self.ledger = ledger

    async def loop_snapshot(self, identity):
        return await self.ledger.loop_snapshot(identity)

    async def persist_loop_update(self, identity, previous, update):
        await self.ledger.persist_loop_update(identity, previous, update)

    async def observation_progress(self, identity, group_ref, evidence_ref):
        return await self.ledger.observation_progress(identity, group_ref, evidence_ref)


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class ToolProgressCompositionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.support = progress_support.ToolProgressTests("test_actual_sdk_read_result_count_and_replay_use_original_decision")
        self.support.addCleanup = self.addCleanup
        self.support.addAsyncCleanup = self.addAsyncCleanup
        self.support.enterAsyncContext = self.enterAsyncContext
        configure = AgentLedger.configure

        def bounded_policy(ledger, identity, requirements, policy):
            # Set the fixture's original immutable policy through the real API.
            return configure(ledger, identity, requirements, replace(policy, max_no_progress=2))

        with patch.object(AgentLedger, "configure", bounded_policy):
            self.support.setUp()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_three_independent_actor_reads_of_unchanged_file_route_to_evaluator(self):
        await self.exercise_reads(changed=False)

    async def test_changed_file_resets_streak_and_keeps_next_actor_eligible(self):
        await self.exercise_reads(changed=True)

    async def exercise_reads(self, *, changed):
        support, reads, decisions, groups, progress_values, routes, limits = self.support, [], [], [], [], [], []
        fixture = support.fixture
        _, original_plan = await fixture.plan()
        original_content = (fixture.repo / "hello.txt").read_bytes()
        read_file = ReadOnlyTools.read_file

        def observed_read(native, arguments):
            result = read_file(native, arguments)
            reads.append((deepcopy(arguments), deepcopy(result.data)))
            return result

        async with open_checkpoint_store(fixture.data / "observation.sqlite3") as saver:
            with patch.object(ReadOnlyTools, "read_file", observed_read):
                for number in range(3):
                    if changed and number == 2:
                        (fixture.repo / "hello.txt").write_bytes(b"first\nchanged second\n")
                    decision = await fixture.adopt_role("actor", {}, "explain")
                    support.decision, support.roles = decision, fixture.roles
                    support.bind_cycle()
                    support.ledger = support.reopen_ledger()
                    support.group = await support.cycle.load_tool_group(fixture.identity, decision.group_ref)
                    self.assertEqual(len(support.group.call_ids), 1)
                    support.call_id = support.group.call_ids[0]
                    call = await support.cycle.inspect_tool_call(fixture.identity, support.group, support.call_id)
                    self.assertEqual(call.kind, "execute")
                    evidence = await support.complete(call)
                    physical = support.gateway.result(fixture.identity, support.call_id)
                    self.assertEqual((physical.status, physical.adopted), ("succeeded", True))
                    progress = await support.ledger.observation_progress(fixture.identity, decision.group_ref, evidence)
                    runtime = ObservationLedgerRuntime(support.ledger)
                    node = compile_run_graph(runtime, saver, max_tool_calls=1).builder.nodes["record_observation"].runnable
                    result = await node.ainvoke({
                        "identity": asdict(fixture.identity), "step_id": "explain", "role": "actor",
                        "group_ref": decision.group_ref, "tool_cycle_result": "ready", "group_evidence_ref": evidence,
                    })
                    loop, policy = await support.ledger.loop_snapshot(fixture.identity)
                    self.assertEqual(policy.max_no_progress, 2)
                    self.assertEqual((await support.ledger.plan_snapshot(fixture.identity)).plan, original_plan)
                    decisions.append(decision)
                    groups.append(support.group)
                    progress_values.append(progress)
                    routes.append((result["route"], result["role"]))
                    limits.append(loop_limits_reached(loop, policy, step_id="explain"))

        self.assertEqual(len(reads), 3)
        self.assertTrue(all(arguments == fixture.arguments for arguments, _ in reads))
        self.assertEqual(reads[0], reads[1])
        self.assertEqual(reads[0][1]["lines"], ["first", "needle second"])
        self.assertEqual(reads[2][1]["lines"], ["first", "changed second" if changed else "needle second"])
        self.assertEqual((fixture.repo / "hello.txt").read_bytes(), b"first\nchanged second\n" if changed else original_content)
        self.assertEqual(len(fixture.http_calls), 4)
        self.assertEqual(len({decision.source.model_step_id for decision in decisions}), 3)
        self.assertEqual(len({decision.source.attempt_id for decision in decisions}), 3)
        self.assertEqual(len({decision.source.basis.sources.assembly_id for decision in decisions}), 3)
        self.assertEqual(len({group.group_ref for group in groups}), 3)
        self.assertEqual(len({group.call_ids[0] for group in groups}), 3)
        self.assertEqual([event.kind for event in loop.events], ["observation"] * 3)
        self.assertEqual([event.event_id for event in loop.events], [group.group_ref + ":observation" for group in groups])
        with fixture.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_plans").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM model_steps").fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts a JOIN model_steps s "
                "ON s.accepted_attempt_id=a.id WHERE a.status='completed'").fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_group_results").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls WHERE status='succeeded' AND adopted=1").fetchone()[0], 3)
            recorded = db.execute("SELECT event_id,model_step_id FROM agent_loop_events ORDER BY rowid").fetchall()
        self.assertEqual([tuple(row) for row in recorded], [
            (group.group_ref + ":observation", decision.source.model_step_id)
            for group, decision in zip(groups, decisions, strict=True)
        ])
        diagnostic = json.dumps({
            "progress": [asdict(value) for value in progress_values],
            "source_validity": [decision.source.basis.sources.source_validity_digest for decision in decisions],
            "routes": routes, "limits": [sorted(value) for value in limits],
        }, sort_keys=True)
        self.assertEqual(routes, [("input_sync", "actor"), ("input_sync", "actor"),
                                 ("input_sync", "actor") if changed else ("role", "evaluator")], diagnostic)
        self.assertEqual(limits, [frozenset(), frozenset(), frozenset() if changed else frozenset({"no_progress"})], diagnostic)
        self.assertEqual(progress_values[0], progress_values[1], diagnostic)
        if changed:
            self.assertNotEqual(progress_values[1], progress_values[2], diagnostic)
        else:
            self.assertEqual(progress_values[1], progress_values[2], diagnostic)


if __name__ == "__main__":
    unittest.main()
