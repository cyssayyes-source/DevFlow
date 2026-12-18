"""Real process loss after durable wait entry and before the interrupt node.

The current runtime intentionally refuses the recovered unentered position. This
test preserves that safe refusal until an explicit reconciliation protocol exists.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from langgraph.types import StateSnapshot

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.graph_recovery_documents import decode_graph_recovery_document, encode_graph_recovery_document
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.health import HealthGate
from devflow.runtime.human import HumanWaitService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.graph import GraphPosition, WaitBinding
from devflow.runtime.scheduler import RunScheduler
from tests.agent.test_human import compile_root
from tests.runtime.test_human import HumanFixture


async def _entry_worker(root: Path, expected_document: bytes) -> None:
    """The parent terminates this process only after the committed save signal."""
    expected = decode_graph_document(expected_document, expected_type=GraphPosition)
    database = SqliteDatabase(root / "business.sqlite3")
    with DataDirectoryLease(root) as lease:
        health = HealthGate()
        health.finish_reconcile(0)
        scheduler = RunScheduler(database, health, lease, worker_id="worker")
        store = LocalArtifactStore(root / "artifacts", SqliteArtifactRegistry(database))
        human = HumanWaitService(scheduler, store)
        async with open_checkpoint_store(root / "checkpoints.sqlite3") as saver:
            save = saver.aput

            async def persisted_barrier(config, checkpoint, metadata, new_versions):
                saved = await save(config, checkpoint, metadata, new_versions)
                namespace = saved["configurable"].get("checkpoint_ns", "")
                entry = checkpoint["channel_values"].get("wait_entry")
                if namespace and entry is not None:
                    durable = await saver.aget_tuple(saved)
                    if durable is None or durable.checkpoint["channel_values"].get("wait_entry") != entry:
                        raise AssertionError("Wait entry was not durably stored")
                    print(json.dumps({
                        "phase": "entry_saved", "checkpoint_namespace": namespace,
                        "checkpoint_id": saved["configurable"]["checkpoint_id"],
                        "entry": entry,
                    }), flush=True)
                    await asyncio.Event().wait()
                return saved

            async def unexpected_await(*args):
                raise AssertionError("await_human ran before the persisted barrier")

            # Sync durability joins aput before scheduling the next child node.
            # Blocking only after the real save retains the on-disk crash window.
            with patch.object(saver, "aput", side_effect=persisted_barrier), patch.object(
                human, "inspect_wait_entry", side_effect=unexpected_await,
            ):
                driver = DurableGraphAdapter(compile_root(saver, human), saver, expected.identity)
                await driver.advance(expected)
            raise AssertionError("The entry checkpoint barrier was not reached")


class HumanRecoveryWindowTests(HumanFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_human()
        self.path = self.root / "checkpoints.sqlite3"

    def driver(self, saver):
        return DurableGraphAdapter(compile_root(saver, self.human), saver, self.identity)

    async def _crash_after_entry_save(self, prepared):
        self.lease.close()
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tests.agent.test_human_recovery_window", "--entry-worker", str(self.root),
            encode_graph_document(prepared).decode("utf-8"),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            line = await asyncio.wait_for(process.stdout.readline(), 20)
            if not line:
                _, errors = await asyncio.wait_for(process.communicate(), 5)
                self.fail("Entry worker exited before durable barrier: " + errors.decode("utf-8", errors="replace"))
            signal = loads(line)
            self.assertEqual(signal["phase"], "entry_saved")
            self.assertIsNone(process.returncode)
        finally:
            if process.returncode is None:
                process.kill()
            await asyncio.wait_for(process.communicate(), 10)
            self.lease.__enter__()
        self.assertNotEqual(process.returncode, 0)
        return signal

    async def test_persisted_entry_without_interrupt_retains_original_dispatch_and_wait_slot(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator = GraphCoordinator(self.scheduler, lambda identity: self.driver(saver), human=self.human)
            initial = {"identity": asdict(self.identity), "wait_request": asdict(self.request),
                       "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
                       "wait_consumption": {"binding": {"kind": "approval", "wait_id": "previous-wait", "revision": 1},
                                            "intent_id": "previous-intent", "kind": "decision", "payload_ref": "previous-artifact"}}
            started = await coordinator.start(self.identity, "start", initial)
            prepared = await coordinator.advance(started, "prepare")
        original_child = next(task for task in prepared.tasks if task.node == "recheck_wait_entry")
        reservation = self.scheduler.reserve(
            self.identity, segment_id="entry-crash", operation="advance",
            request={"expected": loads(encode_graph_document(prepared))},
            reservation_check=lambda tx: self.human.check_advance(tx, self.identity, prepared),
        )
        signal = await self._crash_after_entry_save(prepared)
        self.human = HumanWaitService(self.scheduler, self.store)
        with self.db.snapshot() as connection:
            approval = connection.execute("SELECT * FROM approvals").fetchone()
            binding = WaitBinding("approval", approval["id"], approval["revision"])
            entry = self.human._entry(approval)
            self.assertEqual(loads(approval["entry_origin"]), loads(encode_graph_document(prepared)))
            self.assertEqual(signal["entry"], asdict(entry))
            self.assertEqual(entry.outcome, "enter")
            self.assertIsNone(approval["wait_position"])
            self.assertEqual(approval["status"], "preparing")
            self.assertEqual(approval["unentered_recorded"], 0)
            self.assertEqual(connection.execute("SELECT status FROM graph_segments WHERE id='entry-crash'").fetchone()[0], "reserved")

        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            recovered = await driver.inspect()
            self.assertEqual(recovered.identity, prepared.identity)
            self.assertFalse(recovered.waits)
            recovered_child = next(task for task in recovered.tasks if task.node == "await_human")
            self.assertEqual(recovered_child.checkpoint_namespace, original_child.checkpoint_namespace)
            self.assertEqual(recovered_child.checkpoint_namespace, signal["checkpoint_namespace"])
            self.assertEqual(recovered_child.checkpoint_id, signal["checkpoint_id"])
            self.assertNotEqual(recovered_child.checkpoint_id, original_child.checkpoint_id)
            self.assertNotEqual(recovered_child.task_id, original_child.task_id)
            self.assertEqual(tuple(task for task in recovered.tasks if not task.checkpoint_namespace),
                             tuple(task for task in prepared.tasks if not task.checkpoint_namespace))
            snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
            child = next(task.state for task in snapshot.tasks if isinstance(task.state, StateSnapshot))
            self.assertEqual(child.next, ("await_human",))
            self.assertEqual(child.values["wait_entry"], asdict(entry))
            self.assertEqual(child.values["wait_binding"], asdict(binding))
            self.assertIsNone(child.values.get("wait_consumption"))
            self.assertFalse(child.interrupts)
            self.assertTrue(all(not task.interrupts and task.error is None for task in child.tasks))
            stored = await saver.aget_tuple(child.config)
            self.assertIsNotNone(stored)
            self.assertEqual(stored.checkpoint["channel_values"]["wait_entry"], asdict(entry))
            self.assertEqual(stored.parent_config["configurable"]["checkpoint_id"], original_child.checkpoint_id)
            self.assertFalse(any(channel in {"__interrupt__", "__resume__"}
                                 for _, channel, _ in stored.pending_writes or ()))
            evidence = await driver.inspect_wait(binding)
            self.assertEqual(evidence.status, "unverified")
            self.assertEqual(evidence.position, recovered)
            with self.assertRaisesRegex(GraphConflict, "stopped driver"):
                await driver.inspect_unentered_wait(prepared, entry)
            drain = await driver.stop_and_drain(timeout=2)
            self.assertTrue(drain.driver_stopped and drain.writers_stopped)
            self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))
            self.assertEqual(drain.checkpoint_id, recovered.checkpoint_id)
            proof = await driver.inspect_unentered_wait(prepared, entry)
            self.assertEqual(proof.origin, prepared)
            self.assertEqual(proof.position, recovered)
            self.assertEqual(proof.entry, entry)
            self.assertEqual(proof.awaiting_task, recovered_child)
            self.assertEqual(proof.parent_checkpoint_id, original_child.checkpoint_id)
            self.assertEqual(decode_graph_recovery_document(encode_graph_recovery_document(proof)), proof)
            await self._reject_changed_recovery_facts(driver, saver, prepared, entry, proof)

        self.scheduler.mark_unknown(reservation, error_code="GRAPH_OPERATION_UNVERIFIED")
        self.scheduler.settle(reservation, recovered, drain)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.identity.run_id,))
            tx.commit()
        self.human.reconcile_control(self.identity, binding)
        with self.assertRaisesRegex(AdmissionDenied, "WAIT_ORIGINAL_POSITION_REQUIRED"):
            await self.human.inspect_wait_entry(self.identity, entry, recovered)
        with self.assertRaisesRegex(AdmissionDenied, "WAIT_UNENTERED_UNVERIFIED"):
            self.human.confirm_wait(self.identity, binding, evidence, "entry-crash")
        with self.assertRaisesRegex(AdmissionDenied, "WAIT_CONFIRMATION_REQUIRED"):
            with self.db.transaction() as tx:
                self.human.check_advance(tx, self.identity, recovered)
        with self.db.snapshot() as connection:
            approval = connection.execute("SELECT * FROM approvals WHERE id=?", (binding.wait_id,)).fetchone()
            self.assertEqual(self.human._entry(approval), entry)
            self.assertEqual(approval["settled"], 0)
            self.assertEqual(approval["unentered_recorded"], 0)
            self.assertIsNone(approval["wait_position"])
            self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='approval.requested'").fetchone()[0], 0)
        run = self.service.get(self.identity.run_id)
        self.assertEqual(run["blocking_approval_id"], binding.wait_id)
        self.assertEqual(run["status"], "recovering")
        self.assertEqual(run["applied_input_seq"], 0)

    async def _reject_changed_recovery_facts(self, driver, saver, origin, entry, proof):
        for changed_origin, changed_entry in (
            (replace(origin, identity=replace(origin.identity, execution_epoch=2)), entry),
            (replace(origin, tasks=(replace(origin.tasks[0], task_id="other"), *origin.tasks[1:])), entry),
            (replace(origin, tasks=(*origin.tasks[:-1], replace(origin.tasks[-1], task_id="other"))), entry),
            (origin, replace(entry, dispatch_id="other")),
            (origin, replace(entry, evidence_ref="other")),
            (origin, replace(entry, binding=replace(entry.binding, revision=2))),
        ):
            with self.subTest(origin=changed_origin, entry=changed_entry):
                with self.assertRaises(GraphConflict):
                    await driver.inspect_unentered_wait(changed_origin, changed_entry)

        for method in ("pending", "failures"):
            with self.subTest(writer=method), patch.object(saver, method, return_value=1):
                with self.assertRaisesRegex(GraphConflict, "stopped driver"):
                    await driver.inspect_unentered_wait(origin, entry)
        saver.acquire_driver(self.identity.graph_thread_id)
        try:
            with self.assertRaisesRegex(GraphConflict, "stopped driver"):
                await driver.inspect_unentered_wait(origin, entry)
        finally:
            saver.release_driver(self.identity.graph_thread_id)

        original_id = origin.tasks[-1].checkpoint_id
        current_id = proof.awaiting_task.checkpoint_id
        read = saver.aget_tuple
        cases = (
            ("original-missing", original_id),
            ("original-marker", original_id), ("current-marker", current_id),
            ("missing-original-marker", original_id), ("missing-current-marker", current_id),
            ("original-binding", original_id), ("current-binding", current_id),
            ("entry", current_id), ("consumption", current_id),
            ("parent", current_id), ("request", original_id),
            ("original-resume", original_id), ("current-interrupt", current_id),
            ("ancestor-error", origin.checkpoint_id), ("awaiting-write", current_id),
            ("ancestor-consumption", origin.checkpoint_id), ("malformed-consumption", origin.checkpoint_id),
            ("original-entry-write", original_id), ("original-branch-write", original_id),
            ("original-config", original_id),
        )
        for name, checkpoint_id in cases:
            async def altered(config, *, case=name, target=checkpoint_id):
                stored = await read(config)
                if stored is None or stored.config["configurable"]["checkpoint_id"] != target:
                    return stored
                if case == "original-missing":
                    return None
                changed = deepcopy(stored)
                values = changed.checkpoint["channel_values"]
                if case.startswith("missing-"):
                    del values["wait_protocol_marker"]
                elif case.endswith("marker"):
                    values["wait_protocol_marker"] = "human-wait.v1"
                elif case.endswith("binding"):
                    values["wait_binding"]["revision"] += 1
                elif case == "entry":
                    values["wait_entry"]["dispatch_id"] = "other"
                elif case == "consumption":
                    values["wait_consumption"] = {"binding": asdict(entry.binding), "intent_id": "intent"}
                elif case == "ancestor-consumption":
                    values["wait_consumption"] = {"binding": asdict(entry.binding), "intent_id": "intent",
                                                  "kind": "decision", "payload_ref": "decision-artifact"}
                elif case == "malformed-consumption":
                    values["wait_consumption"] = {"binding": asdict(entry.binding)}
                elif case == "parent":
                    changed.parent_config["configurable"]["checkpoint_id"] = "other"
                elif case == "request":
                    values["wait_request"]["request_id"] = "other"
                elif case == "original-config":
                    changed.config["configurable"]["thread_id"] = "other"
                elif case in {"original-entry-write", "original-branch-write"}:
                    bad_channel = "wait_entry" if case == "original-entry-write" else "branch:to:await_human"
                    changed = changed._replace(pending_writes=[
                        (task_id, channel, {"bad": "value"} if channel == bad_channel else value)
                        for task_id, channel, value in changed.pending_writes or ()
                    ])
                else:
                    channel = {"original-resume": "__resume__", "current-interrupt": "__interrupt__",
                               "ancestor-error": "__error__", "awaiting-write": "wait_consumption"}[case]
                    task_id = proof.awaiting_task.task_id if case == "awaiting-write" else "other-task"
                    changed = changed._replace(pending_writes=[*(changed.pending_writes or ()), (task_id, channel, ())])
                return changed

            with self.subTest(checkpoint_fact=name), patch.object(saver, "aget_tuple", side_effect=altered):
                with self.assertRaises(GraphConflict):
                    await driver.inspect_unentered_wait(origin, entry)
        self.assertEqual(await driver.inspect_unentered_wait(origin, entry), proof)

    async def test_real_entered_interrupt_cannot_supply_unentered_proof(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator = GraphCoordinator(self.scheduler, lambda identity: self.driver(saver), human=self.human)
            started = await coordinator.start(self.identity, "start", {
                "identity": asdict(self.identity), "wait_request": asdict(self.request),
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            })
            prepared = await coordinator.advance(started, "prepare")
            waiting = await coordinator.advance(prepared, "enter")
            self.assertEqual(waiting.kind, "human_wait")
            with self.db.snapshot() as connection:
                entry = self.human._entry(connection.execute("SELECT * FROM approvals").fetchone())
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), waiting)
            await driver.stop_and_drain(timeout=2)
            with self.assertRaises(GraphConflict):
                await driver.inspect_unentered_wait(prepared, entry)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--entry-worker":
        asyncio.run(_entry_worker(Path(sys.argv[2]), sys.argv[3].encode("utf-8")))
    else:
        unittest.main()
