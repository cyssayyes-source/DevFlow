"""Adapter-only controls tests; the explicit service does not model persistence."""

import asyncio
from copy import deepcopy
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from contracts.api import validate_http_response
from contracts.desktop_v1 import desktop_to_json
from contracts.tests.test_api_v2 import examples_v2
from devflow.api.controls import DesktopControlsApi, MAX_REQUEST_BYTES, controls_error, is_controls_path
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.health import HealthGate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactError
from devflow.application.common.errors import IdempotencyConflict, StorageError
from tests.api.test_desktop import HEADER, VERSIONS, startup


ROUTES = {
    "pauseRun": "/api/v2/runs/run_demo/pause", "continueRun": "/api/v2/runs/run_demo/continue",
    "submitGuidance": "/api/v2/runs/run_demo/inputs", "cancelRun": "/api/v2/runs/run_demo/cancel",
    "answerQuestion": "/api/v2/questions/question_demo/answer", "decideApproval": "/api/v2/approvals/approval_demo/decision",
}


class _Service:
    def __init__(self, health):
        self.owner = SimpleNamespace(scheduler=SimpleNamespace(health=health))
        self.shutdown = SimpleNamespace(owner=self.owner)
        self.calls = []
        self.failure = None
        self.result = None
        self.entered = None
        self.release = None

    async def execute(self, operation_id, resource_id, body, *, idempotency_key):
        self.calls.append((operation_id, resource_id, deepcopy(body), idempotency_key))
        if self.entered is not None:
            self.entered.set()
            await self.release.wait()
        if self.failure is not None:
            raise self.failure
        if self.result is not None:
            return self.result
        value = examples_v2()[operation_id]
        return value["status"], value["response"]


class DesktopControlsApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.health = HealthGate()
        self.service = _Service(self.health)
        self.lifecycle = Mock(spec=DesktopLifecycle)
        self.lifecycle.execution = self.service.shutdown
        self.session = DesktopSession(self.health, self.lifecycle, versions=VERSIONS, capabilities=("run.control",))
        self.session.accept_startup(desktop_to_json("StartupRequest", startup()), host="127.0.0.1", port=23456)
        self.api = DesktopControlsApi(self.session, self.service)
        self.cases = examples_v2()

    async def call(self, operation="pauseRun", **changes):
        case = self.cases[operation]
        args = {"method": "POST", "path": ROUTES[operation], "query": "", "authorization": HEADER,
                "body": json.dumps(case["body"]).encode(), "last_event_id": None,
                "idempotency_key": "original_key", "hitl_version": "1"}
        args.update(changes)
        return await self.api.response(**args)

    async def test_six_frozen_commands_preserve_service_response_and_original_key(self):
        for operation, case in ((op, self.cases[op]) for op in ROUTES):
            with self.subTest(operation=operation):
                status, encoded = await self.call(operation)
                self.assertEqual((status, json.loads(encoded)), (case["status"], case["response"]))
                self.assertEqual(self.service.calls[-1], (operation, case["id"], case["body"], "original_key"))
                validate_http_response(operation, status, json.loads(encoded), version=2)
        self.lifecycle.startup_evidence.assert_not_called()

    async def test_named_tool_decision_keeps_original_route_receipt_and_strict_context(self):
        from contracts.tests.test_logical_observation_v2 import approval_response
        from devflow.runtime.desktop_controls import DesktopControls

        value = approval_response()
        self.service.result = (202, value)
        status, encoded = await self.call("decideApproval")
        self.assertEqual((status, json.loads(encoded)), (202, value))
        self.assertEqual(DesktopControls._checked("decideApproval", 202, value,
            run_id=value["run"]["id"], resource_id=value["approval"]["id"]), value)
        changed = deepcopy(value)
        changed["approval"]["run_id"] = "foreign"
        self.service.result = (202, changed)
        with self.assertRaisesRegex(StorageError, "CONTROL_RESPONSE_INVALID"):
            await self.call("decideApproval")

    async def test_authentication_capability_and_original_owner_binding(self):
        with self.assertRaisesRegex(DesktopProtocolError, "AUTHENTICATION_REQUIRED"):
            await self.call(authorization=None, body=b"not JSON")
        self.assertEqual(self.service.calls, [])
        self.session._capabilities = ()
        with self.assertRaisesRegex(DesktopProtocolError, "SERVICE_UNAVAILABLE"):
            await self.call()
        self.assertEqual(self.service.calls, [])
        self.session._capabilities = ("run.control",)
        for field in ("health", "owner", "lifecycle", "execution"):
            service = _Service(self.health)
            lifecycle = Mock(spec=DesktopLifecycle)
            lifecycle._execution = service.shutdown
            session = DesktopSession(self.health, lifecycle, versions=VERSIONS, capabilities=("run.control",))
            if field == "health":
                service.owner.scheduler.health = HealthGate()
            elif field == "owner":
                service.shutdown.owner = object()
            elif field == "lifecycle":
                session._runtime = SimpleNamespace(_execution=service.shutdown)
            else:
                lifecycle._execution = object()
            with self.subTest(field=field), self.assertRaises(ValueError):
                DesktopControlsApi(session, service)

    async def test_cancel_and_original_receipts_do_not_read_mutable_readiness(self):
        self.health.storage_fault("TEST_FAULT")
        self.session.readiness = Mock(side_effect=AssertionError("No pre-service readiness read"))
        self.service.failure = StorageError("FAULT_AFTER_ORIGINAL_STOP")
        with self.assertRaisesRegex(StorageError, "FAULT_AFTER_ORIGINAL_STOP"):
            await self.call("cancelRun")
        self.assertEqual(self.service.calls[-1][0], "cancelRun")
        self.service.failure = None
        for operation in ROUTES:
            await self.call(operation)
        self.session.readiness.assert_not_called()

    async def test_only_fixed_posts_without_query_or_event_cursor_are_accepted(self):
        for operation in ROUTES:
            for change, expected in (({"method": "GET"}, "METHOD_NOT_ALLOWED"),
                                     ({"method": "PUT"}, "METHOD_NOT_ALLOWED"),
                                     ({"query": "x=1"}, "INVALID_REQUEST"),
                                     ({"last_event_id": "run_demo:1"}, "INVALID_REQUEST")):
                with self.subTest(operation=operation, change=change), self.assertRaisesRegex(DesktopProtocolError, expected):
                    await self.call(operation, **change)
        for path in ("/api/v2/runs/run_demo/retry", "/api/v2/runs/run_demo/recover", "/api/v2/runs/run_demo/pause/",
                     "/api/v2/runs/run%5Fdemo/pause", "/api/v1/runs/run_demo/pause", "/api/v2/sessions/session_demo/runs"):
            with self.subTest(path=path), self.assertRaisesRegex(DesktopProtocolError, "NOT_FOUND"):
                await self.call(path=path)
        for path in (*ROUTES.values(), "/api/v2/runs/run_demo/retry", "/api/v2/runs/run_demo/recover"):
            self.assertTrue(is_controls_path(path))
        for path in ("/api/v2/runs/run_demo", "/api/v2/runs/run_demo/events", "/api/v2/runs/run_demo/artifacts",
                     "/api/v2/sessions/session_demo/messages", "/desktop/v1/readiness"):
            self.assertFalse(is_controls_path(path))
        self.assertEqual(self.service.calls, [])

    async def test_required_headers_and_exact_control_counters(self):
        for changes in ({"idempotency_key": None}, {"idempotency_key": ""}, {"idempotency_key": "x" * 129},
                        {"hitl_version": None}, {"hitl_version": "2"}, {"hitl_version": 1}):
            with self.subTest(changes=changes), self.assertRaisesRegex(DesktopProtocolError, "INVALID_REQUEST"):
                await self.call(**changes)
        for operation in ROUTES:
            for field, original in self.cases[operation]["body"].items():
                if type(original) is not int:
                    continue
                for number in (True, False, float(original), 9007199254740992):
                    body = self.cases[operation]["body"] | {field: number}
                    with self.subTest(operation=operation, field=field, number=number), self.assertRaisesRegex(DesktopProtocolError, "INVALID_REQUEST"):
                        await self.call(operation, body=json.dumps(body).encode())
        self.assertEqual(self.service.calls, [])

    async def test_strict_bounded_json_rejects_before_dispatch_without_echo(self):
        malformed = (b'{"expected_pause_generation":0,"expected_pause_generation":1}',
                     b'{"expected_pause_generation":0,"expected_pause_generati\\u006fn":1}',
                     b'{"expected_pause_generation":NaN}', b'{"expected_pause_generation":Infinity}',
                     b'{} trailing', b'[]', b'null', b'\xff', b'{"secret":"FAKE_MARKER"}',
                     b'{"expected_pause_generation":0,"secret":"\\ud800"}', b"[" * 66 + b"]" * 66)
        for body in malformed:
            with self.subTest(body=body), self.assertRaisesRegex(DesktopProtocolError, "INVALID_REQUEST") as caught:
                await self.call(body=body)
            self.assertNotIn("FAKE_MARKER", str(caught.exception))
        with self.assertRaisesRegex(DesktopProtocolError, "PAYLOAD_TOO_LARGE"):
            await self.call(body=b" " * (MAX_REQUEST_BYTES + 1))
        with self.assertRaisesRegex(DesktopProtocolError, "INVALID_REQUEST"):
            await self.call(body=bytearray(b"{}"))
        self.assertEqual(self.service.calls, [])
        body = json.dumps(self.cases["pauseRun"]["body"]).encode()
        await self.call(body=body + b" " * (MAX_REQUEST_BYTES - len(body)))
        self.assertEqual(len(self.service.calls), 1)

    async def test_original_frozen_status_is_not_recomputed(self):
        paused = deepcopy(self.cases["pauseRun"]["response"])
        paused["run"]["pause_status"] = "paused"
        self.service.result = (200, paused)
        self.assertEqual((await self.call("pauseRun"))[0], 200)
        terminal = deepcopy(self.cases["cancelRun"]["response"])
        terminal.update(status="cancelled", finished_at="2026-12-07T00:00:00Z", result_message_id="formal_result")
        self.service.result = (200, terminal)
        self.assertEqual(json.loads((await self.call("cancelRun"))[1]), terminal)
        self.service.result = (202, terminal)
        self.assertEqual((await self.call("cancelRun"))[0], 202)
        self.assertEqual(len(self.service.calls), 3)

    async def test_malformed_service_response_is_storage_failure_not_client_error(self):
        for status, result in ((200, self.cases["pauseRun"]["response"]), (202, []), (202, {"secret": "FAKE_MARKER"})):
            self.service.result = (status, result)
            with self.subTest(status=status), self.assertRaisesRegex(StorageError, "CONTROL_RESPONSE_INVALID") as caught:
                await self.call()
            self.assertNotIn("FAKE_MARKER", str(caught.exception))
            response_status, encoded = controls_error(caught.exception)
            self.assertEqual((response_status, json.loads(encoded)["error"]["code"]), (503, "SERVICE_UNAVAILABLE"))

    async def test_adapter_waits_for_service_and_does_not_manufacture_acceptance(self):
        self.service.entered, self.service.release = asyncio.Event(), asyncio.Event()
        pending = asyncio.create_task(self.call())
        try:
            await asyncio.wait_for(self.service.entered.wait(), 1)
            self.assertFalse(pending.done())
            self.assertEqual(len(self.service.calls), 1)
        finally:
            self.service.release.set()
        self.assertEqual((await asyncio.wait_for(pending, 1))[0], 202)


