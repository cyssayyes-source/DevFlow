"""Authenticated real loopback exchange; no renderer secret or generic command path."""

import asyncio
import json
import os
import threading
import unittest
from unittest.mock import patch

from contracts.desktop_generation_v1 import generation_from_json
from contracts.desktop_v1 import desktop_to_json
from devflow.api.generation import CAPABILITY, GenerationApi
from devflow.api.server import DesktopHttpServer, _Request
from devflow.application.common.errors import AdmissionDenied
from tests.api.test_desktop import HEADER, TOKEN, startup
from tests.integration.test_generation import GenerationFixture


@unittest.skipUnless(os.name == "nt", "Uses original native execution composition and authenticated socket")
class GenerationHttpTests(GenerationFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await self.setup_generation()
        self.api = GenerationApi(self.session, self.service)
        self.server = await DesktopHttpServer(self.session, generation=self.api).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[CAPABILITY])),
                                    host=self.server.host, port=self.server.port)

    async def socket(self, path, body, *, authenticated=True, headers=(), method="POST"):
        payload = body if type(body) is bytes else json.dumps(body).encode()
        lines = [f"{method} {path} HTTP/1.1", f"Host: {self.server.host}:{self.server.port}",
                 "Content-Type: application/json", f"Content-Length: {len(payload)}"]
        if authenticated:
            lines.append("Authorization: " + HEADER)
        lines.extend(headers)
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + payload)
        await writer.drain()
        return reader, writer

    async def exchange(self, operation, body, **kwargs):
        reader, writer = await self.socket("/desktop-generation/v1/" + operation, body, **kwargs)
        try:
            response = await asyncio.wait_for(reader.read(), 30)
        finally:
            writer.close()
            await writer.wait_closed()
        head, data = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertNotIn(TOKEN.encode(), response)
        self.assertNotIn(self.secret_marker.encode(), response)
        return int(head.split()[1]), json.loads(data)

    async def test_socket_prepare_confirm_lost_reply_resolve_and_revoke(self):
        status, prepared = await self.exchange("prepare", self.request_body())
        self.assertEqual(status, 200, prepared)
        generation_from_json("PreparedGeneration", json.dumps(prepared).encode())
        self.assertTrue(prepared["status"]["confirmable"])
        ref = prepared["intent"]
        confirm = {"instance_id": self.session._instance_id, "intent": ref,
                   "confirmation_id": "native_confirmation", "secret": self.secret_marker}
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.intents.confirm

        def committed(*args, **kwargs):
            result = original(*args, **kwargs)
            entered.set()
            if not release.wait(20):
                raise AssertionError("Confirmation not released")
            return result

        # Isolate reply-loss handling from SDK success/cleanup, tested separately.
        with patch.object(self.intents, "confirm", side_effect=committed), patch.object(
                self.owner, "start_confirmed", side_effect=AdmissionDenied("EXECUTION_PROFILE_UNSUPPORTED")):
            reader, writer = await self.socket("/desktop-generation/v1/confirm", confirm)
            await self.eventually(entered.is_set)
            writer.close()
            await writer.wait_closed()
            code, pending = await self.exchange("resolve", {"instance_id": self.session._instance_id, "intent": ref})
            self.assertEqual((code, pending["state"], pending["worker_state"]), (200, "consumed", "running"))
            self.assertFalse(pending["confirmable"])
            release.set()
            await self.eventually(lambda: not self.owner._control_tasks)
        code, result = await self.exchange("resolve", {"instance_id": self.session._instance_id, "intent": ref})
        self.assertEqual((code, result["execution"], result["credential_state"]), (200, "failed", "installed"))
        code, refused = await self.exchange("confirm", confirm)
        self.assertEqual((code, refused["error_code"]), (409, "GENERATION_ALREADY_RECEIVED"))
        original_receipt = result["run"]
        code, revoked = await self.exchange("revoke", {"instance_id": self.session._instance_id, "intent": ref,
            "expected_run_version": original_receipt["version"], "idempotency_key": "native_revoke"})
        self.assertEqual((code, revoked["authorization"]), (200, "revoked"))
        self.assertEqual(revoked["run"], original_receipt)
        self.assertEqual(self.f.runs.get(original_receipt["id"])["status"], "cancelled")
        self.assertEqual(self.f.http_requests, [])
        self.assert_no_secret()

    def request_body(self):
        return self.__dict__["request"]

    async def test_auth_capability_instance_and_envelope_refusal_precede_mutation(self):
        before = self.f.durable()
        for body, options, expected in (
                (b'{"secret":"' + self.secret_marker.encode() + b'"', {"authenticated": False}, 401),
                (self.request_body(), {"headers": ("Origin: https://invalid.example",)}, 403),
                (self.request_body(), {"headers": ("Authorization: " + HEADER,)}, 400),
                (b"x" * 16385, {}, 413),
                (self.request_body() | {"instance_id": "foreign_connection"}, {}, 409),
                (self.request_body() | {"secret": self.secret_marker}, {}, 422)):
            with self.subTest(expected=expected):
                status, _ = await self.exchange("prepare", body, **options)
                self.assertEqual(status, expected)
                self.assertEqual(self.f.durable(), before)
        with patch.object(self.session, "_capabilities", ("run.observe", "workbench.create")):
            status, _ = await self.exchange("prepare", self.request_body())
            self.assertEqual(status, 503)
        self.assertEqual(self.f.durable(), before)
        self.assertEqual((self.owner._handles, self.f.http_requests, self.f.credential_reads), ({}, [], []))
        self.assertNotIn(self.secret_marker, repr(_Request("POST", "/", "", HEADER, self.secret_marker.encode())))
        self.assertNotIn(TOKEN, repr(_Request("POST", "/", "", HEADER, b"")))


if __name__ == "__main__":
    unittest.main()
