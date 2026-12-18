"""Real created logical Runs, original SQLite snapshots and authenticated SSE."""

import asyncio
import json
import unittest
from unittest.mock import patch

from contracts import logical_observation_v1 as codec
from contracts.api import validate_http_response
from contracts.desktop_v1 import desktop_to_json
from contracts.validation import loads
from devflow.api.desktop import DesktopSession
from devflow.api.logical_observation import CAPABILITY, LogicalObservationApi
from devflow.api.observation import LOGICAL_PREFIX, ObservationApi
from devflow.api.server import DesktopHttpServer, HttpLimits
from devflow.runtime.accounting_events import append_accounting_update
from devflow.application.common.errors import QueryError
from tests.support.run_queries import run_queries
from tests.api.test_desktop import HEADER, VERSIONS, Runtime, startup
from tests.runtime import test_logical_runs as creation


class LogicalObservationHttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = creation.LogicalRunCreationTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.run = self.f.create()
        self.db, self.health = self.f.f.db, self.f.health
        self.queries = run_queries(self.db)
        self.session = DesktopSession(self.health, Runtime(self.health), versions=VERSIONS,
            capabilities=("run.observe", CAPABILITY))
        self.logical = LogicalObservationApi(self.session, self.queries)
        self.server = await DesktopHttpServer(self.session, observation=ObservationApi(self.queries),
            logical_observation=self.logical, limits=HttpLimits(connections=4), heartbeat_seconds=0.05).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[CAPABILITY])),
                                    host=self.server.host, port=self.server.port)

    def dump(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def append(self):
        with self.db.transaction() as tx:
            append_accounting_update(tx, self.run["id"], "2026-12-08T00:00:00Z")
            tx.commit()

    async def open(self, suffix="", *, prefix=LOGICAL_PREFIX, authenticated=True, headers=(), method="GET"):
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        parts = [f"{method} {prefix}/runs/{self.run['id']}{suffix} HTTP/1.1",
                 f"Host: {self.server.host}:{self.server.port}"]
        if authenticated:
            parts.append("Authorization: " + HEADER)
        if method == "POST":
            parts.append("Content-Type: application/json")
        parts.extend(headers)
        writer.write(("\r\n".join(parts) + "\r\n\r\n").encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        self.addAsyncCleanup(self.close_writer, writer)
        return int(head.split()[1]), head, reader, writer

    @staticmethod
    async def close_writer(writer):
        writer.close()
        await writer.wait_closed()

    async def response(self, suffix="", **kwargs):
        status, head, reader, _ = await self.open(suffix, **kwargs)
        self.assertIn(b"Cache-Control: no-store", head)
        return status, json.loads(await asyncio.wait_for(reader.read(), 5))

    async def frame(self, reader):
        while True:
            frame = await asyncio.wait_for(reader.readuntil(b"\n\n"), 5)
            if frame.startswith(b":"):
                continue
            fields = dict(line.split(": ", 1) for line in frame.decode().strip().split("\n"))
            value = loads(fields["data"])
            codec.validate_sse_event(fields["id"], fields["event"], value)
            return value

    async def test_real_creation_snapshot_uses_original_configuration_and_same_sqlite_snapshot(self):
        before = self.dump()
        status, value = await self.response()
        self.assertEqual(status, 200)
        codec.encode_snapshot(value)
        self.assertEqual(value["run"], self.run)
        self.assertNotIn("budget", value)
        self.assertEqual(value["accounting"]["limits"], {"mode": "loop_only.v1", "max_loops": 4})
        self.assertEqual(value["accounting"]["consumed"]["logical_steps"], 0)
        self.assertEqual(value["messages"]["items"][0]["content"], self.f.request["text"])
        self.assertEqual(self.dump(), before)
        original = self.queries.logical_snapshot(self.run["id"])
        from devflow.runtime.accounting import read_loop_accounting

        def concurrent_commit(reader, run_id):
            self.append()
            return read_loop_accounting(reader, run_id)

        with patch.object(self.queries, "_accounting", side_effect=concurrent_commit):
            self.assertEqual(self.queries.logical_snapshot(self.run["id"]), original)
        current = self.queries.logical_snapshot(self.run["id"])
        self.assertEqual(current["run"]["last_event_seq"], original["run"]["last_event_seq"] + 1)
        with self.db.snapshot() as reader:
            row = self.queries._run(reader, self.run["id"])
            cursor = self.queries._cursor(row, 1)
        self.append()
        status, error = await self.response("?tools_cursor=" + cursor)
        self.assertEqual((status, error["error"]["code"]), (409, "SNAPSHOT_CHANGED"))
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_v2_route_negotiates_capability_and_preserves_original_read_run_and_events(self):
        from contracts import logical_observation_v2
        from devflow.api.logical_observation import V2_CAPABILITY
        from devflow.api.observation import LOGICAL_V2_PREFIX

        before = self.dump()
        self.assertEqual((await self.response(prefix=LOGICAL_V2_PREFIX))[0], 503)
        with patch.object(self.session, "_capabilities", ("run.observe", CAPABILITY, V2_CAPABILITY)):
            status, value = await self.response(prefix=LOGICAL_V2_PREFIX)
            self.assertEqual(status, 200)
            logical_observation_v2.encode_snapshot(value)
            legacy_value = self.queries.logical_snapshot(self.run["id"])
            self.assertEqual(value, legacy_value | {"contract_version": V2_CAPABILITY})
            status, _, reader, _ = await self.open("/events?after_seq=0", prefix=LOGICAL_V2_PREFIX)
            self.assertEqual(status, 200)
            self.assertEqual((await self.frame(reader))["seq"], 1)
            self.assertEqual((await self.frame(reader))["seq"], 2)
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_mixed_original_events_resume_by_seq_and_only_publish_committed_facts(self):
        self.append()
        before = self.dump()
        status, head, reader, _ = await self.open("/events?after_seq=0")
        self.assertEqual(status, 200)
        self.assertIn(b"text/event-stream", head)
        first = [await self.frame(reader) for _ in range(3)]
        self.assertEqual([item["schema_version"] for item in first], [2, 2, 3])
        self.assertEqual([item["seq"] for item in first], [1, 2, 3])
        self.assertEqual(first[-1]["payload"], self.queries.logical_snapshot(self.run["id"])["accounting"])
        self.assertEqual(self.dump(), before)
        with self.db.transaction() as tx:
            append_accounting_update(tx, self.run["id"], "2026-12-08T00:00:01Z")
            self.assertEqual(self.queries.logical_events(self.run["id"], after_seq=3).events, ())
        self.assertEqual(self.dump(), before)
        status, _, resumed, _ = await self.open("/events", headers=(f"Last-Event-ID: {self.run['id']}:3",))
        self.assertEqual(status, 200)
        self.append()
        left, right = await asyncio.gather(self.frame(reader), self.frame(resumed))
        self.assertEqual(left, right)
        self.assertEqual(left["seq"], 4)
        status, body = await self.response("/events")
        self.assertEqual((status, body["error"]["code"]), (429, "STREAM_CAPACITY_EXCEEDED"))
        await asyncio.wait_for(self.server.close(), 5)
        self.assertEqual(self.server._streams, 0)
        await asyncio.wait_for(reader.read(), 5)
        await asyncio.wait_for(resumed.read(), 5)

    async def test_explicit_protocol_auth_capability_and_cursor_refusals_make_no_writes(self):
        before = self.dump()
        for suffix, options, expected in (
            ("", {"authenticated": False}, 401), ("", {"method": "POST"}, 405),
            ("", {"headers": ("Origin: http://127.0.0.1",)}, 403),
            ("?limit=0", {}, 422), ("?limit=1&limit=2", {}, 422), ("?limit=%31", {}, 422),
            ("/inputs", {}, 404), ("/events?after_seq=99", {}, 422),
            ("/events", {"headers": ("Last-Event-ID: foreign:1",)}, 422),
            ("", {"prefix": "/api/v2"}, 409), ("/events", {"prefix": "/api/v2"}, 409),
        ):
            with self.subTest(suffix=suffix, options=options):
                status, error = await self.response(suffix, **options)
                self.assertEqual(status, expected)
                validate_http_response("getRun", status, error, version=2)
        for capability in ((), ("run.observe",)):
            with patch.object(self.session, "_capabilities", capability):
                status, _ = await self.response()
                self.assertEqual(status, 503)
        with patch.object(self.server, "_logical_observation", None):
            self.assertEqual((await self.response())[0], 503)
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        from devflow.runtime.run_profiles import TrustedRunProfiles
        legacy = self.f.f.service.create_profiled("other_session", self.f.f.request,
            idempotency_key="legacy", profiles=TrustedRunProfiles((self.f.legacy,)))
        self.run = legacy
        self.assertEqual((await self.response())[0], 409)
        status, body = await self.response(prefix="/api/v2")
        self.assertEqual(status, 200)
        validate_http_response("getRun", status, body, version=2)

    async def test_corrupt_source_event_faults_before_headers_and_never_skips_cursor(self):
        self.append()
        with self.db.transaction() as tx:
            tx.execute("UPDATE run_events SET payload=? WHERE run_id=? AND seq=3",
                       ('{"corrupt":true}', self.run["id"]))
            tx.commit()
        before = self.dump()
        status, error = await self.response("/events?after_seq=0")
        self.assertEqual((status, error["error"]["code"]), (503, "SERVICE_UNAVAILABLE"))
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.dump(), before)

    async def test_live_stream_ends_on_foreign_accounting_binding_without_emitting_or_skipping_it(self):
        status, _, reader, _ = await self.open("/events")
        self.assertEqual(status, 200)
        self.assertEqual([(await self.frame(reader))["seq"] for _ in range(2)], [1, 2])
        with self.db.transaction() as tx:
            append_accounting_update(tx, self.run["id"], "2026-12-08T00:00:00Z")
            row = tx.execute("SELECT payload FROM run_events WHERE run_id=? AND seq=3", (self.run["id"],)).fetchone()
            payload = loads(row[0]) | {"limits_ref": "0" * 64}
            tx.execute("UPDATE run_events SET payload=? WHERE run_id=? AND seq=3",
                       (json.dumps(payload), self.run["id"]))
            tx.commit()
        before = self.dump()
        tail = await asyncio.wait_for(reader.read(), 5)
        self.assertNotIn(b"data:", tail)
        self.assertNotIn(b"HTTP/1.1", tail)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.dump(), before)

    async def test_source_config_corruption_is_not_a_client_protocol_error(self):
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_configuration")
            tx.execute("UPDATE run_configurations SET config_snapshot='[]' WHERE run_id=?", (self.run["id"],))
            tx.commit()
        before = self.dump()
        status, error = await self.response()
        self.assertEqual((status, error["error"]["code"]), (503, "SERVICE_UNAVAILABLE"))
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.dump(), before)


if __name__ == "__main__":
    unittest.main()
