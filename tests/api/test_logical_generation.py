"""Logical generation uses original intents, credentials, owner and real sockets."""

import asyncio
from hashlib import sha256
import json
import os
import threading
import unittest
from unittest.mock import patch

from contracts import desktop_generation_v2 as codec
from contracts import desktop_generation_v3 as automatic
from contracts.desktop_v1 import desktop_to_json
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.api.desktop import DesktopSession, DrainFacts
from devflow.api.generation import CAPABILITY, LOGICAL_CAPABILITY, GenerationApi
from devflow.api.server import DesktopHttpServer
from devflow.conversations.messages import MessageRepository
from tests.support.conversations import conversation_service
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.runtime.generation import GenerationService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import SecretValue
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.runtime.run_credentials import RunCredentialStore
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.application.runs.history import ACTIVE_SELECTION, HISTORY_V2, SHADOW_SELECTION
from tests.api.test_desktop import HEADER, TOKEN, VERSIONS, startup
from tests.integration import test_logical_execution_owner as support


class _Fixture:
    def __init__(self, case):
        self.case = case

    def __getattr__(self, name):
        value = getattr(support.LogicalExecutionOwnerTests, name, None)
        return value.__get__(self, type(self)) if callable(value) else (
            value if value is not None else getattr(self.case, name))


