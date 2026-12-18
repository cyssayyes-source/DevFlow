"""Observe original owner reservations, delayed cleanup and terminal accounting."""

import asyncio
import json
import os
import unittest

from contracts import logical_observation_v1 as codec
from contracts.desktop_v1 import desktop_to_json
from contracts.validation import loads
from devflow.api.desktop import DesktopSession
from devflow.api.logical_observation import CAPABILITY, LogicalObservationApi
from devflow.api.observation import LOGICAL_PREFIX
from devflow.api.server import DesktopHttpServer
from tests.support.run_queries import run_queries
from tests.api.test_desktop import HEADER, VERSIONS, Runtime, startup
from tests.api.test_logical_generation import _Fixture


@unittest.skipUnless(os.name == "nt", "Original Windows execution owner")
class LogicalObservationOwnerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = _Fixture(self)
        await self.f.asyncSetUp()
        self.f.hold_close = True
        self.session = DesktopSession(self.f.health, Runtime(self.f.health), versions=VERSIONS,
                                      capabilities=(CAPABILITY,))
        self.queries = run_queries(self.f.db)
        self.server = await DesktopHttpServer(self.session,
            logical_observation=LogicalObservationApi(self.session, self.queries), heartbeat_seconds=0.05).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[CAPABILITY])),
                                    host=self.server.host, port=self.server.port)

    async def request(self, suffix=""):
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        writer.write((f"GET {LOGICAL_PREFIX}/runs/{self.f.run['id']}{suffix} HTTP/1.1\r\n"
                      f"Host: {self.server.host}:{self.server.port}\r\nAuthorization: {HEADER}\r\n\r\n").encode())
        await writer.drain()
        self.addAsyncCleanup(self.close_writer, writer)
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        self.assertIn(b"200 OK", head)
        return reader

    @staticmethod
    async def close_writer(writer):
        writer.close()
        await writer.wait_closed()

    async def snapshot(self):
        reader = await self.request()
        return codec.decode_snapshot(await asyncio.wait_for(reader.read(), 10))

    async def test_original_reservation_and_cancelled_retirement_are_observable_without_synthetic_budget(self):
        f = self.f
        owner, driver, original_attempt = await f.start_request()
        try:
            requesting = await self.snapshot()
            self.assertEqual(requesting["run"]["status"], "running")
            self.assertEqual(requesting["accounting"]["limits"], f.creation["execution_limits"])
            consumed = requesting["accounting"]["consumed"]
            self.assertEqual((consumed["logical_steps"], consumed["model_attempts"], consumed["tokens"]), (1, 1, 0))
            self.assertGreater(requesting["accounting"]["reserved"]["tokens"], 0)
            driver.cancellation.request_cancel(driver.identity,
                expected_run_version=requesting["run"]["version"], idempotency_key="observed-cancel")
            driver.notify()
            await asyncio.wait_for(f.transports[0].closing.wait(), 15)
            closing = await self.snapshot()
            self.assertEqual(closing["run"]["status"], "cancelling")
            self.assertEqual(closing["accounting"]["reserved"], requesting["accounting"]["reserved"])
            self.assertEqual(len(f.rows("workspace_claims")), 1)
            f.transports[0].release_close.set()
            result = await asyncio.wait_for(driver.wait(), 30)
            await asyncio.wait_for(driver.supervisor.wait(), 10)
            self.assertEqual(result.status, "cancelled")
            before = f.durable()
            final = await self.snapshot()
            self.assertEqual(f.durable(), before)
            self.assertEqual(final["accounting"], f.accounting())
            self.assertEqual(final["accounting"]["reserved"], {"tokens": 0, "active_seconds": 0.0})
            self.assertGreater(final["accounting"]["consumed"]["tokens"], 0)
            self.assertEqual((final["run"]["status"], final["run"]["validation_status"]), ("cancelled", "not_run"))
            self.assertEqual(len([item for item in final["messages"]["items"] if item["usage_class"] == "run_result"]), 1)
            self.assertEqual(f.rows("workspace_claims"), [])
            reader = await self.request("/events?after_seq=0")
            events = []
            while len(events) < final["run"]["last_event_seq"]:
                frame = await asyncio.wait_for(reader.readuntil(b"\n\n"), 10)
                if frame.startswith(b":"):
                    continue
                fields = dict(line.split(": ", 1) for line in frame.decode().strip().split("\n"))
                event = json.loads(fields["data"])
                codec.validate_sse_event(fields["id"], fields["event"], event)
                events.append(event)
            expected = [row | {"payload": loads(row["payload"])} for row in f.rows("run_events")]
            self.assertEqual(events, expected)
            self.assertEqual({event["schema_version"] for event in events}, {2, 3})
            self.assertEqual(len([event for event in events if event["type"] == "run.finished"]), 1)
            self.assertFalse(any(event["type"] == "budget.updated" for event in events))
            self.assertEqual(f.rows("model_attempts")[0]["id"], original_attempt["id"])
            self.assertEqual((len(f.http_requests), len(f.credential_reads)), (1, 1))
            self.assertEqual(f.durable(), before)
        finally:
            f.release_request.set()
            for transport in f.transports:
                transport.release_close.set()
            self.assertTrue(await owner.stop_and_drain(timeout=10))


if __name__ == "__main__":
    unittest.main()
