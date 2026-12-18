"""Actual authenticated listing and K6 reads over committed display metadata."""

import unittest
import sqlite3
from contextlib import contextmanager
from unittest.mock import patch

from contracts.api import validate_http_response
from contracts.desktop_v1 import desktop_to_json
from devflow.api.content import ProjectionContentService
from devflow.api.desktop import DesktopSession
from devflow.api.observation import ObservationApi
from devflow.api.server import DesktopHttpServer
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.inputs import InputService
from devflow.application.common.artifacts import ArtifactAccessDenied
from tests.support.run_queries import run_queries
from tests.api.test_desktop import Runtime, VERSIONS, startup
from tests.api import test_observation as observation_fixture
from tests.runtime.support import NOW, RuntimeFixture


class ArtifactListingTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    open = observation_fixture.ObservationTests.open
    response = observation_fixture.ObservationTests.response

    def setUp(self):
        self.setup_runtime()
        self.run = self.new_run()
        self.other = self.new_run("third")
        self.registry = SqliteArtifactRegistry(self.db)
        self.queries = run_queries(self.db)
        self.api_prefix = "/api/v2"

    async def asyncSetUp(self):
        self.session = DesktopSession(self.health, Runtime(self.health), versions=VERSIONS,
            capabilities=("run.observe", "artifacts.read", "projection.read"))
        parent = self

        class Authorization:
            def authenticate(self, authorization):
                parent.session.authenticate(authorization)

            def require_run_access(self, run_id):
                if run_id not in {parent.run["id"], parent.other["id"]}:
                    raise ArtifactAccessDenied("Run unavailable")

        self.server = await DesktopHttpServer(self.session,
            ProjectionContentService(Authorization(), self.registry, self.store),
            observation=ObservationApi(self.queries, artifacts_enabled=True, health=self.health)).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(
            required_capabilities=["run.observe", "artifacts.read", "projection.read"])),
            host=self.server.host, port=self.server.port)

    def register(self, record, kind="display"):
        with self.db.transaction() as tx:
            self.registry.register(tx, record, kind=kind, created_at=NOW)
            tx.commit()

    def projection(self, content, *, run_id=None, commit=True):
        run_id = run_id or self.run["id"]
        raw = self.store.publish_raw(run_id, b"restricted original " + content)
        self.register(raw, "evidence")
        projection = self.store.publish_projection(run_id, content,
            source_artifact_id=raw.reference.artifact_id, projection_rule_version=7)
        if commit:
            self.register(projection)
        return raw, projection

    def route(self, suffix=""):
        return "/runs/" + self.run["id"] + "/artifacts" + suffix

    def content_route(self, record, *, run_id=None, digest=None, offset=0):
        return (f"/desktop/v1/runs/{run_id or record.run_id}/projections/{record.reference.artifact_id}"
                f"?sha256={digest or record.reference.sha256}&offset={offset}&limit=2")

    async def test_listed_projection_pages_authorize_exact_content_and_never_raw(self):
        self.assertEqual(await self.response(self.route()), (200, {"items": [], "next_cursor": None}))
        content = "A\U0001f600\u4e2d\nB"
        raw, projection = self.projection(content.encode())
        self.projection(b"uncommitted", commit=False)
        self.projection(b"foreign", run_id=self.other["id"])
        with self.db.snapshot() as connection:
            before = tuple(connection.iterdump())
        status, body = await self.response(self.route())
        self.assertEqual(status, 200)
        validate_http_response("listArtifacts", status, body, version=2)
        self.assertEqual(body, {"items": [{
            "id": projection.reference.artifact_id, "run_id": self.run["id"], "kind": "display",
            "content_hash": projection.reference.sha256, "size": len(content.encode()), "created_at": NOW,
            "classification": "redacted_projection", "source_artifact_id": raw.reference.artifact_id,
            "projection_rule_version": 7}], "next_cursor": None})
        fragments, offset = [], 0
        while True:
            status, page = await self.response(self.content_route(projection, offset=offset), prefix=False)
            self.assertEqual(status, 200)
            fragments.append(page["text"])
            offset = page["next_offset"]
            if offset is None:
                break
        self.assertEqual("".join(fragments), content)
        for route in (self.content_route(raw), self.content_route(projection, run_id=self.other["id"]),
                      self.content_route(projection, digest="0" * 64)):
            status, _ = await self.response(route, prefix=False)
            self.assertEqual(status, 404)
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.iterdump()), before)

    async def test_cursor_rejects_collection_change_and_run_change_over_http(self):
        records = [self.projection(str(index).encode())[1] for index in range(3)]
        status, first = await self.response(self.route("?limit=1"))
        self.assertEqual(status, 200)
        self.assertEqual(first["items"][0]["id"], records[0].reference.artifact_id)
        status, rest = await self.response(self.route("?cursor=" + first["next_cursor"]))
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in rest["items"]], [item.reference.artifact_id for item in records[1:]])
        self.projection(b"late registration")
        status, error = await self.response(self.route("?cursor=" + first["next_cursor"]))
        self.assertEqual((status, error["error"]["code"]), (409, "SNAPSHOT_CHANGED"))
        _, fresh = await self.response(self.route("?limit=1"))
        InputService(self.scheduler, self.store).guidance(self.run["id"],
            {"kind": "guidance", "text": "new facts"}, idempotency_key="artifact-input")
        status, error = await self.response(self.route("?cursor=" + fresh["next_cursor"]))
        self.assertEqual((status, error["error"]["code"]), (409, "SNAPSHOT_CHANGED"))

    async def test_disabled_listing_is_not_implied_by_run_observation(self):
        self.projection(b"registered")
        self.server._observation = ObservationApi(self.queries)
        status, error = await self.response(self.route())
        self.assertEqual((status, error["error"]["code"]), (404, "NOT_FOUND"))
        status, _ = await self.response("/runs/" + self.run["id"])
        self.assertEqual(status, 200)

    async def test_authentication_and_frozen_query_validation(self):
        for suffix, expected in (("?limit=0", 422), ("?limit=101", 422), ("?limit=true", 422),
                                 ("?cursor=forged", 422), ("?limit=1&limit=2", 422), ("?raw=true", 422)):
            status, error = await self.response(self.route(suffix))
            self.assertEqual(status, expected)
            validate_http_response("listArtifacts", status, error, version=2)
        status, _ = await self.response(self.route(), authenticated=False)
        self.assertEqual(status, 401)
        status, _ = await self.response(self.route(), headers=("Origin: https://example.invalid",))
        self.assertEqual(status, 403)
        status, error = await self.response("/runs/absent/artifacts")
        self.assertEqual((status, error["error"]["code"]), (404, "RUN_NOT_FOUND"))

    async def test_source_read_failure_closes_shared_health_but_timeout_does_not(self):
        from devflow.application.common.errors import QueryError

        before = self.health.snapshot()
        with patch.object(self.queries, "artifacts", side_effect=QueryError("ARTIFACT_QUERY_TIMEOUT")):
            status, error = await self.response(self.route())
        self.assertEqual((status, error["error"]["code"]), (503, "ARTIFACT_QUERY_TIMEOUT"))
        self.assertEqual(self.health.snapshot(), before)
        self.projection(b"registered")
        snapshot = self.db.snapshot

        @contextmanager
        def denied_source():
            with snapshot() as connection:
                connection.set_authorizer(lambda action, table, *_:
                    sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and table == "artifacts"
                    else sqlite3.SQLITE_OK)
                yield connection

        with patch.object(self.db, "snapshot", denied_source):
            status, error = await self.response(self.route())
        self.assertEqual((status, error["error"]["code"]), (503, "SERVICE_UNAVAILABLE"))
        self.assertEqual((self.health.snapshot().status, self.health.snapshot().revision),
            ("storage_fault", before.revision + 1))


if __name__ == "__main__":
    unittest.main()