@unittest.skipUnless(os.name == "nt", "Original Windows owner and actual authenticated loopback")
class LogicalGenerationHttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = _Fixture(self)
        await self.f.asyncSetUp()
        f = self.f
        f.hold_close = True
        session = conversation_service(f.db).create_session(workspace_id=f.run["workspace_id"], title="Logical send")
        self.intents = RunCreationIntentService(f.runs, TrustedRunProfiles((f.profiled,)), f.backend)
        self.credentials = RunCredentialStore(f.scheduler, self.intents,
            configurations=SqliteProviderConfigurations(f.scheduler.database))
        self.owner = f.build(secret_reader=None, credential_store=self.credentials)
        self.shutdown = ExecutionShutdown(self.owner)

        async def stop_local():
            self.assertTrue(await self.owner.stop_and_drain())
            return DrainFacts(True, True, True, True, True, True, True)

        lifecycle = DesktopLifecycle(f.db, f.health, f.lease, stop_local,
            instance_id=f.backend.instance_id, execution=self.shutdown)
        lifecycle.reconcile()
        self.session = DesktopSession(f.health, lifecycle, versions=VERSIONS, capabilities=(LOGICAL_CAPABILITY, automatic.CONTRACT_VERSION))
        self.service = GenerationService(self.owner, self.intents, self.shutdown,
            instance_id=self.session._instance_id, contract_version=codec.CONTRACT_VERSION)
        self.server = await DesktopHttpServer(self.session, generation=GenerationApi(self.session, self.service)).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[LOGICAL_CAPABILITY])),
            host=self.server.host, port=self.server.port)
        self.request = {"contract_version": codec.CONTRACT_VERSION, "instance_id": self.session._instance_id,
            "session_id": session["id"], "idempotency_key": "logical-send", "confirmation_scope": "original_document",
            "request": f.creation}
        self.secret_marker = "logical-generation-private-test-marker"

    async def eventually(self, predicate):
        async with asyncio.timeout(30):
            while not predicate():
                await asyncio.sleep(0.01)

    async def socket(self, path, value, *, authenticated=True):
        body = value if type(value) is bytes else json.dumps(value).encode()
        headers = [f"POST {path} HTTP/1.1", f"Host: {self.server.host}:{self.server.port}",
            "Content-Type: application/json", f"Content-Length: {len(body)}"]
        if authenticated:
            headers.append("Authorization: " + HEADER)
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        writer.write(("\r\n".join(headers) + "\r\n\r\n").encode() + body)
        await writer.drain()
        return reader, writer

    async def exchange(self, operation, value, *, version=2, **kwargs):
        reader, writer = await self.socket(f"/desktop-generation/v{version}/{operation}", value, **kwargs)
        try:
            response = await asyncio.wait_for(reader.read(), 30)
        finally:
            writer.close()
            await writer.wait_closed()
        head, body = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertNotIn(self.secret_marker.encode(), response)
        self.assertNotIn(TOKEN.encode(), response)
        return int(head.split()[1]), json.loads(body)

    def assert_no_secret(self):
        for marker in (self.secret_marker.encode(), sha256(self.secret_marker.encode()).hexdigest().encode()):
            self.assertNotIn(marker, str(self.f.durable()).encode())
            for path in (self.f.root / "artifacts").rglob("*"):
                if path.is_file():
                    self.assertNotIn(marker, path.read_bytes())

    async def test_protocol_capability_auth_and_limits_refuse_before_any_mutation(self):
        before = self.f.durable()
        with self.assertRaisesRegex(ValueError, "protocol must match"):
            GenerationService(self.owner, self.intents, self.shutdown, instance_id=self.session._instance_id)
        bad_mode = dict(self.request)
        bad_mode.pop("contract_version")
        for value, authenticated, expected in ((bad_mode, True, 422),
                (self.request | {"instance_id": "foreign"}, True, 409),
                (b'{"secret":"' + self.secret_marker.encode(), False, 401),
                (b"x" * 16385, True, 413),
                (self.request | {"request": self.request["request"] | {"budget": {}}}, True, 422)):
            with self.subTest(expected=expected):
                code, _ = await self.exchange("prepare", value, authenticated=authenticated)
                self.assertEqual(code, expected)
                self.assertEqual(self.f.durable(), before)
        with patch.object(self.session, "_capabilities", (CAPABILITY, "run.observe")):
            code, _ = await self.exchange("prepare", self.request)
            self.assertEqual(code, 503)
        self.assertEqual(self.f.durable(), before)
        self.assertEqual((self.owner._handles, self.f.http_requests, self.f.credential_reads), ({}, [], []))
        old_session = conversation_service(self.f.db).create_session(
            workspace_id=self.f.run["workspace_id"], title="Historical intent")
        legacy = RunCreationIntentService(self.f.runs, TrustedRunProfiles((self.f.legacy_profile,)), self.f.backend)
        old_request = {key: value for key, value in self.f.creation.items()
                       if key not in {"contract_version", "execution_limits"}}
        old_request["budget"] = {"max_model_attempts": 20, "max_attempts_per_step": 2,
            "max_total_tokens": 1000000, "max_output_tokens_per_attempt": 1000,
            "max_active_seconds": 600, "deadline_seconds": 3600, "max_graph_steps": 100}
        original = legacy.prepare(old_session["id"], old_request, idempotency_key="old-intent",
            confirmation_scope="original_document")
        reference = {"instance_id": self.f.backend.instance_id, "intent_id": original.id,
            "sha256": original.sha256, "confirmation_scope": "original_document"}
        before = self.f.durable()
        for operation in ("resolve", "confirm"):
            body = {"instance_id": self.session._instance_id, "intent": reference}
            if operation == "confirm":
                body.update(confirmation_id="wrong-mode", secret=self.secret_marker)
            code, result = await self.exchange(operation, body)
            self.assertEqual((code, result["error_code"]), (409, "GENERATION_PROTOCOL_MISMATCH"))
            self.assertEqual(self.f.durable(), before)
        reader, writer = await self.socket("/desktop-generation/v1/prepare", self.request)
        try:
            response = await asyncio.wait_for(reader.read(), 10)
        finally:
            writer.close()
            await writer.wait_closed()
        self.assertEqual(int(response.split()[1]), 404)
        self.assertEqual(self.f.durable(), before)

    async def test_automatic_intent_keeps_original_selection_after_rollout_changes(self):
        request = self.f.creation | {"history_selection": "automatic.v1"}
        for index, (before, after, expected) in enumerate((
            (None, ACTIVE_SELECTION, "automatic.v1"),
            (SHADOW_SELECTION, ACTIVE_SELECTION, "automatic.v1"),
            (ACTIVE_SELECTION, None, HISTORY_V2),
        )):
            with self.subTest(policy=before):
                session = conversation_service(self.f.db).create_session(
                    workspace_id=self.f.run["workspace_id"], title=f"History {index}")
                with patch.object(self.f.runs, "_context_selection", before):
                    intent = self.intents.prepare(session["id"], request, idempotency_key=f"send-{index}",
                        confirmation_scope="scope")
                with patch.object(self.f.runs, "_context_selection", after):
                    run = self.intents.confirm(intent.id, digest=intent.sha256, confirmation_scope="scope",
                        confirmation_id=f"confirm-{index}")
                self.assertEqual(self.f.runs.configuration(run["id"]).get("context_selection"), before)
                self.assertEqual(self.f.runs.input_snapshot(run["id"])["selection_version"], expected)
                self.assertEqual(self.intents.resolve(intent.id, digest=intent.sha256, confirmation_scope="scope").run, run)

    async def test_automatic_prepare_recovers_pre_upgrade_intent_without_reselecting(self):
        original_request = self.f.creation | {"history_selection": "automatic.v1"}
        session_id = self.request["session_id"]

        def add_history(message_id):
            with self.f.db.transaction() as transaction:
                MessageRepository(self.f.db).create(transaction, {
                    "id": message_id, "session_id": session_id, "run_id": None,
                    "role": "user", "status": "final", "version": 1, "content": message_id,
                    "content_offset": len(message_id), "created_at": "2026-12-08T00:00:00Z",
                    "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                    "based_input_seq": None, "context_revision": None, "usage_class": "process",
                    "superseded_reason": None,
                })
                transaction.commit()

        add_history("frozen_history")
        original = self.intents.prepare(session_id, original_request, idempotency_key=self.request["idempotency_key"],
            confirmation_scope=self.request["confirmation_scope"])
        add_history("late_history")
        request = self.request | {"contract_version": automatic.CONTRACT_VERSION,
            "request": original_request | {"contract_version": automatic.LOGICAL_RUN_VERSION}}
        with patch.object(self.session, "_capabilities", (LOGICAL_CAPABILITY,)):
            self.assertEqual((await self.exchange("prepare", request, version=3))[0], 503)
        self.assertEqual((await self.exchange("prepare", self.request | {"request": original_request}))[0], 422)
        self.assertEqual((await self.exchange("prepare", self.request))[0], 409)
        code, prepared = await self.exchange("prepare", request, version=3)
        self.assertEqual(code, 200, prepared)
        self.assertEqual(prepared["request"], request["request"])
        self.assertEqual(prepared["intent"]["sha256"], original.sha256)
        self.assertEqual(prepared["intent"]["intent_id"], original.id)
        self.assertEqual([source["id"] for source in prepared["sources"]], ["frozen_history"])
        query = {"instance_id": self.session._instance_id, "intent": prepared["intent"]}
        with patch.object(self.owner, "start_confirmed", side_effect=AdmissionDenied("EXECUTION_PROFILE_UNSUPPORTED")):
            code, result = await self.exchange("confirm", query | {
                "confirmation_id": "logical-confirmation", "secret": self.secret_marker})
        self.assertEqual((code, result["state"]), (200, "consumed"))
        self.assertEqual((await self.exchange("resolve", query))[1]["run"], result["run"])
        self.assertEqual((await self.exchange("prepare", request, version=3))[1]["intent"], prepared["intent"])
        snapshot = self.f.runs.input_snapshot(result["run"]["id"])
        self.assertEqual([source["id"] for source in snapshot["source_messages"]], ["frozen_history"])
        self.assertEqual(snapshot["selection_version"], "automatic.v1")

    async def test_committed_reply_loss_keeps_original_logical_receipt_and_revoke(self):
        code, prepared = await self.exchange("prepare", self.request)
        self.assertEqual(code, 200, prepared)
        codec.validate_generation("PreparedGeneration", prepared)
        self.assertEqual(prepared["request"], self.f.creation)
        self.assertNotEqual(prepared["instance_id"], prepared["intent"]["instance_id"])
        before = self.f.durable()
        _, again = await self.exchange("prepare", self.request)
        self.assertEqual(again["intent"], prepared["intent"])
        self.assertEqual(self.f.durable(), before)
        changed = self.request | {"request": self.f.creation | {
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 3}}}
        self.assertEqual((await self.exchange("prepare", changed))[0], 409)
        ref = prepared["intent"]
        confirmation = {"instance_id": self.session._instance_id, "intent": ref,
            "confirmation_id": "logical-confirmation", "secret": self.secret_marker}
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.intents.confirm

        def committed(*args, **kwargs):
            result = original(*args, **kwargs)
            entered.set()
            if not release.wait(20):
                raise AssertionError("Original worker not released")
            return result

        with patch.object(self.intents, "confirm", side_effect=committed), patch.object(self.owner,
                "start_confirmed", side_effect=AdmissionDenied("EXECUTION_PROFILE_UNSUPPORTED")):
            _, writer = await self.socket("/desktop-generation/v2/confirm", confirmation)
            await self.eventually(entered.is_set)
            writer.close()
            await writer.wait_closed()
            query = {"instance_id": self.session._instance_id, "intent": ref}
            code, pending = await self.exchange("resolve", query)
            self.assertEqual((code, pending["state"], pending["worker_state"]), (200, "consumed", "running"))
            release.set()
            await self.eventually(lambda: not self.owner._control_tasks)
        _, result = await self.exchange("resolve", query)
        self.assertEqual((result["execution"], result["credential_state"]), ("failed", "installed"))
        self.assertEqual((await self.exchange("confirm", confirmation))[0], 409)
        receipt = result["run"]
        config = self.f.runs.configuration(receipt["id"])
        self.assertEqual(config["execution_limits"], {"mode": "loop_only.v1", "max_loops": 2})
        self.assertNotIn("budget", config)
        self.assertIsNone(config["deadline_at"])
        replacement = GenerationService(self.owner, self.intents, self.shutdown,
            instance_id="new_connection", contract_version=codec.CONTRACT_VERSION)
        self.assertEqual(replacement.resolve(ref)["run"], receipt)
        lost_memory = RunCredentialStore(self.f.scheduler, self.intents,
            configurations=SqliteProviderConfigurations(self.f.scheduler.database))
        self.assertEqual(lost_memory.state(receipt["id"]), "unavailable")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_UNAVAILABLE"):
            lost_memory.require_available(receipt["id"])
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_ALREADY_INSTALLED"):
            lost_memory.install(ref["intent_id"], digest=ref["sha256"],
                confirmation_scope=ref["confirmation_scope"], confirmation_id="logical-confirmation",
                secret=SecretValue("not-reinstalled"))
        self.assertEqual(lost_memory._entries, {})
        code, revoked = await self.exchange("revoke", query | {
            "expected_run_version": receipt["version"], "idempotency_key": "withdraw-logical"})
        self.assertEqual((code, revoked["authorization"], revoked["run"]), (200, "revoked", receipt))
        self.assertEqual(self.f.runs.get(receipt["id"])["status"], "cancelled")
        self.assertEqual((self.f.http_requests, self.f.credential_reads, self.owner._handles), ([], [], {}))
        self.assert_no_secret()

    async def test_socket_send_starts_original_attempt_owner_and_shutdown_joins_secret_cleanup(self):
        code, prepared = await self.exchange("prepare", self.request)
        self.assertEqual(code, 200, prepared)
        ref = prepared["intent"]
        code, result = await self.exchange("confirm", {"instance_id": self.session._instance_id,
            "intent": ref, "confirmation_id": "logical-confirmation", "secret": self.secret_marker})
        self.assertEqual((code, result["state"], result["execution"]), (200, "consumed", "started"))
        self.f.run = result["run"]
        await asyncio.wait_for(self.f.entered.wait(), 90)
        self.assertEqual(self.f.http_requests[0].headers["authorization"], "Bearer " + self.secret_marker)
        self.assertEqual(self.f.credential_reads, [])
        self.assertFalse(await self.shutdown.stop("logical-exit", timeout=0.02))
        await asyncio.wait_for(self.f.transports[0].closing.wait(), 10)
        self.assertEqual(self.credentials.state(self.f.run["id"]), "blocked")
        self.assertEqual(len(self.f.rows("workspace_claims")), 1)
        self.assertIn(self.f.run["id"], self.credentials._entries)
        self.f.transports[0].release_close.set()
        self.assertTrue(await asyncio.wait_for(self.shutdown.finish("logical-exit"), 45))
        self.assertEqual(self.f.runs.get(self.f.run["id"])["status"], "cancelled")
        self.assertEqual(self.credentials.state(self.f.run["id"]), "unavailable")
        self.assertEqual((self.credentials._entries, self.f.rows("workspace_claims")), ({}, []))
        self.assertEqual((len(self.f.http_requests), self.f.transports[0].close_count), (1, 1))
        self.assertEqual(self.f.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual(self.service.resolve(ref)["run"], result["run"])
        self.assert_no_secret()


if __name__ == "__main__":
    unittest.main()
