"""Retained native control workers remain owned throughout desktop shutdown."""

import asyncio
import os
import sqlite3
import threading
import unittest
from unittest.mock import patch

from tests.support.conversations import conversation_service
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.profiles import TrustedRunProfiles
from tests.integration.test_execution_shutdown import _Fixture


async def _joined_thread(function):
    worker = asyncio.create_task(asyncio.to_thread(function))
    cancelled = False
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancelled = True
    result = worker.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


@unittest.skipUnless(os.name == "nt", "Uses the original registered Windows backend")
class GenerationShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = _Fixture(self)
        await self.f.asyncSetUp()

    async def test_control_capacity_capture_and_passive_drain_cancellation(self):
        f, entered, release = self.f, asyncio.Event(), asyncio.Event()
        owner = f.build()

        async def control():
            entered.set()
            await release.wait()
            return "complete"

        tasks = [owner.spawn_control(control) for _ in range(8)]
        self.addCleanup(release.set)
        await entered.wait()
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_CONTROL_CAPACITY"):
            owner.spawn_control(control)
        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_EXECUTION_OWNER_BUSY"):
            owner.capture_idle()
        with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
            with f.health.lifecycle.hold_ingress():
                self.fail("An original control task still owns ingress")
        waiter = asyncio.create_task(owner.stop_and_drain(timeout=0.03))
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertFalse(await owner.stop_and_drain(timeout=0.03))
        self.assertEqual(set(tasks), owner._control_tasks)
        self.assertTrue(all(not task.done() for task in tasks))
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_OWNER_CLOSED"):
            owner.spawn_control(control)
        release.set()
        self.assertEqual(await asyncio.gather(*tasks), ["complete"] * 8)
        self.assertTrue(await owner.stop_and_drain())
        self.assertEqual(owner._control_tasks, set())
        self.assertEqual((f.http_requests, f.credential_reads), ([], []))

    async def test_shutdown_rechecks_inventory_after_original_confirmation_worker(self):
        f = self.f
        owner = f.build()
        session = conversation_service(f.db).create_session(workspace_id=f.run["workspace_id"], title="Native")
        config = f.runs.configuration(f.run["id"])
        request = {"text": "Original native request", "execution_mode": "controlled_local",
            "model": config["model"], "budget": config["budget"]}
        intents = RunCreationIntentService(f.runs, TrustedRunProfiles((f.profiled,)), f.backend)
        intent = intents.prepare(session["id"], request, idempotency_key="native-create",
            confirmation_scope="original-document")
        entered, release, first_inventory = threading.Event(), threading.Event(), asyncio.Event()
        self.addCleanup(release.set)
        original_ready = f.runs.require_ready
        worker_id = []

        def admitted_ready():
            # This fixture represents a control operation whose admission has
            # already completed; only that original worker may finish its commit.
            if threading.get_ident() in worker_id:
                f.lease.require_held()
                self.assertEqual(f.health.snapshot().status, "healthy")
            else:
                original_ready()

        def confirm():
            worker_id.append(threading.get_ident())
            entered.set()
            if not release.wait(10):
                raise TimeoutError("Original confirmation was not released")
            return intents.confirm(intent.id, digest=intent.sha256,
                confirmation_scope="original-document", confirmation_id="native-confirmation")

        async def control():
            return await _joined_thread(confirm)

        shutdown = ExecutionShutdown(owner)
        original_intents = shutdown._intents
        inventories = []

        def inventory(request_id):
            result = original_intents(request_id)
            inventories.append(result)
            first_inventory.set()
            return result

        with patch.object(f.runs, "require_ready", side_effect=admitted_ready), \
                patch.object(shutdown, "_intents", side_effect=inventory):
            task = owner.spawn_control(control)
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_EXECUTION_OWNER_BUSY"):
                owner.capture_idle()
            waiter = asyncio.create_task(shutdown.stop("native-exit", timeout=0.05))
            await asyncio.wait_for(first_inventory.wait(), 5)
            self.assertTrue(owner._closed)
            self.assertEqual(intents.resolve(intent.id, digest=intent.sha256,
                confirmation_scope="original-document").status, "prepared")
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertIn(task, owner._control_tasks)
            self.assertIn(task, shutdown._pending())
            self.assertFalse(task.done())
            release.set()
            created = await asyncio.wait_for(asyncio.shield(task), 10)
            self.assertTrue(await asyncio.wait_for(shutdown.finish("native-exit"), 15))
        self.assertGreaterEqual(len(inventories), 2)
        self.assertEqual(f.runs.get(created["id"])["status"], "cancelled")
        self.assertEqual(f.runs.get(f.run["id"])["status"], "cancelled")
        with f.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM runs WHERE status NOT IN ('succeeded','failed','cancelled')").fetchone())
            self.assertIsNone(connection.execute("SELECT 1 FROM workspace_claims").fetchone())
        self.assertEqual((owner._control_tasks, owner._handles, f.http_requests, f.credential_reads), (set(), {}, [], []))
        self.assertEqual(f.health.snapshot().status, "healthy")

    async def test_completed_business_refusal_is_observed_without_storage_fault(self):
        owner = self.f.build()

        async def reject():
            raise IdempotencyConflict("Original control refusal")

        task = owner.spawn_control(reject)
        with self.assertRaises(IdempotencyConflict):
            await task
        self.assertEqual(owner._control_tasks, set())
        self.assertTrue(await owner.stop_and_drain())
        self.assertEqual(self.f.health.snapshot().status, "healthy")

    async def test_control_source_failure_broadcasts_and_drain_preserves_original_error(self):
        f, entered, release = self.f, asyncio.Event(), asyncio.Event()
        owner = f.build()

        async def fail():
            entered.set()
            await release.wait()
            with f.db.snapshot() as connection:
                connection.execute("SELECT * FROM missing_generation_source").fetchall()

        task = owner.spawn_control(fail)
        self.addCleanup(release.set)
        await entered.wait()
        waiter = asyncio.create_task(owner.stop_and_drain())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        release.set()
        with self.assertRaisesRegex(sqlite3.OperationalError, "missing_generation_source") as failed:
            await waiter
        self.assertIs(task.exception(), failed.exception)
        self.assertEqual(owner._control_tasks, set())
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        self.assertTrue(owner._closed and owner.models._closed and owner.coordinator._closed)


if __name__ == "__main__":
    unittest.main()
