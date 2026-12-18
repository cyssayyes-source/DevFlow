"""Actual task ownership around local lifecycle capture ingress."""

import asyncio
import unittest

from devflow.runtime.lifecycle_gate import LifecycleGate
from devflow.application.common.errors import AdmissionDenied


class LifecycleGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_scope_closes_before_hold_and_stale_proof_cannot_be_reused(self):
        gate = LifecycleGate()
        with gate.operation():
            with self.assertRaisesRegex(AdmissionDenied, "BUSY"):
                with gate.hold_ingress():
                    self.fail("Active operation frozen")
        with gate.hold_ingress() as proof:
            proof.require_held()
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                with gate.operation():
                    self.fail("New operation admitted")
        with self.assertRaisesRegex(AdmissionDenied, "HOLD_UNVERIFIED"):
            proof.require_held()

    async def test_cancelled_passive_wait_retains_inner_task_before_first_instruction(self):
        gate = LifecycleGate()
        release = asyncio.Event()
        task = gate.spawn(release.wait)
        with self.assertRaisesRegex(AdmissionDenied, "BUSY"):
            with gate.hold_ingress():
                self.fail("Queued task omitted")

        async def wait():
            await asyncio.shield(task)

        waiter = asyncio.create_task(wait())
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertFalse(task.done())
        with self.assertRaisesRegex(AdmissionDenied, "BUSY"):
            with gate.hold_ingress():
                self.fail("Retained task omitted")
        release.set()
        await task
        await asyncio.sleep(0)
        with gate.hold_ingress() as proof:
            proof.require_held()

    async def test_cancel_before_start_releases_registration_without_creating_coroutine(self):
        gate = LifecycleGate()
        called = []

        async def work():
            called.append(True)

        task = gate.spawn(work)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
        self.assertEqual(called, [])
        with gate.hold_ingress() as proof:
            proof.require_held()

    async def test_queued_callback_keeps_capture_busy(self):
        gate = LifecycleGate()
        completed = asyncio.Event()
        gate.schedule(asyncio.get_running_loop(), completed.set)
        with self.assertRaisesRegex(AdmissionDenied, "BUSY"):
            with gate.hold_ingress():
                self.fail("Queued callback omitted")
        await completed.wait()
        with gate.hold_ingress() as proof:
            proof.require_held()

    async def test_cross_thread_ingress_and_original_loop_are_enforced(self):
        gate = LifecycleGate()
        release = asyncio.Event()
        task = asyncio.create_task(release.wait())
        owner = object()
        gate.register_watcher(owner, task)

        def foreign_hold():
            with self.assertRaisesRegex(AdmissionDenied, "LOOP_CONFLICT"):
                with gate.hold_ingress():
                    self.fail("Wrong loop accepted")

        def foreign_operation():
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                with gate.operation():
                    self.fail("Cross-thread ingress accepted")

        try:
            await asyncio.to_thread(foreign_hold)
            with gate.hold_ingress():
                await asyncio.to_thread(foreign_operation)
        finally:
            release.set()
            await task
            gate.unregister_watcher(owner, task)

    async def test_original_watcher_can_resume_but_its_unregistered_child_cannot(self):
        gate = LifecycleGate()
        owner, run = object(), asyncio.Event()
        observed = asyncio.Event()
        rejected = []

        async def watcher():
            await run.wait()
            with gate.operation():
                pass

            async def foreign():
                with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                    with gate.operation():
                        self.fail("Inherited maintenance privilege")
                rejected.append(True)

            await asyncio.create_task(foreign())
            registered = gate.spawn(lambda: asyncio.sleep(0))
            await registered
            observed.set()
            await asyncio.Event().wait()

        task = asyncio.create_task(watcher())
        gate.register_watcher(owner, task)
        try:
            with gate.hold_ingress() as proof:
                self.assertEqual(proof.watchers, (owner,))
                run.set()
                await observed.wait()
                self.assertEqual(rejected, [True])
                proof.require_held()
                with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                    gate.register_watcher(object(), task)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            gate.unregister_watcher(owner, task)


if __name__ == "__main__":
    unittest.main()
