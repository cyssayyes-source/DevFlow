"""Actual killed owners can transfer only a claimed, never-dispatched Run."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from langgraph.checkpoint.base import empty_checkpoint

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.checkpoints.sqlite import CheckpointStoreInUse, open_checkpoint_store
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.inputs import InputService
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.backend_process import BackendProcessIdentity, BackendProcessObservation
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.unstarted_recovery import UnstartedRunRecovery
from tests.integration.test_graph_retirement import compile_boundary, initial
from tests.runtime.support import RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Actual Windows backend identity and owner leases")
class UnstartedRecoveryTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.setup_runtime()
        self.run_id = self.new_run()["id"]
        self.path = self.root / "checkpoints.sqlite3"

    async def launch_original(self, mode="claimed"):
        self.lease.close()
        # Use the actual interpreter PID; workspace imports are a test-only layout.
        program = "import sys,runpy;sys.path=" + repr([str(Path("backend/src").resolve()), *sys.path])
        program += ";runpy.run_module('tests.integration.unstarted_owner_child',run_name='__main__')"
        child = await asyncio.create_subprocess_exec(
            sys._base_executable, "-u", "-c", program, str(self.root), self.run_id, mode,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.addAsyncCleanup(self.stop_child, child)
        line = await asyncio.wait_for(child.stdout.readline(), 20)
        if not line:
            _, error = await asyncio.wait_for(child.communicate(), 5)
            self.fail("Original owner did not commit readiness: " + error.decode())
        ready = json.loads(line)
        self.identity = GraphIdentity(**ready["identity"])
        self.original_process = BackendProcessIdentity(**ready["process"])
        self.assertEqual(self.original_process.pid, child.pid)
        self.assertEqual(ready["released"], mode == "released_alive")
        self.assertIsNone(child.returncode)
        return child

    @staticmethod
    async def stop_child(child):
        if child.returncode is None:
            child.kill()
        await asyncio.wait_for(child.communicate(), 10)

    async def open_current(self):
        self.lease = DataDirectoryLease(self.root).__enter__()
        self.addCleanup(self.lease.close)
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.path))
        self.probe = WindowsBackendProcessProbe()
        self.addCleanup(self.probe.close)
        self.owner = BackendOwner(self.db, self.lease, self.saver, self.probe,
                                  worker_id="new_worker", instance_id="new_backend")
        self.owner.register(now=datetime.now(timezone.utc))
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id="new_worker", owner=self.owner)
        self.recovery = UnstartedRunRecovery(self.scheduler)

    async def dead_original(self, mode="claimed"):
        child = await self.launch_original(mode)
        await self.stop_child(child)
        self.assertIsNotNone(child.returncode)
        await self.open_current()
        self.assertEqual(self.probe.inspect(self.original_process).state, "exited")
        return child

    def facts(self):
        with self.db.snapshot() as connection:
            result = {"run": dict(connection.execute("SELECT * FROM runs WHERE id=?", (self.run_id,)).fetchone())}
            for table in ("workspace_claims", "run_configurations", "budget_accounts", "run_input_entries",
                          "graph_segments", "run_backend_owners", "unstarted_recoveries", "run_events"):
                result[table] = [dict(row) for row in connection.execute(
                    f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid", (self.run_id,))]
            return result

    async def recover(self, recovery_id="recover", version=None, identity=None):
        return await self.recovery.recover(identity or self.identity,
            expected_run_version=self.facts()["run"]["version"] if version is None else version,
            recovery_id=recovery_id)

    async def denied_without_changes(self, code, **kwargs):
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, code):
            await self.recover(**kwargs)
        self.assertEqual(self.facts(), before)

    async def test_killed_original_preserves_inputs_claim_budget_and_starts_same_thread_once(self):
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO budget_accounts(run_id) VALUES(?)", (self.run_id,))
            tx.commit()
        received = InputService(self.scheduler, self.store).guidance(
            self.run_id, {"kind": "guidance", "text": "Preserve this pending guidance"}, idempotency_key="guidance")
        await self.dead_original()
        before = self.facts()
        target = await self.recover(version=before["run"]["version"])
        after = self.facts()
        self.assertEqual(target, replace(self.identity, execution_epoch=self.identity.execution_epoch + 1))
        self.assertEqual(after["run"]["worker_id"], "new_worker")
        self.assertEqual(after["run"]["status"], "running")
        for table in ("workspace_claims", "run_configurations", "budget_accounts", "run_input_entries"):
            self.assertEqual(after[table], before[table])
        self.assertEqual(len(after["budget_accounts"]), 1)
        self.assertEqual(after["run_input_entries"][0]["id"], received["input"]["id"])
        self.assertEqual(after["run_input_entries"][0]["status"], "received")
        for field in ("graph_thread_id", "received_input_seq", "applied_input_seq", "context_revision",
                      "pause_status", "pause_generation", "started_at", "result_message_id"):
            self.assertEqual(after["run"][field], before["run"][field])
        self.assertEqual(len(after["run_backend_owners"]), 2)
        self.assertEqual(len(after["unstarted_recoveries"]), 1)
        proof = json.loads(after["unstarted_recoveries"][0]["evidence"])
        self.assertEqual(proof["observation"]["identity"], asdict(self.original_process))
        self.assertEqual(proof["observation"]["state"], "exited")
        self.assertEqual((proof["absence"]["checkpoint_rows"], proof["absence"]["write_rows"]), (0, 0))
        self.assertEqual(proof["absence"]["store_instance_id"], self.saver.store_instance_id)
        self.assertEqual(await self.recover(version=before["run"]["version"]), target)
        self.assertEqual(self.facts(), after)
        with self.assertRaises(IdempotencyConflict):
            await self.recover(version=before["run"]["version"] + 1)
        self.assertEqual(self.facts(), after)

        old_scheduler = RunScheduler(self.db, self.health, self.lease, worker_id="original_worker")
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_EPOCH_CONFLICT"):
            old_scheduler.reserve(self.identity, segment_id="old_callback", operation="start", request={})
        graph = compile_boundary(self.saver)
        drivers = []

        def factory(identity):
            driver = DurableGraphAdapter(graph, self.saver, identity)
            drivers.append(driver)
            return driver

        coordinator = GraphCoordinator(self.scheduler, factory)
        position = await coordinator.start(target, "new_start", initial(target))
        self.assertEqual(position.identity, target)
        self.assertEqual(await coordinator.start(target, "new_start", initial(target)), position)
        self.assertEqual(len(drivers), 1)
        self.assertEqual(len(self.facts()["graph_segments"]), 1)
        checkpoint = await self.saver.aget_tuple({"configurable": {"thread_id": target.graph_thread_id}})
        self.assertEqual(checkpoint.checkpoint["channel_values"]["identity"], asdict(target))
        completed = self.facts()
        reopened_owner = BackendOwner(self.db, self.lease, self.saver, self.probe,
                                      worker_id="new_worker", instance_id="new_backend")
        reopened_owner.register(now=datetime.now(timezone.utc))
        self.recovery = UnstartedRunRecovery(RunScheduler(
            self.db, self.health, self.lease, worker_id="new_worker", owner=reopened_owner))
        with patch.object(self.probe, "inspect", side_effect=AssertionError("Replay reads the committed receipt")):
            self.assertEqual(await self.recover(version=before["run"]["version"]), target)
        self.assertEqual(self.facts(), completed)

    async def test_startup_reconcile_then_takeover_preserves_original_claim(self):
        await self.dead_original()

        async def unused_stop():
            raise AssertionError("Reconcile must not manufacture a shutdown proof")

        lifecycle = DesktopLifecycle(self.db, self.health, self.lease, unused_stop, instance_id="restarted")
        lifecycle.reconcile()
        before = self.facts()
        self.assertEqual(before["run"]["status"], "recovery_required")
        target = await self.recover()
        after = self.facts()
        self.assertEqual(target.execution_epoch, self.identity.execution_epoch + 1)
        self.assertEqual(after["workspace_claims"], before["workspace_claims"])
        self.assertIsNone(after["run"]["recovery_reason"])

    async def test_second_killed_unstarted_owner_preserves_both_takeover_receipts(self):
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO budget_accounts(run_id) VALUES(?)", (self.run_id,))
            tx.commit()
        InputService(self.scheduler, self.store).guidance(
            self.run_id, {"kind": "guidance", "text": "Retain across both owner crashes"},
            idempotency_key="two_crashes_input")
        original_child = await self.launch_original()
        original_identity, original_process = self.identity, self.original_process
        before = self.facts()
        self.assertEqual(original_identity.execution_epoch, 1)
        await self.stop_child(original_child)
        self.assertIsNotNone(original_child.returncode)

        intermediate_child = await self.launch_original("takeover")
        intermediate_identity, intermediate_process = self.identity, self.original_process
        intermediate = self.facts()
        self.assertEqual(intermediate_identity, replace(original_identity, execution_epoch=2))
        self.assertEqual(intermediate["run"]["worker_id"], "intermediate_worker")
        self.assertEqual(intermediate["run"]["version"], before["run"]["version"] + 2)
        self.assertEqual(intermediate["graph_segments"], [])
        self.assertEqual(len(intermediate["run_backend_owners"]), 2)
        self.assertEqual(intermediate["run_backend_owners"][:1], before["run_backend_owners"])
        self.assertEqual(len(intermediate["unstarted_recoveries"]), 1)
        first_receipt = intermediate["unstarted_recoveries"][0]
        self.assertEqual((first_receipt["recovery_id"], first_receipt["old_epoch"], first_receipt["new_epoch"]),
                         ("intermediate_recovery", 1, 2))
        first_proof = json.loads(first_receipt["evidence"])
        self.assertEqual(first_proof["observation"]["identity"], asdict(original_process))
        self.assertEqual(first_proof["observation"]["state"], "exited")
        await self.stop_child(intermediate_child)
        self.assertIsNotNone(intermediate_child.returncode)

        await self.open_current()
        self.assertEqual(self.probe.inspect(intermediate_process).state, "exited")
        target = await self.recover(version=intermediate["run"]["version"])
        after = self.facts()
        self.assertEqual(target, replace(original_identity, execution_epoch=3))
        self.assertEqual(after["run"]["worker_id"], "new_worker")
        self.assertEqual(after["run"]["version"], intermediate["run"]["version"] + 2)
        self.assertEqual(after["graph_segments"], [])
        for table in ("workspace_claims", "run_configurations", "budget_accounts", "run_input_entries"):
            self.assertEqual(intermediate[table], before[table])
            self.assertEqual(after[table], before[table])
        for field in ("id", "graph_thread_id", "received_input_seq", "applied_input_seq", "context_revision",
                      "pause_status", "pause_generation", "started_at", "result_message_id"):
            self.assertEqual(intermediate["run"][field], before["run"][field])
            self.assertEqual(after["run"][field], before["run"][field])
        self.assertEqual(after["run_backend_owners"][:2], intermediate["run_backend_owners"])
        self.assertEqual([(row["execution_epoch"], row["worker_id"]) for row in after["run_backend_owners"]],
                         [(1, "original_worker"), (2, "intermediate_worker"), (3, "new_worker")])
        self.assertEqual(len(after["unstarted_recoveries"]), 2)
        self.assertEqual(after["unstarted_recoveries"][0], first_receipt)
        final_receipt = after["unstarted_recoveries"][1]
        self.assertEqual((final_receipt["old_epoch"], final_receipt["new_epoch"]), (2, 3))
        final_proof = json.loads(final_receipt["evidence"])
        self.assertEqual(final_proof["observation"]["identity"], asdict(intermediate_process))
        self.assertEqual(final_proof["observation"]["state"], "exited")
        async with self.saver.hold_absent_thread(target.graph_thread_id) as absence:
            self.assertEqual((absence.checkpoint_rows, absence.write_rows), (0, 0))
        self.assertEqual(await self.recover(version=intermediate["run"]["version"]), target)
        self.assertEqual(self.facts(), after)

    async def test_alive_owner_keeps_authority_after_both_locks_and_scheduling_lease_expire(self):
        child = await self.launch_original("released_alive")
        await self.open_current()
        self.assertLess(datetime.fromisoformat(self.facts()["run"]["lease_expires_at"].replace("Z", "+00:00")),
                        datetime.now(timezone.utc))
        self.assertEqual(self.probe.inspect(self.original_process).state, "alive")
        await self.denied_without_changes("RECOVERY_ORIGINAL_OWNER_NOT_EXITED")
        self.assertIsNone(child.returncode)
        await self.stop_child(child)
        self.assertEqual((await self.recover()).execution_epoch, self.identity.execution_epoch + 1)

    async def test_original_os_leases_remain_exclusive_until_process_is_joined(self):
        child = await self.launch_original()
        with self.assertRaises(InstanceAlreadyRunning):
            with DataDirectoryLease(self.root):
                self.fail("Original backend still owns its data-directory lease")
        with self.assertRaises(CheckpointStoreInUse):
            async with open_checkpoint_store(self.path):
                self.fail("Original backend still owns its checkpoint lease")
        await self.stop_child(child)
        await self.open_current()
        await self.recover()

    async def test_legacy_owner_cannot_be_guessed_or_registered_after_claim(self):
        await self.dead_original("legacy")
        await self.denied_without_changes("RECOVERY_ORIGINAL_OWNER_UNVERIFIED")
        late = BackendOwner(self.db, self.lease, self.saver, self.probe,
                            worker_id="original_worker", instance_id="late_guess")
        with self.assertRaisesRegex(AdmissionDenied, "BACKEND_OWNER_REGISTRATION_TOO_LATE"):
            late.register(now=datetime.now(timezone.utc))
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT * FROM backend_owners WHERE worker_id='original_worker'").fetchone())
        await self.denied_without_changes("RECOVERY_ORIGINAL_OWNER_UNVERIFIED")

    async def test_unregistered_current_owner_cannot_acquire_claim(self):
        saver = await self.enterAsyncContext(open_checkpoint_store(self.path))
        probe = WindowsBackendProcessProbe()
        self.addCleanup(probe.close)
        owner = BackendOwner(self.db, self.lease, saver, probe, worker_id="unregistered", instance_id="unregistered")
        scheduler = RunScheduler(self.db, self.health, self.lease, worker_id=owner.worker_id, owner=owner)
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, "BACKEND_OWNER_NOT_REGISTERED"):
            scheduler.schedule(self.run_id)
        self.assertEqual(self.facts(), before)

    async def test_other_checkpoint_store_and_other_data_lease_are_rejected(self):
        await self.dead_original()
        async with open_checkpoint_store(self.root / "other.sqlite3") as wrong:
            with self.assertRaisesRegex(AdmissionDenied, "BACKEND_STORE_MISMATCH"):
                BackendOwner(self.db, self.lease, wrong, self.probe, worker_id="wrong", instance_id="wrong")
        other = self.root / "other-directory"
        other.mkdir()
        with DataDirectoryLease(other) as lease:
            with self.assertRaisesRegex(AdmissionDenied, "BACKEND_STORE_MISMATCH"):
                BackendOwner(self.db, lease, self.saver, self.probe, worker_id="wrong", instance_id="wrong")
        self.assertEqual(self.facts()["unstarted_recoveries"], [])

    async def test_closed_real_data_lease_refuses_recovery(self):
        await self.dead_original()
        before = self.facts()
        self.lease.close()
        with self.assertRaisesRegex(StorageError, "does not hold"):
            await self.recover()
        self.assertEqual(self.facts(), before)

    async def test_original_identity_unknown_or_mismatched_observation_never_authorizes_recovery(self):
        await self.dead_original()
        for observation in (
            BackendProcessObservation(self.original_process, "unknown", "access_denied"),
            BackendProcessObservation(replace(self.original_process, creation_time_100ns=self.original_process.creation_time_100ns + 1),
                                      "exited", "pid_reused"),
        ):
            with self.subTest(observation=observation), patch.object(self.probe, "inspect", return_value=observation):
                await self.denied_without_changes("RECOVERY_ORIGINAL_OWNER_NOT_EXITED")

    async def test_actual_root_or_nested_checkpoint_refuses_without_relabel_or_deletion(self):
        await self.dead_original()
        for namespace in ("", "outer:task|inner:task"):
            with self.subTest(namespace=namespace):
                config = {"configurable": {"thread_id": self.identity.graph_thread_id, "checkpoint_ns": namespace}}
                checkpoint = empty_checkpoint()
                checkpoint["channel_values"]["identity"] = asdict(self.identity)
                await self.saver.aput(config, checkpoint, {}, {})
                before = self.facts()
                with self.assertRaisesRegex(RuntimeError, "contains checkpoints or writes"):
                    await self.recover()
                self.assertEqual(self.facts(), before)
                observed = await self.saver.aget_tuple(config)
                self.assertEqual(observed.checkpoint["channel_values"]["identity"], asdict(self.identity))
                await self.saver.adelete_thread(self.identity.graph_thread_id)

    async def test_actual_orphan_pending_writes_refuse_in_every_namespace(self):
        await self.dead_original()
        for namespace in ("", "child:task"):
            with self.subTest(namespace=namespace):
                config = {"configurable": {"thread_id": self.identity.graph_thread_id,
                    "checkpoint_ns": namespace, "checkpoint_id": "missing_parent"}}
                await self.saver.aput_writes(config, [("orphan", {"identity": asdict(self.identity)})], "original_task")
                self.assertIsNone(await self.saver.aget_tuple(config))
                before = self.facts()
                with self.assertRaisesRegex(RuntimeError, "contains checkpoints or writes"):
                    await self.recover()
                self.assertEqual(self.facts(), before)
                async with self.saver.conn.execute("SELECT checkpoint_ns,checkpoint_id,task_id FROM writes") as cursor:
                    self.assertEqual(await cursor.fetchall(), [(namespace, "missing_parent", "original_task")])
                await self.saver.adelete_thread(self.identity.graph_thread_id)

    async def test_committed_graph_reservation_blocks_even_an_empty_checkpoint_store(self):
        await self.dead_original("reserved")
        async with self.saver.hold_absent_thread(self.identity.graph_thread_id) as absence:
            self.assertEqual((absence.checkpoint_rows, absence.write_rows), (0, 0))
        await self.denied_without_changes("RECOVERY_EXECUTION_HISTORY_PRESENT")
        self.assertEqual(self.facts()["graph_segments"][0]["status"], "reserved")

    async def test_any_nonzero_budget_fact_is_preserved_and_blocks_the_narrow_recovery(self):
        await self.dead_original()
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO budget_accounts(run_id) VALUES(?)", (self.run_id,))
            tx.commit()
        # Persisted counter faults must remain visible even if no attempt row survived.
        for column in ("model_attempts", "consumed_tokens", "reserved_tokens", "active_seconds", "reserved_seconds"):
            with self.subTest(column=column):
                with self.db.transaction() as tx:
                    tx.execute(f"UPDATE budget_accounts SET {column}=1 WHERE run_id=?", (self.run_id,))
                    tx.commit()
                await self.denied_without_changes("RECOVERY_EXECUTION_HISTORY_PRESENT")
                with self.db.transaction() as tx:
                    tx.execute(f"UPDATE budget_accounts SET {column}=0 WHERE run_id=?", (self.run_id,))
                    tx.commit()

    async def test_pause_intent_retains_claim_and_never_increments_epoch(self):
        await self.dead_original()
        self.scheduler.set_pause(PauseCommand(self.run_id, 0, "pause_before_recovery", "pause"))
        await self.denied_without_changes("RECOVERY_CONTROL_BLOCKED")
        self.assertEqual(self.facts()["run"]["pause_status"], "requested")

    async def test_shutdown_cancel_intent_remains_unresolved_after_owner_exit(self):
        await self.dead_original()

        async def unused_stop():
            raise AssertionError("This test records intent without supplying stopped facts")

        lifecycle = DesktopLifecycle(self.db, self.health, self.lease, unused_stop, instance_id="cancel_fixture")
        lifecycle._cancel_intents()
        await self.denied_without_changes("RECOVERY_OWNER_CONFLICT")
        state = self.facts()
        self.assertEqual(state["run"]["status"], "cancelling")
        self.assertIsNotNone(state["run"]["cancel_requested_at"])
        self.assertEqual(len(state["workspace_claims"]), 1)
        self.assertIsNone(state["run"]["result_message_id"])

    async def test_expired_deadline_does_not_allocate_an_epoch(self):
        await self.dead_original()
        deadline = self.facts()["run_configurations"][0]["deadline_at"]
        self.scheduler.clock = lambda: datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        await self.denied_without_changes("RUN_DEADLINE_EXCEEDED")

    async def test_stale_run_version_or_original_epoch_is_rejected(self):
        await self.dead_original()
        await self.denied_without_changes("RUN_VERSION_CONFLICT", version=self.facts()["run"]["version"] - 1)
        await self.denied_without_changes("RECOVERY_IDENTITY_CONFLICT",
                                          identity=replace(self.identity, execution_epoch=self.identity.execution_epoch + 1))
        before = self.facts()
        for field in ("execution_epoch", "state_schema_version"):
            for value in (True, 1.0):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    await self.recover(identity=replace(self.identity, **{field: value}))
                self.assertEqual(self.facts(), before)

    async def test_real_guidance_commit_between_owner_check_and_cas_invalidates_request(self):
        await self.dead_original()
        checked, resume = asyncio.Event(), asyncio.Event()
        original_hold = self.saver.hold_absent_thread

        @asynccontextmanager
        async def interrupted_hold(thread):
            checked.set()
            await resume.wait()
            async with original_hold(thread) as absence:
                yield absence

        version = self.facts()["run"]["version"]
        with patch.object(self.saver, "hold_absent_thread", side_effect=interrupted_hold):
            recovering = asyncio.create_task(self.recover(version=version))
            try:
                await asyncio.wait_for(checked.wait(), 5)
                InputService(self.scheduler, self.store).guidance(
                    self.run_id, {"kind": "guidance", "text": "Concurrent guidance"}, idempotency_key="raced_input")
                before = self.facts()
                resume.set()
                with self.assertRaisesRegex(AdmissionDenied, "RUN_VERSION_CONFLICT"):
                    await asyncio.wait_for(recovering, 5)
                self.assertEqual(self.facts(), before)
            finally:
                resume.set()
                await asyncio.gather(recovering, return_exceptions=True)
        target = await self.recover()
        self.assertEqual(target.execution_epoch, self.identity.execution_epoch + 1)
        self.assertEqual(self.facts()["run_input_entries"], before["run_input_entries"])

    async def test_commit_failure_rolls_back_owner_receipt_and_events_then_same_request_retries(self):
        await self.dead_original()
        before = self.facts()
        original_commit = SqliteUnitOfWork.commit

        def fail_takeover_commit(tx):
            if tx.execute("SELECT 1 FROM unstarted_recoveries WHERE recovery_id='recover'").fetchone():
                raise StorageError("Injected recovery commit failure")
            return original_commit(tx)

        with patch.object(SqliteUnitOfWork, "commit", new=fail_takeover_commit):
            with self.assertRaisesRegex(StorageError, "Injected recovery commit failure"):
                await self.recover(version=before["run"]["version"])
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        await self.denied_without_changes("BACKEND_NOT_READY", version=before["run"]["version"])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        revision = self.health.begin_reconcile()
        self.assertTrue(self.health.finish_reconcile(revision))
        target = await self.recover(version=before["run"]["version"])
        after = self.facts()
        self.assertEqual(target.execution_epoch, self.identity.execution_epoch + 1)
        self.assertEqual(len(after["unstarted_recoveries"]), 1)
        self.assertEqual(len(after["run_backend_owners"]), 2)
        self.assertEqual(await self.recover(version=before["run"]["version"]), target)
        self.assertEqual(self.facts(), after)


if __name__ == "__main__":
    unittest.main()
