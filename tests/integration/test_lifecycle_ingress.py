"""Lifecycle ingress uses actual owners; no store freeze is implied by the gate."""

import asyncio
from contextlib import AsyncExitStack
import unittest
from unittest.mock import patch

from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.finalization import RunFinalizer
from devflow.application.runs.graph import WaitBinding
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.supervision import RunSupervisor
from tests.integration.test_run_supervision import SupervisorFixture
from tests.integration.test_unstarted_cancellation import UnstartedCancellationTests
from tests.runtime.test_desktop_runtime import DesktopRuntimeTests


class LifecycleIngressTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        await self.watch()

    def cancellation(self):
        failure = self.make_failure()
        return RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=failure.policy)

    async def test_closed_ingress_blocks_watcher_independent_failure_and_known_graph_reentry(self):
        with self.health.lifecycle.hold_ingress() as proof:
            self.assertEqual(proof.watchers, (self.supervisor,))
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                RunSupervisor(self.activity, self.make_failure(), self.identity).start()
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                self.make_failure().request_active_failure(self.identity)
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                await self.coordinator._execute(self.identity, "already_known")
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                self.cancellation().request_cancel(self.identity, expected_run_version=1, idempotency_key="blocked")
            finalizer = RunFinalizer(self.scheduler, self.runtime.ledger, self.store,
                verify_completion=self.driver.verify_completion_candidate,
                projection_policy=self.make_failure().policy)
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                await finalizer.complete(self.identity, segment_id="known", candidate_id="candidate")
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                self.runtime.inputs.guidance(self.identity.run_id, {"kind": "guidance", "text": "queued"}, idempotency_key="blocked")
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                self.human.answer(self.identity, WaitBinding("question", "blocked", 1), {}, idempotency_key="blocked")
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                self.human.decide(self.identity, WaitBinding("approval", "blocked", 1), {}, idempotency_key="blocked")
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "blocked", "pause"))
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                await self.supervisor.stop_and_drain()
            proof.require_held()
        self.assertFalse(self.coordinator._closed)
        self.assertFalse(self.supervisor._task.done())

    async def test_original_watcher_processes_due_failure_while_external_ingress_stays_closed(self):
        with self.health.lifecycle.hold_ingress() as ingress:
            self.health.hold("capture-test")
            try:
                async with self.supervisor.hold_updates("capture-test"):
                    ingress.require_held()
                    with self.db.write_barrier.hold(), self.store.write_barrier.hold():
                        async with self.saver.hold_frozen_store():
                            self.at(600)
                            await asyncio.sleep(0.03)
                            ingress.require_held()
                with self.db.snapshot() as connection:
                    self.assertEqual(connection.execute("SELECT stop_reason FROM runs").fetchone()[0], "RUN_ACTIVE_TIME_EXCEEDED")
                with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                    self.make_failure().request_deadline_failure(self.identity)
                await asyncio.wait_for(self.supervisor.wait(), 15)
                self.assertEqual(self.service.get(self.run["id"])["status"], "failed")
            finally:
                self.health.release("capture-test")

    async def test_inventory_covers_two_original_watchers_and_rejects_new_registration(self):
        other_identity = self.scheduler.schedule(self.new_run("third")["id"])
        self.timer.configure(other_identity)
        self.assertTrue(await self.coordinator.wait_quiescent(other_identity))
        self.assertTrue(await self.gateway.wait_quiescent(other_identity))
        self.assertTrue(await self.tool_gateway.wait_quiescent(other_identity))
        other = RunSupervisor(self.activity, self.make_failure(), other_identity, flush_interval=0.02)
        other.start()
        self.addAsyncCleanup(other.stop_and_drain)
        with self.health.lifecycle.hold_ingress() as ingress:
            self.assertEqual(ingress.watchers, (self.supervisor, other))
            self.health.hold("two-run-capture")
            try:
                async with AsyncExitStack() as stack:
                    holds = [await stack.enter_async_context(watcher.hold_updates("two-run-capture"))
                             for watcher in ingress.watchers]
                    with self.db.snapshot() as connection:
                        before = tuple(connection.iterdump())
                    self.at(5)
                    await asyncio.sleep(0.05)
                    with self.db.snapshot() as connection:
                        self.assertEqual(tuple(connection.iterdump()), before)
                    with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                        RunSupervisor(self.activity, self.make_failure(), other_identity).start()
                    for held in holds:
                        held.require_held()
                    ingress.require_held()
                self.assertEqual(self.facts()["active_seconds"], 5)
                with self.db.snapshot() as connection:
                    self.assertEqual(connection.execute(
                        "SELECT count(*) FROM active_time_intervals WHERE run_id=?",
                        (other_identity.run_id,)).fetchone()[0], 0)
                self.assertFalse(other._task.done())
                ingress.require_held()
            finally:
                self.health.release("two-run-capture")

    async def test_cancelled_outer_wait_keeps_actual_settlement_visible_until_original_completes(self):
        service = self.cancellation()
        command = service.request_cancel(self.identity,
            expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key="cancel")
        entered, release = asyncio.Event(), asyncio.Event()
        original = service._settle

        async def delayed(*args):
            entered.set()
            await release.wait()
            return await original(*args)

        with patch.object(service, "_settle", side_effect=delayed):
            waiter = asyncio.create_task(service.settle_cancel(self.identity, command_id=command["command_id"]))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                with self.assertRaisesRegex(AdmissionDenied, "BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Original inner settlement omitted")
                self.retained()
                release.set()
                self.assertEqual((await service.settle_cancel(self.identity, command_id=command["command_id"]))["status"], "cancelled")
            finally:
                release.set()
                await asyncio.gather(waiter, return_exceptions=True)
        await self.supervisor.wait()
        await asyncio.sleep(0)
        with self.health.lifecycle.hold_ingress() as proof:
            proof.require_held()


