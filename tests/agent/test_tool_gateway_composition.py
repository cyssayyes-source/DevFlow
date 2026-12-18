"""ToolCycle over real approval, patch journal, artifacts and Windows writes.

The singleton call group, provider/source mapping and workflow root are fixture
orchestration, not production adopted-model mapping or A6 ownership takeover.
All approval, reservation, result and file-change facts belong to A's services.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import os
import threading
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document
from devflow.agent.tool_cycle import (
    ToolCallState, ToolGroup, ToolObservation, compile_tool_cycle_graph,
)
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.human import HumanWaitService
from devflow.runtime.patches import PatchJournal
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.graph import DrainEvidence
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes
from tests.agent.test_workflows import compile_workflow_root
from tests.integration.test_patch_gateway import NOW, PatchFixture


class FixedPatchRuntime:
    """Test routing only; the Gateway remains the final execution authority."""

    group = ToolGroup("fixture-patch-group", ("patch",))

    def __init__(self, fixture, request, prepared=None):
        self.fixture, self.request, self.prepared = fixture, request, prepared
        self.gateway, self.human = fixture.gateway, fixture.human
        self.dispatches = 0
        self.verifications = 0

    def check(self, identity, group, call_id="patch"):
        if identity != self.fixture.identity or group != self.group or call_id != "patch":
            raise AssertionError("Fixture mapping changed its original identity")

    @staticmethod
    def observation(result):
        if result.projection_ref is None or result.status not in {"succeeded", "unknown"}:
            raise AssertionError("Expected a persisted success or unknown result")
        if result.status == "succeeded" and not result.adopted:
            raise AssertionError("Fixture success must have been adopted")
        kind = "unknown" if result.status == "unknown" else "known"
        return ToolObservation(result.call_id, kind, result.projection_ref)

    async def load_tool_group(self, identity, group_ref):
        self.check(identity, ToolGroup(group_ref, ("patch",)))
        return self.group

    async def inspect_tool_call(self, identity, group, call_id):
        self.check(identity, group, call_id)
        result = self.gateway.result(identity, call_id)
        if result is not None:
            observation = self.observation(result)
            return ToolCallState(call_id, observation.kind, observation.evidence_ref)
        with self.fixture.db.snapshot() as connection:
            approval = connection.execute(
                "SELECT status,decision,settled FROM approvals "
                "WHERE request_id=? AND run_id=? AND call_id=?",
                (self.request.request_id, identity.run_id, call_id),
            ).fetchone()
        if approval is not None and tuple(approval) == ("approved", "approve", 1):
            return ToolCallState(call_id, "execute", self.request.proposal_ref)
        return ToolCallState(call_id, "approval", self.request.proposal_ref, self.request)

    async def execute_tool_once(self, identity, group, call):
        self.check(identity, group, call.call_id)
        result = self.gateway.result(identity, call.call_id)
        if result is None:
            if self.prepared is None:
                raise AssertionError("Reopened fixture cannot prepare another write")
            self.dispatches += 1
            result = await self.gateway.execute(self.prepared)
        return self.observation(result)

    async def verify_tool_group(self, identity, group):
        self.check(identity, group)
        result = self.gateway.result(identity, "patch")
        if result is None or result.status != "succeeded" or not result.adopted or result.observation_id is None:
            raise AssertionError("Fixture group has no adopted successful observation")
        self.verifications += 1
        # This singleton fixture uses its real result projection as group evidence.
        return self.observation(result).evidence_ref

    async def record_tool_denied(self, *args):
        raise AssertionError("Denied routing is outside this fixture")

    async def close_tool_group(self, *args):
        raise AssertionError("Stale routing is outside this fixture")

    async def prepare_wait(self, *args):
        return await self.human.prepare_wait(*args)

    async def recheck_wait_entry(self, *args):
        return await self.human.recheck_wait_entry(*args)

    async def inspect_wait_entry(self, *args):
        return await self.human.inspect_wait_entry(*args)

    async def settle_unentered_wait(self, *args):
        return await self.human.settle_unentered_wait(*args)

    async def after_wait(self, *args):
        return await self.human.after_wait(*args)


@unittest.skipUnless(os.name == "nt", "Real Windows writes required")
class ToolGatewayCompositionTests(PatchFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_patch(production_catalog=True)
        self.segment = 0
        self.drivers = []
        self.prepared = self.prepare()
        arguments = self.gateway.plan(self.prepared)
        document = self.gateway._document(self.prepared)
        display = self.store.publish_projection(
            self.run["id"], canonical_bytes(document["request"]["arguments"]),
            projection_rule_version=1, source_artifact_id=arguments.reference.artifact_id,
        )
        with self.db.transaction() as tx:
            self.artifacts.register(tx, display, kind="test_review", created_at=NOW)
            tx.commit()
        review = {
            "tool_name": "apply_patch", "tool_version": 1,
            "arguments_hash": arguments.reference.sha256,
            "arguments_display": {"mode": "reference", "content_ref": asdict(display.reference)},
            "cwd": ".",
            "execution_policy_digest": self.runs.configuration(self.run["id"])["execution_policy_digest"],
            "policy_summary": "Approved writes to the exact listed paths in controlled local mode.",
            "permissions": [{"capability": "filesystem_write", "scope": "paths",
                "paths": [item["path"] for item in document["request"]["arguments"]["operations"]],
                "description": "Exact patch targets"}],
            "redaction_policy_version": "test-v1",
        }
        self.request = self.journal.stage_approval(
            self.human, self.identity, "patch", request_id="approve_patch", review=review,
        )
        self.runtime = FixedPatchRuntime(self, self.request, self.prepared)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def segment_id(self):
        self.segment += 1
        return f"segment_{self.segment}"

    def driver(self, saver, identity):
        graph = compile_workflow_root(
            saver, compile_tool_cycle_graph(self.runtime, max_calls=1),
            ("identity", "group_ref"),
            ("tool_cycle_result", "group_evidence_ref", "wait_consumption"),
        )
        driver = DurableGraphAdapter(graph, saver, identity)
        self.drivers.append(driver)
        return driver

    def coordinator(self, saver):
        return GraphCoordinator(self.scheduler, lambda identity: self.driver(saver, identity), human=self.human)

    async def execution_boundary(self, coordinator):
        initial = {"identity": asdict(self.identity), "group_ref": self.runtime.group.group_ref,
                   "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("Write before consumption")):
            position = await coordinator.start(self.identity, self.segment_id(), initial)
            for _ in range(8):
                if position.waits:
                    break
                position = await coordinator.advance(position, self.segment_id())
            else:
                self.fail("Nested approval did not reach its real interrupt")
            self.assertEqual(position.kind, "human_wait")
            self.assertGreaterEqual(position.waits[0].checkpoint_namespace.count("|"), 1)
            binding = position.waits[0].binding
            current = self.human.get(self.identity, binding)
            self.human.decide(self.identity, binding, {
                "decision": "approve", "approval_revision": binding.revision,
                "expected_approval_version": current["version"],
                "expected_run_version": self.runs.get(self.run["id"])["version"],
            }, idempotency_key="decision")
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT settled FROM approvals").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 0)
            position = await coordinator.resume(
                position, self.segment_id(), self.human.pending_intent(self.identity, binding),
            )
            self.assert_consumed()
            for _ in range(8):
                if any(task.node == "execute_one_tool" for task in position.tasks):
                    break
                position = await coordinator.advance(position, self.segment_id())
            else:
                self.fail("Consumed approval did not reach the execution boundary")
        self.assertEqual(self.runtime.dispatches, 0)
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"original\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")
        return position

    def assert_consumed(self):
        with self.db.snapshot() as connection:
            row = connection.execute(
                "SELECT a.settled,a.confirmed_segment_id,i.status,i.dispatch_segment_id,"
                "s.status AS segment_status,s.operation,s.drain FROM approvals a "
                "JOIN human_resume_intents i ON i.approval_id=a.id "
                "JOIN graph_segments s ON s.id=i.dispatch_segment_id",
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual((row["settled"], row["status"], row["segment_status"], row["operation"]),
                         (1, "settled", "settled", "resume"))
        self.assertEqual(row["confirmed_segment_id"], row["dispatch_segment_id"])
        drain = decode_graph_document(row["drain"].encode(), expected_type=DrainEvidence, expected_identity=self.identity)
        self.assertTrue(drain.driver_stopped and drain.writers_stopped)
        self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))

    async def finish(self, coordinator, position):
        for _ in range(8):
            if position.kind == "completion_candidate":
                return position
            self.assertFalse(position.waits)
            position = await coordinator.advance(position, self.segment_id())
        self.fail("ToolCycle did not return its bounded fixture output")

    async def root_values(self):
        driver = self.drivers[-1]
        return (await driver.graph.aget_state(driver.config)).values

    def tool_facts(self):
        with self.db.snapshot() as connection:
            return {
                table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                for table in ("tool_calls", "tool_observations", "patch_authorizations", "change_sets", "file_changes")
            }

    def reopen_runtime(self):
        self.journal = PatchJournal(self.scheduler, self.runs, self.manager.metadata, self.store, binding=self.patch_binding)
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=(), patch=self.journal)
        self.human = HumanWaitService(self.scheduler, self.store)
        self.runtime = FixedPatchRuntime(self, self.request)

    async def test_nested_consumed_approval_precedes_real_journal_and_writes(self):
        original = WindowsWorkspace.write_file
        visits = []

        def write(workspace, expected, content):
            self.assert_consumed()
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
                self.assertEqual(connection.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT status FROM file_changes WHERE path=?", (expected.path,)).fetchone()[0], "started")
            visits.append(expected.path)
            return original(workspace, expected, content)

        async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
            coordinator = self.coordinator(saver)
            position = await self.execution_boundary(coordinator)
            with patch.object(WindowsWorkspace, "write_file", write):
                await self.finish(coordinator, position)
            values = await self.root_values()
        self.assertEqual(visits, ["one.txt", "two.txt"])
        self.assertEqual(self.runtime.dispatches, 1)
        self.assertEqual(self.runtime.verifications, 1)
        self.assertEqual(values["tool_cycle_result"], "ready")
        result = self.gateway.result(self.identity, "patch")
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        self.assertEqual(values["group_evidence_ref"], result.projection_ref)
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"updated two.txt\n")

    async def reuse_completed_gateway_result(self, *, unknown):
        original = WindowsWorkspace.write_file

        def lost_result(workspace, expected, content):
            original(workspace, expected, content)
            raise RuntimeError("Lost observation after an actual write")

        async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
            coordinator = self.coordinator(saver)
            position = await self.execution_boundary(coordinator)
            # The coordinator has stopped the graph at dispatch. Let the actual
            # Gateway finish before this checkpoint consumes its result.
            with patch.object(WindowsWorkspace, "write_file", lost_result if unknown else original):
                result = await self.gateway.execute(self.prepared)
            self.assertEqual(result.status, "unknown" if unknown else "succeeded")
            self.assertEqual(await self.drivers[-1].inspect(), position)
            snapshot = await self.drivers[-1].graph.aget_state(self.drivers[-1].config, subgraphs=True)
            self.assertNotIn("observation", snapshot.tasks[0].state.values)
            self.assertNotIn("tool_cycle_result", snapshot.values)
            facts = self.tool_facts()
            drain = await self.drivers[-1].stop_and_drain(timeout=1)
            self.assertTrue(drain.driver_stopped and drain.writers_stopped)
            self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))

        with (
            patch.object(ReadOnlyToolGateway, "prepare", side_effect=AssertionError("No target reprepare")),
            patch.object(ReadOnlyToolGateway, "execute", side_effect=AssertionError("No redispatch")),
            patch.object(PatchJournal, "prepare", side_effect=AssertionError("No patch reprepare")),
            patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("No replay")),
        ):
            self.reopen_runtime()
            async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
                coordinator = self.coordinator(saver)
                await self.finish(coordinator, position)
                values = await self.root_values()
            disposition = await self.runtime.inspect_tool_call(self.identity, self.runtime.group, "patch")
            self.assertEqual(disposition.kind, "unknown" if unknown else "known")
            self.assertEqual(self.gateway.result(self.identity, "patch"), result)
        self.assertEqual(self.tool_facts(), facts)
        self.assertEqual(self.runtime.dispatches, 0)
        self.assertEqual(self.runtime.verifications, 0 if unknown else 1)
        self.assertEqual(values["tool_cycle_result"], "recovery_required" if unknown else "ready")
        if unknown:
            self.assertNotIn("group_evidence_ref", values)
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n" if unknown else b"updated two.txt\n")

    async def test_rebuilt_driver_reuses_success_without_target_reprepare_or_write(self):
        await self.reuse_completed_gateway_result(unknown=False)

    async def test_rebuilt_driver_returns_unknown_without_replay_or_group_verification(self):
        await self.reuse_completed_gateway_result(unknown=True)

    async def test_unsettled_real_call_fences_graph_dispatch_and_keeps_recovery_slot(self):
        entered, release = threading.Event(), threading.Event()
        visits = []

        def blocked_write(workspace, expected, content):
            visits.append(expected.path)
            entered.set()
            if not release.wait(10):
                raise RuntimeError("Test writer release timed out")
            raise RuntimeError("Writer stopped without a verifiable observation")

        async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
            coordinator = self.coordinator(saver)
            position = await self.execution_boundary(coordinator)
            with patch.object(WindowsWorkspace, "write_file", blocked_write):
                work = asyncio.create_task(self.gateway.execute(self.prepared))
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                    with self.db.snapshot() as connection:
                        call = connection.execute("SELECT status,reservation_id FROM tool_calls").fetchone()
                    self.assertEqual(call["status"], "started")
                    self.assertIsNotNone(call["reservation_id"])
                    with (
                        patch.object(ReadOnlyToolGateway, "prepare", side_effect=AssertionError("No reprepare")),
                        patch.object(ReadOnlyToolGateway, "execute", side_effect=AssertionError("No second dispatch")),
                        self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"),
                    ):
                        await coordinator.advance(position, self.segment_id())
                finally:
                    release.set()
                    await work
                    self.assertTrue(await self.gateway.drain())
                    self.assertTrue(await coordinator.drain_cleanup())
            with self.db.snapshot() as connection:
                segment = connection.execute("SELECT status,error_code FROM graph_segments ORDER BY rowid DESC LIMIT 1").fetchone()
                self.assertEqual(tuple(segment), ("unknown", "GRAPH_OPERATION_UNVERIFIED"))
            self.assertEqual(self.runs.get(self.run["id"])["status"], "recovering")
            self.assertEqual(self.gateway.result(self.identity, "patch").status, "unknown")
            self.assertEqual(self.runtime.dispatches, 0)
            self.assertEqual(self.runtime.verifications, 0)
        self.assertEqual(visits, ["one.txt"])
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"original\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")


if __name__ == "__main__":
    unittest.main()
