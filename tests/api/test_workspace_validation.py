"""Real authenticated workspace validation settings without process authority."""

import asyncio
from dataclasses import asdict
import json
from threading import Event
import unittest
from unittest.mock import patch

from contracts.desktop_v1 import desktop_to_json
from contracts.validation import ContractError, loads
from contracts.workspace_validation_v1 import workspace_validation_from_json, workspace_validation_to_json
from devflow.api.desktop import DesktopProtocolError, DesktopSession, DrainFacts
from devflow.api.workspace_validation import CAPABILITY, WorkspaceValidationApi, workspace_validation_error
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.workspace_validation import WorkspaceValidationPolicies
from tests.api.test_desktop import HEADER, TOKEN, VERSIONS, startup
from tests.runtime.support import RuntimeFixture
from tests.runtime.test_workspace_validation import example_scope


class WorkspaceValidationApiTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.setup_runtime()

        async def drained():
            return DrainFacts(True, True, True, True, True, True, True)

        self.lifecycle = DesktopLifecycle(self.db, self.health, self.lease, drained, instance_id="validation_settings_api")
        self.lifecycle.reconcile()
        self.session = DesktopSession(self.health, self.lifecycle, versions=VERSIONS,
            capabilities=("desktop.lifecycle", CAPABILITY))
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[CAPABILITY])),
            host="127.0.0.1", port=12345)
        self.policies = WorkspaceValidationPolicies(self.scheduler, self.store)
        self.api = WorkspaceValidationApi(self.session, self.policies)
        self.instance = self.session._instance_id
        self.scopes = loads(json.dumps([asdict(example_scope())]))

    async def call(self, operation="get", value=None, *, auth=HEADER, **changes):
        request = {"instance_id": self.instance, "workspace_id": "one"} | (value or {})
        arguments = dict(method="POST", path="/workspace-validation/v1/" + operation, query="", authorization=auth,
            body=workspace_validation_to_json("GetRequest" if operation == "get" else "ConfigureRequest", request),
            last_event_id=None)
        arguments.update(changes)
        return await self.api.response(**arguments)

    async def save(self, **changes):
        return await self.call("configure", {"expected_version": None, "idempotency_key": "configure_api", "scopes": self.scopes} | changes)

    async def test_unconfigured_read_save_and_exact_original_replay_are_configuration_only(self):
        code, raw = await self.call()
        self.assertEqual((code, loads(raw)["record"]), (200, None))
        code, raw = await self.save()
        record = workspace_validation_from_json("SettingsResult", raw)["record"]
        self.assertEqual((code, record["version"], record["scopes"]), (200, 1, self.scopes))
        await self.save(expected_version=1, idempotency_key="disable_api", scopes=[])
        self.assertEqual(workspace_validation_from_json("SettingsResult", (await self.save())[1])["record"], record)
        self.assertEqual(loads((await self.call())[1])["record"]["version"], 2)
        self.assertNotIn(TOKEN.encode(), raw)
        with self.db.snapshot() as db:
            for table in ("runs", "workspace_claims", "tool_calls", "model_attempts", "run_validation_policies"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    async def test_authentication_instance_capability_and_route_shape_precede_access(self):
        with patch.object(self.policies, "configure", side_effect=AssertionError("No settings access")):
            for auth in (None, "Bearer " + "00" * 32):
                with self.assertRaises(DesktopProtocolError) as error:
                    await self.call("configure", {"expected_version": None, "idempotency_key": "config", "scopes": []}, auth=auth)
                self.assertEqual(error.exception.code, "AUTHENTICATION_REQUIRED")
            with self.assertRaisesRegex(AdmissionDenied, "VALIDATION_INSTANCE_CHANGED"):
                await self.save(instance_id="foreign")
            for changes, expected in (({"method": "GET"}, "METHOD_NOT_ALLOWED"), ({"query": "scope=unit"}, "INVALID_REQUEST"),
                    ({"last_event_id": "one"}, "INVALID_REQUEST"), ({"path": "/workspace-validation/v1/execute"}, "NOT_FOUND")):
                with self.subTest(changes=changes), self.assertRaises(DesktopProtocolError) as error:
                    await self.call(**changes)
                self.assertEqual(error.exception.code, expected)
            self.session._capabilities = ("desktop.lifecycle",)
            with self.assertRaises(DesktopProtocolError):
                await self.save()

    async def test_stale_version_and_conflicting_retry_do_not_replace_original(self):
        original = loads((await self.save())[1])["record"]
        with self.assertRaises(AdmissionDenied) as error:
            await self.save(idempotency_key="stale")
        self.assertEqual(workspace_validation_error(error.exception)[0], 409)
        with self.assertRaises(IdempotencyConflict) as error:
            await self.save(scopes=[])
        self.assertEqual(workspace_validation_error(error.exception)[0], 409)
        self.assertEqual(loads((await self.call())[1])["record"], original)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_missing_workspace_and_closed_admission_refuse_without_write(self):
        with self.assertRaisesRegex(AdmissionDenied, "WORKSPACE_NOT_AVAILABLE") as error:
            await self.call(value={"workspace_id": "missing"})
        self.assertEqual(workspace_validation_error(error.exception)[0], 404)
        self.health.hold("settings_test")
        with self.assertRaises(DesktopProtocolError):
            await self.save()
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_validation_policies").fetchone()[0], 0)

    async def test_complete_dto_validation_rejects_traversal_extra_authority_and_secret_environment(self):
        for changes in ({"start_directory": "../outside"}, {"executable": "python.exe"},
                {"requirements_ref": {"artifact_id": "chosen"}},
                {"environment": {**self.scopes[0]["environment"], "configuration": [["api_key", "secret"]]}}):
            scope = self.scopes[0] | changes
            with self.subTest(changes=changes), self.assertRaises((AdmissionDenied, ContractError, ValueError)) as error:
                await self.save(scopes=[scope])
            self.assertEqual(workspace_validation_error(error.exception)[0], 422)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_cancelled_http_request_joins_original_mutation_worker(self):
        entered, release = Event(), Event()
        original = self.policies.configure

        def blocked(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Settings worker was not released")
            return original(*args, **kwargs)

        with patch.object(self.policies, "configure", blocked):
            task = asyncio.create_task(self.save())
            try:
                async with asyncio.timeout(5):
                    while not entered.is_set():
                        await asyncio.sleep(.01)
                task.cancel()
                await asyncio.sleep(.02)
                self.assertFalse(task.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.policies.current("one").version, 1)

    async def test_storage_failure_faults_original_health_and_projects_no_details(self):
        with patch.object(self.policies, "current", side_effect=OSError("private path secret")):
            with self.assertRaises(OSError) as error:
                await self.call()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        code, raw = workspace_validation_error(error.exception)
        self.assertEqual(code, 503)
        self.assertNotIn(b"private", raw)

    def test_foreign_data_domain_is_rejected(self):
        from devflow.infrastructure.sqlite import SqliteDatabase
        from devflow.runtime.scheduler import RunScheduler

        scheduler = RunScheduler(SqliteDatabase(self.root / "foreign.sqlite3"), self.health, self.lease, worker_id="foreign")
        with self.assertRaises(ValueError):
            WorkspaceValidationApi(self.session, WorkspaceValidationPolicies(scheduler, self.store))
        from devflow.infrastructure.artifacts import LocalArtifactStore
        from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
        foreign_registry = LocalArtifactStore(self.store.root, SqliteArtifactRegistry(scheduler.database))
        with self.assertRaises(ValueError):
            WorkspaceValidationApi(self.session, WorkspaceValidationPolicies(self.scheduler, foreign_registry))
        directory = self.root / "foreign-artifacts"
        directory.mkdir()
        store = LocalArtifactStore(directory, SqliteArtifactRegistry(self.db))
        with self.assertRaises(ValueError):
            WorkspaceValidationApi(self.session, WorkspaceValidationPolicies(self.scheduler, store))