class UnstartedIngressTests(UnstartedCancellationTests):
    async def test_cancelled_waiter_keeps_original_artifact_worker_and_absence_hold(self):
        import threading

        await self.dead_original()
        self.cancel_intent()
        service = self.make_cancellation()
        entered, release = threading.Event(), threading.Event()
        original = self.store.publish_raw
        before = self.facts()

        def delayed(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise AssertionError("Test did not release original artifact worker")
            return original(*args, **kwargs)

        with patch.object(self.store, "publish_raw", side_effect=delayed):
            waiter = asyncio.create_task(service.settle_cancel(self.identity,
                expected_run_version=before["run"]["version"]))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                self.assertTrue(self.saver._inspections)
                with self.assertRaisesRegex(AdmissionDenied, "BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("Artifact worker escaped lifecycle ownership")
                self.assertEqual(self.facts(), before)
            finally:
                release.set()
                await asyncio.gather(waiter, return_exceptions=True)
                async with asyncio.timeout(10):
                    while self.health.lifecycle._tasks:
                        await asyncio.sleep(0.01)
        after = self.facts()
        self.assertEqual(after["run"]["status"], "cancelled")
        self.assertEqual(len([row for row in after["run_events"] if row["type"] == "run.finished"]), 1)
        with self.health.lifecycle.hold_ingress() as proof:
            proof.require_held()


class DesktopIngressTests(DesktopRuntimeTests):
    async def test_shutdown_queue_is_retained_and_closed_ingress_does_not_record_intent(self):
        with self.health.lifecycle.hold_ingress() as proof:
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                self.lifecycle.request_shutdown("blocked")
            self.assertIsNone(self.lifecycle._shutdown_id)
            self.assertEqual(self.health.snapshot().maintenance_reasons, frozenset())
            proof.require_held()
        self.lifecycle.request_shutdown("exit")
        with self.assertRaisesRegex(AdmissionDenied, "BUSY"):
            with self.health.lifecycle.hold_ingress():
                self.fail("Queued shutdown omitted")
        await self.lifecycle.wait_shutdown()
        await asyncio.sleep(0)
        with self.health.lifecycle.hold_ingress() as proof:
            proof.require_held()


if __name__ == "__main__":
    unittest.main()
