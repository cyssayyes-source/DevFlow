"""Same-Run HTTP controls consume the original native ledger and execution owner."""

import asyncio
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

from contracts.desktop_v1 import desktop_to_json
from devflow.api.controls import DesktopControlsApi
from devflow.api.server import DesktopHttpServer
from devflow.runtime.desktop_controls import DesktopControls
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import IdempotencyConflict, StorageError
from tests.api.test_desktop import HEADER, startup
from tests.integration.test_generation import GenerationFixture


@unittest.skipUnless(os.name == "nt", "Uses the original registered Windows backend")
class DesktopControlsTests(GenerationFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await self.setup_generation()
        self.controls = DesktopControls(self.owner, self.shutdown)
        prepared = await self.prepare()
        self.reference = prepared["intent"]
        self.run = self.intents.confirm(self.reference["intent_id"], digest=self.reference["sha256"],
            confirmation_scope=self.reference["confirmation_scope"], confirmation_id="confirmation_original")

    async def command(self, operation, body, key, resource=None):
        return await self.controls.execute(operation, resource or self.run["id"], body, idempotency_key=key)

    async def test_queued_commands_replay_original_response_after_terminal_without_start(self):
        f = self.f
        paused = await self.command("pauseRun", {"expected_pause_generation": 0}, "pause")
        self.assertEqual((paused[0], paused[1]["run"]["pause_status"]), (200, "paused"))
        guidance = await self.command("submitGuidance", {"kind": "guidance", "text": "Original input"}, "input")
        self.assertEqual(guidance[0], 201)
        self.assertEqual(guidance[1]["run"]["pause_status"], "paused")
        continued = await self.command("continueRun", {"expected_pause_generation": 1}, "continue")
        self.assertEqual(continued[1]["run"]["pause_status"], "active")
        cancelled = await self.command("cancelRun", {"expected_run_version": continued[1]["run"]["version"]}, "cancel")
        self.assertEqual((cancelled[0], cancelled[1]["status"]), (202, "cancelled"))
        before = f.durable()
        self.assertEqual(await self.command("pauseRun", {"expected_pause_generation": 0}, "pause"), paused)
        self.assertEqual(await self.command("submitGuidance", {"kind": "guidance", "text": "Original input"}, "input"), guidance)
        self.assertEqual(await self.command("continueRun", {"expected_pause_generation": 1}, "continue"), continued)
        self.assertEqual(await self.command("cancelRun", {"expected_run_version": continued[1]["run"]["version"]}, "cancel"), cancelled)
        self.assertEqual(f.durable(), before)
        self.assertEqual((self.owner._handles, f.http_requests, f.credential_reads), ({}, [], []))
        self.assertEqual(f.rows("workspace_claims", self.run["id"]), [])
        self.assertEqual(len([row for row in f.rows("run_events", self.run["id"])
                              if row["type"] == "run.finished"]), 1)
        self.assertEqual(len([row for row in f.rows("messages", self.run["id"])
                              if row["usage_class"] == "run_result"]), 1)

    async def test_internal_pause_key_cannot_be_replayed_as_public_control(self):
        self.f.scheduler.set_pause(PauseCommand(self.run["id"], 0, "internal-key", "pause"))
        with self.assertRaises(IdempotencyConflict):
            await self.command("pauseRun", {"expected_pause_generation": 0}, "internal-key")
        with self.f.db.snapshot() as connection:
            self.assertEqual(connection.execute(
                "SELECT count(*) FROM command_receipts WHERE scope=?",
                ("desktop_control:pauseRun:" + self.run["id"],),
            ).fetchone()[0], 0)

    async def test_fresh_version_owner_and_native_scope_refusals_make_no_changes(self):
        before = self.f.durable()
        for operation, request, resource, error in (
            ("pauseRun", {"expected_pause_generation": 7}, None, "PAUSE_GENERATION_CONFLICT"),
            ("cancelRun", {"expected_run_version": 7}, None, "RUN_VERSION_CONFLICT"),
            ("submitGuidance", {"kind": "guidance", "text": "forbidden"}, self.f.run["id"], "RUN_NATIVE_CONFIRMATION_REQUIRED"),
        ):
            with self.assertRaisesRegex(AdmissionDenied, error):
                await self.command(operation, request, "refused", resource)
        self.assertEqual(self.f.durable(), before)
        await self.command("pauseRun", {"expected_pause_generation": 0}, "same-key")
        before = self.f.durable()
        with self.assertRaises(IdempotencyConflict):
            await self.command("pauseRun", {"expected_pause_generation": 1}, "same-key")
        self.assertEqual(self.f.durable(), before)

    async def test_public_receipt_failure_rolls_back_original_pause_and_events(self):
        with self.f.db.transaction() as tx:
            tx.execute("CREATE TEMP TABLE ignored(value)")
        original = self.f.db.transaction
        from devflow.infrastructure.sqlite import SqliteUnitOfWork
        store = SqliteUnitOfWork.store_receipt
        def fail(tx, scope, *args, **kwargs):
            if scope.startswith("desktop_control:"):
                tx.execute("SELECT * FROM missing_control_receipt_table")
            return store(tx, scope, *args, **kwargs)
        before = self.f.durable()
        with patch.object(SqliteUnitOfWork, "store_receipt", new=fail):
            with self.assertRaises(sqlite3.OperationalError):
                await self.command("pauseRun", {"expected_pause_generation": 0}, "pause")
        self.assertEqual(self.f.durable(), before)
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.owner._closed)
        self.assertIsNotNone(original)

    async def test_malformed_public_receipt_is_shared_storage_failure(self):
        await self.command("pauseRun", {"expected_pause_generation": 0}, "pause")
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=?",
                ("desktop_control:pauseRun:" + self.run["id"],))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "CONTROL_RECEIPT_CORRUPT"):
            await self.command("pauseRun", {"expected_pause_generation": 0}, "pause")
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.owner._closed)

    async def test_corrupt_internal_interaction_receipt_is_shared_storage_failure(self):
        await self.command("submitGuidance", {"kind": "guidance", "text": "Original input"}, "probe-original")
        with self.f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body=? WHERE scope=? AND idempotency_key=?",
                       ('{"x":1,"x":2}', "input:" + self.run["id"], "probe-original"))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "CONTROL_RECEIPT_CORRUPT"):
            await self.command("submitGuidance", {"kind": "guidance", "text": "Original input"}, "probe-original")
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.owner._closed)

    async def test_original_sdk_cancel_receipt_precedes_delayed_close_and_terminal(self):
        f = self.f
        self.credentials.install(self.reference["intent_id"], digest=self.reference["sha256"],
            confirmation_scope=self.reference["confirmation_scope"], confirmation_id="confirmation_original",
            secret=__import__("devflow.application.common.credentials", fromlist=["SecretValue"]).SecretValue("offline-control"))
        driver = self.owner.start_confirmed(self.run["id"])
        await asyncio.wait_for(f.entered.wait(), 90)
        version = f.runs.get(self.run["id"])["version"]
        response = await self.command("cancelRun", {"expected_run_version": version}, "cancel-original")
        self.assertEqual((response[0], response[1]["status"]), (202, "cancelling"))
        await asyncio.wait_for(f.transports[0].closing.wait(), 10)
        self.assertEqual(len(f.rows("workspace_claims", self.run["id"])), 1)
        self.assertFalse(any(row["type"] == "run.finished" and row["run_id"] == self.run["id"] for row in f.rows("run_events")))
        f.transports[0].release_close.set()
        await asyncio.wait_for(driver.wait(), 40)
        self.assertEqual(f.runs.get(self.run["id"])["status"], "cancelled")
        before = f.durable()
        self.assertEqual(await self.command("cancelRun", {"expected_run_version": version}, "cancel-original"), response)
        self.assertEqual(f.durable(), before)
        self.assertEqual((len(f.http_requests), f.transports[0].close_count), (1, 1))
        self.assertEqual(f.rows("workspace_claims", self.run["id"]), [])

    async def test_socket_auth_headers_and_disconnect_keep_original_receipt(self):
        self.session._capabilities += ("run.control",)
        api = DesktopControlsApi(self.session, self.controls)
        server = await DesktopHttpServer(self.session, controls=api).start()
        self.addAsyncCleanup(server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=["run.control"])),
            host=server.host, port=server.port)
        async def send(key, *, headers=True, authenticated=True, disconnect=False):
            payload = b'{"expected_pause_generation":0}'
            lines = [f"POST /api/v2/runs/{self.run['id']}/pause HTTP/1.1", f"Host: {server.host}:{server.port}",
                "Content-Type: application/json", f"Content-Length: {len(payload)}"]
            if authenticated:
                lines.append("Authorization: " + HEADER)
            if headers:
                lines.extend(("Idempotency-Key: " + key, "X-DevFlow-HITL-Version: 1"))
            reader, writer = await asyncio.open_connection(server.host, server.port)
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + payload)
            await writer.drain()
            if disconnect:
                writer.close()
                await writer.wait_closed()
                return None
            wire = await reader.read()
            writer.close()
            await writer.wait_closed()
            head, body = wire.split(b"\r\n\r\n", 1)
            return int(head.split(b" ")[1]), json.loads(body)
        before = self.f.durable()
        self.assertEqual((await send("bad", authenticated=False))[0], 401)
        self.assertEqual((await send("bad", headers=False))[0], 422)
        self.assertEqual(self.f.durable(), before)
        await send("disconnected", disconnect=True)
        await self.eventually(lambda: self.f.runs.get(self.run["id"])["pause_status"] == "paused")
        replay = await send("disconnected")
        self.assertEqual(replay[0], 200)
        self.assertEqual(replay[1]["run"]["pause_generation"], 1)
        self.assertEqual(self.owner._handles, {})


if __name__ == "__main__":
    unittest.main()
