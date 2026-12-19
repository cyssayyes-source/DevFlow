"""Authenticated management API for explicitly selected Skill roots."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from contracts.desktop_v1 import desktop_to_json
from devflow.api.desktop import DesktopProtocolError, DesktopSession, DrainFacts
from devflow.api.skill_sources import CAPABILITY, SkillSourcesApi, is_skill_sources_path
from devflow.skills.registry import SkillSourceRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from tests.support.skills import skill_registry
from devflow.infrastructure.skills import SkillSourceConflict, SkillSourceStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.health import HealthGate
from tests.api.test_desktop import HEADER, VERSIONS, startup


class SkillSourcesApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fixture_root = Path(".local/test-skill-sources-api").resolve()
        fixture_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="fixture-", dir=fixture_root)
        self.addAsyncCleanup(asyncio.to_thread, self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lease = DataDirectoryLease(self.root).__enter__()
        self.addCleanup(self.lease.close)
        self.database = SqliteDatabase(self.root / "business.sqlite3")
        self.database.initialize()
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES (?,?,?,?,?)",
                ("workspace_one", "one", "C:/one", "1:1", "2026-12-14T00:00:00Z"))
            tx.commit()
        self.health = HealthGate()
        self.health.finish_reconcile(0)

        async def drained():
            return DrainFacts(True, True, True, True, True, True, True)

        self.lifecycle = DesktopLifecycle(self.database, self.health, self.lease, drained,
                                          instance_id="skill_sources_api")
        self.lifecycle.reconcile()
        self.session = DesktopSession(self.health, self.lifecycle, versions=VERSIONS,
                                      capabilities=("desktop.lifecycle", CAPABILITY))
        self.session.accept_startup(desktop_to_json("StartupRequest",
            startup(required_capabilities=[CAPABILITY])), host="127.0.0.1", port=12345)
        self.api = SkillSourcesApi(self.session, skill_registry(self.database))
        self.selected = self.root / "selected-skills"
        self.selected.mkdir()

    async def call(self, method="POST", path="/api/v2/skills/sources/register", body=None, *, auth=HEADER, query=""):
        return await self.api.response(method, path, query, auth,
            b"" if body is None else json.dumps(body).encode(), None)

    @unittest.skipUnless(os.name == "nt", "Registers a real Windows workspace root")
    async def test_root_registration_and_disable_require_cas_and_hide_path(self):
        code, raw = await self.call(body={"source_id": "user-skills", "scope": "user", "workspace_id": None,
            "root_path": str(self.selected), "expected_version": None})
        self.assertEqual(code, 200)
        registered = json.loads(raw)["source"]
        self.assertEqual((registered["source_id"], registered["config_version"], registered["enabled"]),
                         ("user-skills", 1, True))
        self.assertNotIn(str(self.selected).encode(), raw)

        code, raw = await self.call("GET", "/api/v2/skills/sources", query="workspace_id=workspace_one")
        self.assertEqual(json.loads(raw)["sources"], [registered])
        code, raw = await self.call(body={"source_id": "user-skills", "enabled": False, "expected_version": 1},
                                    path="/api/v2/skills/sources/set-enabled")
        self.assertEqual(json.loads(raw)["source"]["config_version"], 2)
        self.assertFalse(json.loads(raw)["source"]["enabled"])
        code, raw = await self.call("GET", "/api/v2/skills/sources",
            query="workspace_id=workspace_one&include_disabled=1")
        self.assertFalse(json.loads(raw)["sources"][0]["enabled"])
        with self.assertRaisesRegex(SkillSourceConflict, "SKILL_SOURCE_VERSION_CONFLICT"):
            await self.call(body={"source_id": "user-skills", "enabled": True, "expected_version": 1},
                            path="/api/v2/skills/sources/set-enabled")

    async def test_missing_or_replaced_database_cannot_manage_sources(self):
        with self.assertRaises(ValueError):
            SkillSourcesApi(SimpleNamespace(runtime=object()), SkillSourceRegistry(object(), workspace_factory=WindowsWorkspace))
        self.api.registry.store = SkillSourceStore(SqliteDatabase(self.root / "other.sqlite3"))
        with self.assertRaises(DesktopProtocolError) as error:
            await self.call("GET", query="include_disabled=0")
        self.assertEqual(error.exception.code, "SERVICE_UNAVAILABLE")

    async def test_invalid_auth_payload_and_route_fail_closed(self):
        with self.assertRaises(DesktopProtocolError) as error:
            await self.call(body={}, auth=None)
        self.assertEqual(error.exception.code, "AUTHENTICATION_REQUIRED")
        with self.assertRaises(DesktopProtocolError):
            await self.call(body={"source_id": "../bad", "scope": "user", "workspace_id": None,
                "root_path": str(self.selected), "expected_version": None})
        with self.assertRaises(DesktopProtocolError) as error:
            await self.call("GET", "/api/v2/skills/sources")
        self.assertEqual(error.exception.code, "INVALID_REQUEST")
        self.assertTrue(is_skill_sources_path("/api/v2/skills/sources/register"))
        self.assertFalse(is_skill_sources_path("/api/v2/skills/source-other"))

    @unittest.skipUnless(os.name == "nt", "Registers a real Windows workspace root")
    async def test_user_sources_are_manageable_without_a_workspace(self):
        code, raw = await self.call(body={"source_id": "global-skills", "scope": "user", "workspace_id": None,
            "root_path": str(self.selected), "expected_version": None})
        self.assertEqual(code, 200)
        registered = json.loads(raw)["source"]
        code, raw = await self.call("GET", "/api/v2/skills/sources", query="include_disabled=1")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["sources"], [registered])
        code, raw = await self.call("GET", "/api/v2/skills/sources", query="include_disabled=0")
        self.assertEqual(json.loads(raw)["sources"], [registered])


if __name__ == "__main__":
    unittest.main()
