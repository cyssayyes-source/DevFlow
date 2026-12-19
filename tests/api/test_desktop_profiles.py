"""Real authenticated profile HTTP with durable registration and joined workers."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3
import threading
import unittest
from unittest.mock import patch

from contracts.desktop_profiles_v1 import MAX_RESPONSE_BYTES, profiles_from_json, profiles_to_json
from contracts.tests.test_desktop_profiles import envelope, record as wire_record
from contracts.desktop_v1 import desktop_to_json
from devflow.api.desktop import DesktopSession, DrainFacts
from devflow.api.profiles import CAPABILITY, DesktopProfilesApi
from devflow.api.server import DesktopHttpServer
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.tools.validation import canonical_bytes
from tests.api.test_desktop import HEADER, TOKEN, VERSIONS, startup
from tests.runtime.support import NOW, RuntimeFixture


_KINDS = {"register": "MutationResult", "resolve-register": "MutationResult", "revoke": "MutationResult",
    "resolve-revoke": "MutationResult", "get": "RecordResult", "list": "ProfilePage", "history": "ProfileHistory"}


async def read_profile_response(reader, writer, *, timeout):
    """Read a complete 413 even when the server closes with unread request bytes."""
    rejected = False
    try:
        async with asyncio.timeout(timeout):
            header = await reader.readuntil(b"\r\n\r\n")
            if not header.startswith(b"HTTP/1.1 413 "):
                return header + await reader.read()
            length, = [line.partition(b":")[2].strip() for line in header.splitlines()
                       if line.lower().startswith(b"content-length:")]
            body = await reader.readexactly(int(length))
            rejected = True
            return header + body
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionResetError:
            if not rejected:
                raise


class DesktopProfilesHttpTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.setup_runtime()
        self.manager = NativeReadCatalog(self.db, self.store)
        self.installed = self.manager.install(created_at=NOW)
        self.registry = DesktopProfileRegistry(self.db, self.health, self.lease, self.installed,
            self.manager.metadata, clock=lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))

        async def no_execution():
            return DrainFacts(True, True, True, True, True, True, True)

        self.lifecycle = DesktopLifecycle(self.db, self.health, self.lease, no_execution,
            instance_id="profiles_http_backend")
        self.lifecycle.reconcile()
        self.session = DesktopSession(self.health, self.lifecycle, versions=VERSIONS,
            capabilities=("desktop.lifecycle", CAPABILITY))
        self.api = DesktopProfilesApi(self.session, self.registry)
        self.server = await DesktopHttpServer(self.session, profiles=self.api).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[CAPABILITY])),
            host=self.server.host, port=self.server.port)
        self.instance = self.session._instance_id
        self.proposal = {"config_id": "desktop_choice", "expected_version": None, "provider_id": "openai",
            "endpoint": "https://EXAMPLE.invalid:443/v1/", "credential_ref": "desktop_secret_ref",
            "model_id": "model_one", "thinking": False, "streaming": False}

    def command(self, key="original", proposal=None):
        return {"instance_id": self.instance, "idempotency_key": key,
            "proposal": self.proposal if proposal is None else proposal}

    def dump(self):
        with self.db.snapshot() as connection:
            return tuple(connection.iterdump())

    def assert_no_execution(self):
        with self.db.snapshot() as connection:
            for table in ("runs", "workspace_claims", "model_attempts", "tool_calls", "run_creation_intents"):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual({row[0] for row in connection.execute("SELECT status FROM tool_availability")}, {"disabled"})

    async def socket(self, operation, body=None, *, method="POST", headers=(), authenticated=True):
        payload = body if type(body) is bytes else b"" if body is None else json.dumps(body).encode()
        lines = [f"{method} /desktop-profiles/v1/{operation} HTTP/1.1",
            f"Host: {self.server.host}:{self.server.port}", "Content-Type: application/json",
            f"Content-Length: {len(payload)}"]
        if authenticated:
            lines.append("Authorization: " + HEADER)
        lines.extend(headers)
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + payload)
        await writer.drain()
        return reader, writer

    async def exchange(self, operation, body=None, **kwargs):
        reader, writer = await self.socket(operation, body, **kwargs)
        response = await read_profile_response(reader, writer, timeout=10)
        head, document = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertNotIn(TOKEN.encode(), response)
        status = int(head.split()[1])
        if status == 200:
            decoded = profiles_from_json(_KINDS[operation], document)
            self.assertEqual((decoded["instance_id"], decoded["selection_mode"]), (self.instance, "registered_only"))
        else:
            decoded = json.loads(document)
        return status, decoded

    async def successful(self, operation, body):
        status, result = await self.exchange(operation, body)
        self.assertEqual(status, 200, result)
        return result

    async def test_valid_long_records_paginate_by_bytes_without_losing_current_or_history_rows(self):
        endpoint = "https://example.com/" + "x" * 2028
        template = DesktopProfileProposal(**(self.proposal | {"config_id": "z_template", "endpoint": endpoint}))
        self.registry.register(template, idempotency_key="seed_template")
        original = self.registry.get(template.config_id).profile.document()
        # Bulk immutable source fixtures retain the real registered catalog and
        # are validated as FrozenRunProfiles. Exercise actual SQLite reads/HTTP
        # pagination without repeating catalog installation a hundred times.
        with self.db.transaction() as tx:
            for config_id, versions in [("large_history", range(1, 51)),
                                       *((f"large_{index:02d}", (1,)) for index in range(49))]:
                for version in versions:
                    proposal = replace(template, config_id=config_id, expected_version=None if version == 1 else version - 1)
                    binding = proposal.binding()
                    value = deepcopy(original)
                    value["profile_id"] = "desktop_" + sha256(config_id.encode()).hexdigest()
                    value["profile_version"] = version
                    value["provider_binding"] = asdict(binding)
                    value["model_binding"]["profile"]["config_version"] = version
                    value["estimate_policy"]["profile_sha256"] = sha256(canonical_bytes(value["model_binding"]["profile"])).hexdigest()
                    profile = FrozenRunProfile(canonical_bytes(value))
                    tx.execute("INSERT INTO provider_configurations VALUES (?,?,?,?,?,?,?,?,?)",
                        (*asdict(binding).values(), NOW))
                    tx.execute("INSERT INTO provider_configuration_audit(config_id,config_version,action,occurred_at) VALUES(?,?,'registered',?)",
                        (config_id, version, NOW))
                    tx.execute("INSERT INTO desktop_profile_versions VALUES (?,?,?,?,?,?)",
                        (config_id, version, canonical_bytes(asdict(proposal)).decode(), profile.content.decode(), profile.sha256, NOW))
                tx.execute("INSERT INTO provider_configuration_heads VALUES(?,?,NULL)", (config_id, version))
            tx.commit()
        before = self.dump()
        page = await self.successful("list", {"instance_id": self.instance, "after": "", "limit": 50})
        self.assertTrue(0 < len(page["items"]) < 50)
        self.assertEqual(page["next_after"], page["items"][-1]["proposal"]["config_id"])
        rest = await self.successful("list", {"instance_id": self.instance, "after": page["next_after"], "limit": 50})
        ids = [item["proposal"]["config_id"] for item in page["items"] + rest["items"]]
        self.assertEqual(ids, sorted(["large_history", "z_template", *(f"large_{i:02d}" for i in range(49))]))
        self.assertIsNone(rest["next_after"])
        query = {"instance_id": self.instance, "config_id": "large_history", "after_version": 0, "limit": 50}
        history = await self.successful("history", query)
        self.assertTrue(0 < len(history["items"]) < 50)
        rest = await self.successful("history", query | {"after_version": history["next_after_version"]})
        self.assertEqual([item["profile_version"] for item in history["items"] + rest["items"]], list(range(1, 51)))
        self.assertIsNone(rest["next_after_version"])
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_all_routes_preserve_original_receipts_and_current_history(self):
        before = self.dump()
        missing = await self.successful("resolve-register", self.command())
        self.assertEqual((missing["receipt"], missing["record"]), (None, None))
        revoke = {"instance_id": self.instance, "idempotency_key": "revoke_original",
            "config_id": self.proposal["config_id"], "expected_version": 2}
        missing = await self.successful("resolve-revoke", revoke)
        self.assertEqual((missing["receipt"], missing["record"]), (None, None))
        self.assertEqual(self.dump(), before)

        first = await self.successful("register", self.command())
        self.assertEqual(first["record"]["proposal"]["endpoint"], "https://example.invalid/v1")
        self.assertEqual((first["record"]["status"], first["record"]["profile_version"]), ("current", 1))
        self.assertEqual(first["record"]["capabilities"], ["workspace_read"])
        self.assertEqual(first["record"]["policy"], {"policy_id": "desktop-readonly-v2", "version": 1,
            "max_output_tokens": 4096, "timeout_seconds": 60, "max_tool_calls": 4})
        self.assertEqual(first["record"]["model_profile"]["adapter_version"], "langchain_models_v1")
        self.assertNotIn("instructions", json.dumps(first))
        original_document = self.dump()
        equivalent = self.command(proposal=self.proposal | {"endpoint": "https://example.invalid/v1"})
        self.assertEqual(await self.successful("register", equivalent), first)
        self.assertEqual(await self.successful("resolve-register", equivalent), first)
        self.assertEqual(self.dump(), original_document)

        replacement = self.command("second", self.proposal | {"expected_version": 1, "model_id": "model_two", "streaming": True})
        second = await self.successful("register", replacement)
        self.assertNotEqual(second["record"]["profile_sha256"], first["record"]["profile_sha256"])
        revoked = await self.successful("revoke", revoke)
        self.assertEqual(revoked["record"]["status"], "revoked")
        self.assertIsNotNone(revoked["record"]["revoked_at"])
        after = self.dump()
        historical = await self.successful("resolve-register", self.command())
        self.assertEqual(historical["receipt"], first["receipt"])
        self.assertEqual(historical["record"]["status"], "historical")
        self.assertEqual(await self.successful("resolve-revoke", revoke), revoked)
        self.assertEqual(await self.successful("revoke", revoke), revoked)
        current = await self.successful("get", {"instance_id": self.instance, "config_id": self.proposal["config_id"], "version": None})
        self.assertEqual(current["record"], revoked["record"])
        original = await self.successful("get", {"instance_id": self.instance, "config_id": self.proposal["config_id"], "version": 1})
        self.assertEqual(original["record"], historical["record"])
        history = {"instance_id": self.instance, "config_id": self.proposal["config_id"], "after_version": 0, "limit": 1}
        page = await self.successful("history", history)
        self.assertEqual((page["items"], page["next_after_version"]), ([historical["record"]], 1))
        page = await self.successful("history", history | {"after_version": 1})
        self.assertEqual((page["items"], page["next_after_version"]), ([revoked["record"]], 2))
        page = await self.successful("history", history | {"after_version": 2})
        self.assertEqual((page["items"], page["next_after_version"]), ([], None))
        listed = await self.successful("list", {"instance_id": self.instance, "after": "", "limit": 50})
        self.assertEqual((listed["items"], listed["next_after"]), ([revoked["record"]], None))
        self.assertEqual(self.dump(), after)
        self.assert_no_execution()

    async def test_valid_original_preset_remains_readable_without_new_preset_activation(self):
        await self.successful("register", self.command())
        original = self.registry.get(self.proposal["config_id"]).profile.document()
        original["timeout_seconds"] = 59
        profile = FrozenRunProfile(canonical_bytes(original))
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_desktop_profile_version")
            tx.execute("UPDATE desktop_profile_versions SET profile_document=?,profile_hash=? WHERE config_id=?",
                (profile.content.decode(), profile.sha256, self.proposal["config_id"]))
            tx.commit()
        before = self.dump()
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_PRESET_CHANGED"):
            self.registry.snapshot()
        fetched = await self.successful("get", {"instance_id": self.instance,
            "config_id": self.proposal["config_id"], "version": 1})
        listed = await self.successful("list", {"instance_id": self.instance, "after": "", "limit": 50})
        history = await self.successful("history", {"instance_id": self.instance,
            "config_id": self.proposal["config_id"], "after_version": 0, "limit": 50})
        self.assertEqual(fetched["record"]["policy"]["timeout_seconds"], 59)
        self.assertEqual(fetched["record"]["profile_sha256"], profile.sha256)
        self.assertEqual(listed["items"], [fetched["record"]])
        self.assertEqual(history["items"], [fetched["record"]])
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        replacement = await self.successful("register", self.command("current_preset",
            self.proposal | {"expected_version": 1}))
        self.assertEqual(replacement["record"]["policy"]["timeout_seconds"], 60)
        self.assertEqual(len(self.registry.snapshot().profiles), 1)
        before = self.dump()
        old = await self.successful("get", {"instance_id": self.instance,
            "config_id": self.proposal["config_id"], "version": 1})
        self.assertEqual(old["record"], fetched["record"] | {"status": "historical"})
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_no_execution()

    async def test_list_keyset_pages_are_ordered_and_include_revoked_heads(self):
        for name, provider in (("z_choice", "openai"), ("a_choice", "deepseek"), ("m_choice", "openai")):
            await self.successful("register", self.command(name, self.proposal | {"config_id": name,
                "provider_id": provider, "thinking": provider == "deepseek"}))
        await self.successful("revoke", {"instance_id": self.instance, "config_id": "m_choice",
            "expected_version": 1, "idempotency_key": "revoke_middle"})
        before = self.dump()
        first = await self.successful("list", {"instance_id": self.instance, "after": "", "limit": 2})
        self.assertEqual([item["proposal"]["config_id"] for item in first["items"]], ["a_choice", "m_choice"])
        self.assertEqual([item["status"] for item in first["items"]], ["current", "revoked"])
        second = await self.successful("list", {"instance_id": self.instance, "after": first["next_after"], "limit": 2})
        self.assertEqual([item["proposal"]["config_id"] for item in second["items"]], ["z_choice"])
        self.assertIsNone(second["next_after"])
        missing = await self.successful("get", {"instance_id": self.instance, "config_id": "absent", "version": None})
        self.assertIsNone(missing["record"])
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()

    async def test_auth_instance_capability_and_closed_wire_fail_before_mutation(self):
        before = self.dump()
        for body, options, expected in (
                (b'{"private":"invalid', {"authenticated": False}, 401),
                (self.command(), {"headers": ("Origin: null",)}, 403),
                (self.command(), {"headers": ("Authorization: " + HEADER,)}, 400),
                (b"x" * 16385, {}, 413),
                (self.command() | {"instance_id": "foreign_backend"}, {}, 409),
                (self.command() | {"secret": "forbidden_value"}, {}, 422),
                (self.command(proposal=self.proposal | {"credential_env": "FORBIDDEN_ENV"}), {}, 422),
                (self.command(proposal=self.proposal | {"graph_version": "override"}), {}, 422),
                (self.command(proposal=self.proposal | {"expected_version": True}), {}, 422),
                (self.command(proposal=self.proposal | {"expected_version": 1.0}), {}, 422),
                (self.command(proposal=self.proposal | {"thinking": True}), {}, 422),
                (b'{"instance_id":"x","instance_id":"y"}', {}, 422),
                (b'"\xff"', {}, 422)):
            with self.subTest(body=body, expected=expected):
                status, result = await self.exchange("register", body, **options)
                self.assertEqual(status, expected, result)
                self.assertNotIn("forbidden_value", json.dumps(result))
                self.assertEqual(self.dump(), before)
        for operation, body, options, expected in (
                ("register", None, {"method": "GET"}, 405),
                ("unknown", self.command(), {}, 404),
                ("register?alias=yes", self.command(), {}, 422),
                ("register", self.command(), {"headers": ("Last-Event-ID: alias",)}, 422),
                ("list", {"instance_id": self.instance, "after": "", "limit": 51}, {}, 422),
                ("history", {"instance_id": self.instance, "config_id": "absent", "after_version": False, "limit": 1}, {}, 422)):
            with self.subTest(operation=operation):
                status, result = await self.exchange(operation, body, **options)
                self.assertEqual(status, expected, result)
        with patch.object(self.session, "_capabilities", ("desktop.lifecycle",)):
            self.assertEqual((await self.exchange("register", self.command()))[0], 503)
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()

    async def test_conflicts_and_maintenance_allow_only_exact_receipt_resolution(self):
        first = await self.successful("register", self.command())
        before = self.dump()
        for operation, body, code in (
                ("register", self.command(proposal=self.proposal | {"model_id": "changed"}), "DESKTOP_PROFILE_REQUEST_CONFLICT"),
                ("resolve-register", self.command(proposal=self.proposal | {"model_id": "changed"}), "DESKTOP_PROFILE_REQUEST_CONFLICT"),
                ("register", self.command("new_key"), "DESKTOP_PROFILE_VERSION_CONFLICT"),
                ("register", self.command("foreign", self.proposal | {"config_id": "provider", "expected_version": 1}), "DESKTOP_PROFILE_NOT_MANAGED"),
                ("revoke", {"instance_id": self.instance, "idempotency_key": "stale_revoke",
                    "config_id": self.proposal["config_id"], "expected_version": 2}, "DESKTOP_PROFILE_VERSION_CONFLICT")):
            with self.subTest(operation=operation, code=code):
                status, result = await self.exchange(operation, body)
                self.assertEqual((status, result["error_code"]), (409, code))
                self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.health.hold("test_maintenance")
        self.assertEqual((await self.exchange("register", self.command()))[0], 503)
        self.assertEqual(await self.successful("resolve-register", self.command()), first)
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()

    async def test_actual_source_sql_failure_faults_health_without_disclosing_details(self):
        await self.successful("register", self.command())
        before = self.dump()
        revision = self.health.snapshot().revision
        original = self.db._connect

        def connect(*, readonly=False):
            connection = original(readonly=readonly)
            if readonly:
                connection.set_authorizer(lambda action, table, _column, _database, _trigger:
                    sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and table == "desktop_profile_versions"
                    else sqlite3.SQLITE_OK)
            return connection

        with patch.object(self.db, "_connect", connect):
            status, result = await self.exchange("list", {"instance_id": self.instance, "after": "", "limit": 1})
        self.assertEqual((status, result), (503, {"error_code": "SERVICE_UNAVAILABLE"}))
        self.assertEqual((self.health.snapshot().status, self.health.snapshot().revision), ("storage_fault", revision + 1))
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()

    async def test_cancelled_http_handler_and_server_close_join_original_committed_worker(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = self.registry.register
        calls = []

        def register(*args, **kwargs):
            receipt = original(*args, **kwargs)
            calls.append(receipt)
            entered.set()
            try:
                if not release.wait(10):
                    raise AssertionError("Original profile worker was not released")
                return receipt
            finally:
                finished.set()

        closing = None
        with patch.object(self.registry, "register", register):
            reader, writer = await self.socket("register", self.command())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                self.assertEqual(len(self.server._connections), 1)
                handler = next(iter(self.server._connections))
                for _ in range(3):
                    handler.cancel()
                    await asyncio.sleep(0)
                self.assertFalse(handler.done())
                self.assertFalse(finished.is_set())
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.health.lifecycle.hold_ingress():
                        self.fail("The actual profile worker is still active")
                resolved = await self.successful("resolve-register", self.command())
                self.assertEqual(resolved["receipt"]["idempotency_key"], "original")
                closing = asyncio.create_task(self.server.close())
                async with asyncio.timeout(5):
                    while not self.server._closing:
                        await asyncio.sleep(0)
                self.assertFalse(closing.done())
                self.assertFalse(handler.done())
                with self.assertRaises(InstanceAlreadyRunning):
                    with DataDirectoryLease(self.root):
                        self.fail("Original registry still owns its data directory")
                release.set()
                await asyncio.wait_for(asyncio.shield(closing), 5)
                self.assertTrue(handler.cancelled())
                self.assertTrue(finished.is_set())
            finally:
                release.set()
                writer.close()
                await writer.wait_closed()
                if closing is not None:
                    await asyncio.wait_for(asyncio.shield(closing), 5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.registry.resolve_register(DesktopProfileProposal(**self.proposal), idempotency_key="original"), calls[0])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM desktop_profile_versions").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts WHERE scope='desktop_profile:register'").fetchone()[0], 1)
        with self.health.lifecycle.hold_ingress() as proof:
            proof.require_held()
        self.assert_no_execution()


class ProfilePageBoundaryTests(unittest.TestCase):
    def test_terminal_null_cursor_is_counted_before_accepting_last_record(self):
        items = [wire_record(version=index + 1, status="historical") for index in range(49)]
        for item in items:
            item["proposal"]["endpoint"] = item["provider_binding"]["endpoint"] = (
                "https://example.com/" + "x" * 1981)
            item["proposal"]["model_id"] = item["model_profile"]["model_id"] = "m"
        common = envelope()
        original = common | {"config_id": "config_one", "items": items, "next_after_version": 49}
        remaining = (MAX_RESPONSE_BYTES - len(profiles_to_json("ProfileHistory", original))) // 2
        for item in items:
            extra = min(remaining, 255)
            item["proposal"]["model_id"] = item["model_profile"]["model_id"] = "m" * (1 + extra)
            remaining -= extra
        self.assertEqual(remaining, 0)
        self.assertEqual(len(profiles_to_json("ProfileHistory", original)), MAX_RESPONSE_BYTES - 1)

        api = object.__new__(DesktopProfilesApi)
        with patch.object(api, "_record", side_effect=lambda item: item):
            first = api._page(tuple(items), {"config_id": "config_one", "limit": 50}, common, history=True)
            self.assertEqual(first["next_after_version"], 48)
            self.assertEqual(first["items"], items[:48])
            self.assertLessEqual(len(profiles_to_json("ProfileHistory", common | first)), MAX_RESPONSE_BYTES)
            last = api._page(tuple(items[48:]), {"config_id": "config_one", "limit": 50}, common, history=True)
            self.assertEqual(last["items"], items[48:])
            self.assertIsNone(last["next_after_version"])
            self.assertEqual(profiles_from_json("ProfileHistory", profiles_to_json("ProfileHistory", common | last)),
                             common | last)


if __name__ == "__main__":
    unittest.main()
