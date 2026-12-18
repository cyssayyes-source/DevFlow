"""Same-Run cancellation retains partial startup and real source failures."""

import asyncio
import os
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.desktop_controls import DesktopControls
from devflow.application.common.credentials import SecretValue
from tests.integration.test_generation import GenerationFixture


@unittest.skipUnless(os.name == "nt", "Uses the original registered Windows owner")
class DesktopControlLifecycleTests(GenerationFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await self.setup_generation()
        self.controls = DesktopControls(self.owner, self.shutdown)
        reference = (await self.prepare())["intent"]
        self.run = self.intents.confirm(reference["intent_id"], digest=reference["sha256"],
            confirmation_scope=reference["confirmation_scope"], confirmation_id="confirmation_original")
        self.credentials.install(reference["intent_id"], digest=reference["sha256"],
            confirmation_scope=reference["confirmation_scope"], confirmation_id="confirmation_original",
            secret=SecretValue("offline-partial-control"))

    def partial_start(self):
        with patch.object(self.owner.runtime, "configure_from_run", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                self.owner.start_confirmed(self.run["id"])
        driver = self.owner.get(self.run["id"])
        self.assertIsNone(driver._task)
        self.assertIsNone(driver.supervisor._task)
        self.assertEqual(len(self.f.rows("workspace_claims", self.run["id"])), 1)
        self.assertEqual(self.f.rows("graph_segments", self.run["id"]), [])
        self.assertEqual((self.f.http_requests, self.f.credential_reads), ([], []))
        return driver

    async def test_cancel_partial_start_settles_original_claim_without_starting_graph(self):
        driver = self.partial_start()
        request = {"expected_run_version": self.f.runs.get(self.run["id"])["version"]}
        response = await self.controls.execute("cancelRun", self.run["id"], request,
            idempotency_key="cancel-partial")
        self.assertEqual((response[0], response[1]["status"]), (202, "cancelling"))
        await self.eventually(lambda: not self.owner._control_tasks)
        self.assertEqual(self.f.runs.get(self.run["id"])["status"], "cancelled")
        self.assertIs(self.owner.get(self.run["id"]), driver)
        self.assertIsNone(driver._task)
        self.assertEqual(self.f.rows("graph_segments", self.run["id"]), [])
        self.assertEqual(self.f.rows("workspace_claims", self.run["id"]), [])
        self.assertEqual(sum(row["usage_class"] == "run_result" for row in self.f.rows("messages", self.run["id"])), 1)
        before = self.f.durable()
        self.assertEqual(await self.controls.execute("cancelRun", self.run["id"], request,
            idempotency_key="cancel-partial"), response)
        self.assertEqual(self.f.durable(), before)
        self.assertEqual((self.f.http_requests, self.f.credential_reads), ([], []))

    async def test_cancel_storage_failure_seals_original_owners_but_retains_claim(self):
        driver = self.partial_start()
        request = {"expected_run_version": self.f.runs.get(self.run["id"])["version"]}
        store_receipt = SqliteUnitOfWork.store_receipt

        def fail_receipt(tx, scope, *args, **kwargs):
            if scope.startswith("desktop_control:"):
                tx.execute("SELECT * FROM missing_cancel_public_receipt")
            return store_receipt(tx, scope, *args, **kwargs)

        before = self.f.durable()
        with patch.object(SqliteUnitOfWork, "store_receipt", new=fail_receipt):
            with self.assertRaises(sqlite3.OperationalError):
                await self.controls.execute("cancelRun", self.run["id"], request,
                    idempotency_key="cancel-source-fault")
        await asyncio.sleep(0)
        self.assertEqual(self.f.durable(), before)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.owner._closed)
        self.assertEqual(self.credentials.state(self.run["id"]), "blocked")
        self.assertIs(self.owner.get(self.run["id"]), driver)
        self.assertIsNone(driver._task)
        self.assertIsNone(driver.supervisor._task)
        self.assertFalse(self.owner._control_tasks)
        self.assertFalse(await self.owner.stop_and_drain(timeout=5))
        # The shared fixture cleanup assumes a healthy owner. This path proves
        # the deliberate storage-fault drain refusal and retains the claim.
        self.f.execution = None
        self.assertEqual(len(self.f.rows("workspace_claims", self.run["id"])), 1)
        self.assertEqual(self.f.runs.get(self.run["id"])["status"], "running")
        self.assertFalse(any(row["type"] == "run.finished" for row in self.f.rows("run_events", self.run["id"])))
        self.assertEqual((self.f.http_requests, self.f.credential_reads), ([], []))


if __name__ == "__main__":
    unittest.main()
