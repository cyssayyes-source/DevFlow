"""Persisted mapped calls resumed from their original execute checkpoint.

SDK replies and role criteria are explicit fixtures. Mapping, source validity,
approval, reservation, physical results and graph segments use actual services.
The stopped same-epoch checkpoint exercises consumption, not A6 takeover.
"""

from dataclasses import asdict, replace
import os
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.tool_cycle import compile_tool_cycle_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.patches import PatchJournal
from devflow.runtime.ports.agent import ToolCallState
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.readonly import ReadOnlyTools
from tests.agent.test_workflows import compile_workflow_root
from tests.runtime.test_tool_cycle import ToolCycleFixture


class MappedRecoveryFixture(ToolCycleFixture):
    def coordinator(self, saver):
        def factory(identity):
            graph = compile_workflow_root(
                saver, compile_tool_cycle_graph(self.cycle, max_calls=2),
                ("identity", "group_ref"), ("tool_cycle_result", "group_evidence_ref"),
            )
            self.driver = DurableGraphAdapter(graph, saver, identity)
            return self.driver
        return GraphCoordinator(self.fixture.scheduler, factory, human=self.human)

    def segment(self):
        self.sequence += 1
        return f"mapped_recovery_{self.sequence}"

    async def execution_boundary(self, coordinator):
        f = self.fixture
        position = await coordinator.start(f.identity, self.segment(), {
            "identity": asdict(f.identity), "group_ref": self.group.group_ref,
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
        })
        for _ in range(12):
            if any(task.node == "execute_one_tool" for task in position.tasks):
                return position
            if position.waits:
                self.assertTrue(self.patch_tool)
                binding = position.waits[0].binding
                current = self.human.get(f.identity, binding)
                self.human.decide(f.identity, binding, {
                    "decision": "approve", "approval_revision": binding.revision,
                    "expected_approval_version": current["version"],
                    "expected_run_version": f.runs.get(f.run["id"])["version"],
                }, idempotency_key="mapped-recovery-approval")
                position = await coordinator.resume(position, self.segment(),
                    self.human.pending_intent(f.identity, binding))
            else:
                position = await coordinator.advance(position, self.segment())
        self.fail("Mapped ToolCycle did not reach its original execution boundary")

    async def finish(self, coordinator, position):
        for _ in range(12):
            if position.kind == "completion_candidate":
                return (await self.driver.graph.aget_state(self.driver.config)).values
            self.assertFalse(position.waits)
            position = await coordinator.advance(position, self.segment())
        self.fail("Mapped ToolCycle did not return a bounded result")

    def facts(self):
        with self.fixture.db.snapshot() as db:
            return {table: [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                for table in ("role_candidates", "role_tool_groups", "role_tool_mappings",
                    "model_attempts", "tool_calls", "tool_observations", "patch_authorizations",
                    "change_sets", "file_changes")}

    def assert_group_result(self, values, expected):
        f = self.fixture
        self.assertEqual(values["tool_cycle_result"], expected)
        with f.db.snapshot() as db:
            results = db.execute("SELECT evidence_ref,document FROM tool_group_results").fetchall()
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM role_tool_mappings").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                                       (f.run["id"],)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT status FROM runs WHERE id=?", (f.run["id"],)).fetchone()[0], "running")
        self.assertEqual(len(f.http_calls), 1)
        if expected == "recovery_required":
            self.assertEqual(results, [])
            self.assertNotIn("group_evidence_ref", values)
        else:
            self.assertEqual(len(results), 1)
            self.assertEqual(values["group_evidence_ref"], results[0]["evidence_ref"])
            result = loads(results[0]["document"])
            self.assertEqual(result["group_ref"], self.group.group_ref)
            self.assertEqual([(call["call_id"], call["provider_call_id"], call["ordinal"])
                for call in result["calls"]], [(self.call_id, f.provider_call_id, 0)])

    async def consume_committed_result(self, *, unknown=False, revoke_during=False, revoke_after=False):
        await self.setup_cycle()
        self.sequence = 0
        f = self.fixture
        checkpoint = f.root / "mapped_tool_recovery.sqlite3"
        native_type = WindowsWorkspace if self.patch_tool else ReadOnlyTools
        method = "write_file" if self.patch_tool else "read_file"
        original = getattr(native_type, method)
        visits = []

        def execute(native, *args):
            visits.append(args)
            result = original(native, *args)
            if revoke_during:
                self.revoke()
            if unknown:
                raise RuntimeError("Physical operation completed without its observation")
            return result

        async with open_checkpoint_store(checkpoint) as saver:
            coordinator = self.coordinator(saver)
            with patch.object(native_type, method, side_effect=AssertionError("No operation before dispatch")):
                position = await self.execution_boundary(coordinator)
            snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
            original_call = ToolCallState(**snapshot.tasks[0].state.values["call_state"])
            self.assertEqual((original_call.call_id, original_call.kind), (self.call_id, "execute"))
            # Complete the actual Gateway operation while the graph remains at
            # dispatch, then reopen its unchanged checkpoint to consume the fact.
            with patch.object(native_type, method, execute):
                observed = await self.cycle.execute_tool_once(f.identity, self.group, original_call)
            expected = "unknown" if unknown else "stale" if revoke_during else "known"
            self.assertEqual(observed.kind, expected)
            record = self.gateway.result(f.identity, self.call_id)
            self.assertEqual((record.status, record.adopted),
                             ("unknown" if unknown else "succeeded", not (unknown or revoke_during)))
            if revoke_after:
                self.revoke()
                observed = replace(observed, kind="stale")
            self.assertEqual(await self.driver.inspect(), position)
            snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
            self.assertNotIn("observation", snapshot.tasks[0].state.values)
            self.assertNotIn("tool_cycle_result", snapshot.values)
            facts = self.facts()
            drain = await self.driver.stop_and_drain(timeout=5)
            self.assertTrue(drain.driver_stopped and drain.writers_stopped)
            self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))

        self.roles = f.role_service()
        self.bind_cycle()
        with (
            patch.object(ReadOnlyToolGateway, "prepare", side_effect=AssertionError("No reprepare")),
            patch.object(ReadOnlyToolGateway, "execute", side_effect=AssertionError("No redispatch")),
            patch.object(PatchJournal, "prepare", side_effect=AssertionError("No patch reprepare")),
            patch.object(native_type, method, side_effect=AssertionError("No physical replay")),
        ):
            self.assertEqual(await self.cycle.load_tool_group(f.identity, self.group.group_ref), self.group)
            async with open_checkpoint_store(checkpoint) as saver:
                values = await self.finish(self.coordinator(saver), position)
            self.assertEqual(self.gateway.result(f.identity, self.call_id), record)
            self.assertEqual(await self.cycle.execute_tool_once(f.identity, self.group, original_call), observed)
        self.assertEqual(self.facts(), facts)
        self.assertEqual(len(visits), 2 if self.patch_tool and not unknown else 1)
        self.assert_group_result(values, "recovery_required" if unknown else "needs_sync" if revoke_during or revoke_after else "ready")
        if revoke_during:
            with f.db.snapshot() as db:
                cursor = db.execute("SELECT received_input_seq,applied_input_seq,context_revision FROM runs WHERE id=?",
                                    (f.run["id"],)).fetchone()
                observation = db.execute("SELECT adopted FROM tool_observations").fetchone()
                self.assertEqual(tuple(cursor), (0, 0, 0))
                self.assertEqual(tuple(observation), (0,))


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class MappedReadRecoveryTests(MappedRecoveryFixture, unittest.IsolatedAsyncioTestCase):
    async def test_reopened_execute_checkpoint_reuses_original_success(self):
        await self.consume_committed_result()

    async def test_reopened_execute_checkpoint_preserves_unknown(self):
        await self.consume_committed_result(unknown=True)

    async def test_source_only_revocation_after_reservation_preserves_physical_result(self):
        await self.consume_committed_result(revoke_during=True)

    async def test_source_revoked_after_adoption_keeps_original_result_but_routes_sync(self):
        await self.consume_committed_result(revoke_after=True)

    async def test_revoked_source_at_execute_checkpoint_closes_without_reservation(self):
        await self.setup_cycle()
        self.sequence = 0
        f = self.fixture
        checkpoint = f.root / "revoked_tool_checkpoint.sqlite3"
        async with open_checkpoint_store(checkpoint) as saver:
            position = await self.execution_boundary(self.coordinator(saver))
        self.revoke()
        self.roles = f.role_service()
        self.bind_cycle()
        with (
            patch.object(ReadOnlyToolGateway, "prepare", side_effect=AssertionError("No stale preparation")),
            patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("No stale execution")),
        ):
            async with open_checkpoint_store(checkpoint) as saver:
                values = await self.finish(self.coordinator(saver), position)
        self.assert_group_result(values, "needs_sync")
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            closure = db.execute("SELECT call_id,reason FROM tool_group_closures").fetchall()
            self.assertEqual([tuple(row) for row in closure], [(self.call_id, "superseded")])


@unittest.skipUnless(os.name == "nt", "Actual Windows writes required")
class MappedPatchRecoveryTests(MappedRecoveryFixture, unittest.IsolatedAsyncioTestCase):
    patch_tool = True

    async def test_approved_patch_result_reopens_without_repeating_writes(self):
        await self.consume_committed_result()
        self.assertEqual((self.fixture.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.fixture.repo / "two.txt").read_bytes(), b"updated two.txt\n")

    async def test_unknown_after_write_reopens_without_more_writes_or_group_evidence(self):
        await self.consume_committed_result(unknown=True)
        self.assertEqual((self.fixture.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.fixture.repo / "two.txt").read_bytes(), b"second\n")


if __name__ == "__main__":
    unittest.main()