class DesktopControlsErrorTests(unittest.TestCase):
    def test_fixed_errors_do_not_echo_exception_text(self):
        cases = (
            (IdempotencyConflict("FAKE_MARKER"), 409, "IDEMPOTENCY_CONFLICT"),
            (StorageError("FAKE_MARKER"), 503, "SERVICE_UNAVAILABLE"),
            (sqlite3.OperationalError("FAKE_MARKER"), 503, "SERVICE_UNAVAILABLE"),
            (ArtifactError("FAKE_MARKER"), 503, "SERVICE_UNAVAILABLE"),
            (AdmissionDenied("PAUSE_GENERATION_CONFLICT"), 409, "PAUSE_GENERATION_CONFLICT"),
            (AdmissionDenied("INPUT_BACKLOG_FULL"), 429, "INPUT_BACKLOG_FULL"),
            (AdmissionDenied("INPUT_TOO_LARGE"), 413, "INPUT_TOO_LARGE"),
            (AdmissionDenied("RUN_NOT_FOUND"), 404, "RUN_NOT_FOUND"),
            (AdmissionDenied("FAKE_MARKER"), 503, "SERVICE_UNAVAILABLE"),
            (DesktopProtocolError("AUTHENTICATION_REQUIRED"), 401, "AUTHENTICATION_REQUIRED"),
            (DesktopProtocolError("SERVICE_UNAVAILABLE"), 503, "SERVICE_UNAVAILABLE"),
            (ValueError("FAKE_MARKER"), 422, "INVALID_REQUEST"),
            (RuntimeError("FAKE_MARKER"), 500, "INTERNAL_ERROR"),
        )
        for error, expected_status, expected_code in cases:
            with self.subTest(error=type(error).__name__):
                status, encoded = controls_error(error)
                self.assertEqual(status, expected_status)
                self.assertNotIn(b"FAKE_MARKER", encoded)
                value = json.loads(encoded)
                self.assertEqual(value["error"], {"code": expected_code, "message": expected_code,
                                                "retryable": status in (409, 429, 503), "details": {}})
                validate_http_response("cancelRun", status, value, version=2)


if __name__ == "__main__":
    unittest.main()
