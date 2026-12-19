"""Original desktop authentication/instance ownership around management only."""

import asyncio
import os
from threading import Event
import unittest
from unittest.mock import patch

from contracts.desktop_v1 import desktop_to_json
from contracts.local_index_v1 import local_index_from_json, local_index_to_json
from contracts.validation import ContractError, loads
from devflow.api.desktop import DesktopProtocolError, DesktopSession, DrainFacts
from devflow.api.local_index import CAPABILITY, LocalIndexApi, local_index_error
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.local_index_management import LocalIndexManagement
from devflow.runtime.local_index_service import LocalIndexService
from devflow.application.common.errors import AdmissionDenied
from tests.api.test_desktop import HEADER, TOKEN, VERSIONS, startup
from tests.runtime.support import RuntimeFixture


class LocalIndexContractTests(unittest.TestCase):
    def test_contract_exact_counters_duplicate_json_and_extra_fields(self):
        for raw in (b'{"instance_id":"one","instance_id":"two"}',
                b'{"instance_id":"one","enabled":true,"expected_settings_revision":1.0}',
                b'{"instance_id":"one","enabled":true,"expected_settings_revision":false}'):
            with self.subTest(raw=raw):
                with self.assertRaises(ContractError):
                    local_index_from_json("SetEnabledRequest", raw)


@unittest.skipUnless(os.name == "nt", "Requires Windows private directory security and workspace handles")
class LocalIndexApiTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.setup_runtime()

        async def drained():
            return DrainFacts(True, True, True, True, True, True, True)

        self.lifecycle = DesktopLifecycle(self.db, self.health, self.lease, drained, instance_id="local_index_api")
        self.lifecycle.reconcile()
        self.session = DesktopSession(self.health, self.lifecycle, versions=VERSIONS,
            capabilities=("desktop.lifecycle", CAPABILITY))
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[CAPABILITY])),
            host="127.0.0.1", port=12345)
        self.index_service = LocalIndexService(self.db, self.store)
        self.management = LocalIndexManagement(self.index_service, self.root / "local-index",
            require_held=self.lease.require_held)
        self.api = LocalIndexApi(self.session, self.management)
        self.instance = self.session._instance_id

    async def call(self, operation, kind, value=None, *, auth=HEADER, **changes):
        request = {"instance_id": self.instance} | (value or {})
        arguments = dict(method="POST", path="/local-index/v1/" + operation,
            query="", authorization=auth, body=local_index_to_json(kind, request), last_event_id=None)
        arguments.update(changes)
        return await self.api.response(**arguments)

    async def test_real_session_status_and_enable_are_management_only(self):
        code, raw = await self.call("status", "StatusRequest")
        self.assertEqual(code, 200)
        result = local_index_from_json("StatusResult", raw)
        self.assertEqual((result["status"]["enabled"], result["status"]["model_ready"]), (False, False))
        self.assertNotIn(TOKEN.encode(), raw)
        self.assertNotIn(str(self.root).encode(), raw)
        code, raw = await self.call("set-enabled", "SetEnabledRequest", {"enabled": True, "expected_settings_revision": 0})
        result = local_index_from_json("StatusResult", raw)
        self.assertTrue(result["status"]["enabled"])
        self.assertFalse(result["status"]["model_ready"])
        with self.db.snapshot() as reader:
            for table in ("runs", "workspace_claims", "tool_calls", "model_attempts", "run_creation_intents"):
                self.assertEqual(reader.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    async def test_authentication_and_instance_precede_any_mutation(self):
        with patch.object(self.management, "set_enabled", side_effect=AssertionError("No mutation")):
            for auth in (None, "Bearer " + "00" * 32):
                with self.assertRaises(DesktopProtocolError) as error:
                    await self.call("set-enabled", "SetEnabledRequest",
                        {"enabled": True, "expected_settings_revision": 0}, auth=auth)
                self.assertEqual(error.exception.code, "AUTHENTICATION_REQUIRED")
            with self.assertRaises(AdmissionDenied) as error:
                await self.call("set-enabled", "SetEnabledRequest",
                    {"instance_id": "foreign", "enabled": True, "expected_settings_revision": 0})
            self.assertEqual(error.exception.code, "INDEX_INSTANCE_CHANGED")

    async def test_route_shape_and_disabled_capability_reject_without_manager_io(self):
        for changes, expected in (({"method": "GET"}, "METHOD_NOT_ALLOWED"),
                ({"query": "path=C:/model"}, "INVALID_REQUEST"),
                ({"last_event_id": "1"}, "INVALID_REQUEST"), ({"path": "/local-index/v1/unknown"}, "NOT_FOUND")):
            with self.subTest(changes=changes):
                with self.assertRaises(DesktopProtocolError) as error:
                    await self.call("status", "StatusRequest", **changes)
                self.assertEqual(error.exception.code, expected)
        self.session._capabilities = ("desktop.lifecycle",)
        with self.assertRaises(DesktopProtocolError):
            await self.call("status", "StatusRequest")

    async def test_unconfirmed_download_arbitrary_url_or_extra_path_is_not_a_command(self):
        for value in ({"confirmed": False, "expected_settings_revision": 0},
                {"confirmed": True, "expected_settings_revision": 0, "url": "https://example.com/model"},
                {"confirmed": True, "expected_settings_revision": 0, "destination": "C:/somewhere"}):
            with self.subTest(value=value):
                with self.assertRaises(ContractError):
                    await self.call("download", "DownloadRequest", value)

    async def test_revision_conflict_preserves_original_setting(self):
        await self.call("set-enabled", "SetEnabledRequest", {"enabled": True, "expected_settings_revision": 0})
        with self.assertRaises(AdmissionDenied) as error:
            await self.call("set-enabled", "SetEnabledRequest", {"enabled": False, "expected_settings_revision": 0})
        code, raw = local_index_error(error.exception)
        self.assertEqual((code, loads(raw)["error_code"]), (409, "INDEX_SETTINGS_REVISION_CONFLICT"))
        self.assertTrue(self.management.status()["enabled"])

    async def test_storage_fault_uses_original_health_without_echoing_path(self):
        with patch.object(self.management, "_save", side_effect=OSError("sensitive local path")):
            with self.assertRaises(OSError) as error:
                await self.call("set-enabled", "SetEnabledRequest", {"enabled": True, "expected_settings_revision": 0})
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        code, raw = local_index_error(error.exception)
        self.assertEqual(code, 503)
        self.assertNotIn(b"sensitive", raw)

    async def test_cancelled_request_joins_original_setting_worker(self):
        entered, release = Event(), Event()
        original = self.management.set_enabled

        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Original setting worker was not released")
            return original(*args, **kwargs)

        with patch.object(self.management, "set_enabled", blocked):
            task = asyncio.create_task(self.call("set-enabled", "SetEnabledRequest",
                {"enabled": True, "expected_settings_revision": 0}))
            async with asyncio.timeout(5):
                while not entered.is_set():
                    await asyncio.sleep(.01)
            task.cancel()
            await asyncio.sleep(.02)
            self.assertFalse(task.done())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(self.management.status()["enabled"])

    def test_original_data_domain_and_lease_are_required(self):
        from devflow.infrastructure.sqlite import SqliteDatabase
        foreign_service = LocalIndexService(SqliteDatabase(self.root / "foreign.sqlite3"), self.store)
        foreign = LocalIndexManagement(foreign_service, self.root / "foreign-index",
            require_held=self.lease.require_held)
        with self.assertRaises(ValueError):
            LocalIndexApi(self.session, foreign)
