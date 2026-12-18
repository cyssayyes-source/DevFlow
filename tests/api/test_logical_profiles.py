"""Authenticated logical configuration uses original receipts and bounded pages."""

import asyncio
from datetime import datetime, timezone
import json
import unittest
from unittest.mock import patch

from contracts import desktop_profiles_v2 as wire
from contracts.desktop_v1 import desktop_to_json
from contracts.tests.test_desktop_profiles_v2 import envelope, record
from devflow.api.desktop import DesktopSession, DrainFacts
from devflow.api.profiles import CAPABILITY, LOGICAL_CAPABILITY, DesktopProfilesApi, profiles_error
from devflow.api.server import DesktopHttpServer
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from tests.api import test_desktop_profiles as original
from tests.api.test_desktop import HEADER, TOKEN, VERSIONS, startup
from tests.runtime.support import NOW, RuntimeFixture


class LogicalProfilesHttpTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.setup_runtime()
        self.manager = NativeReadCatalog(self.db, self.store)
        self.installed = self.manager.install(created_at=NOW)
        self.registry = DesktopProfileRegistry(self.db, self.health, self.lease, self.installed,
            self.manager.metadata, logical=True, clock=lambda: datetime(2026, 12, 7, tzinfo=timezone.utc))
        self.legacy = DesktopProfileRegistry(self.db, self.health, self.lease, self.installed, self.manager.metadata)

        async def no_execution():
            return DrainFacts(True, True, True, True, True, True, True)

        self.lifecycle = DesktopLifecycle(self.db, self.health, self.lease, no_execution,
            instance_id="logical_profiles_backend")
        self.lifecycle.reconcile()
        self.session = DesktopSession(self.health, self.lifecycle, versions=VERSIONS,
            capabilities=("desktop.lifecycle", LOGICAL_CAPABILITY, CAPABILITY))
        self.api = DesktopProfilesApi(self.session, self.registry, contract_version=LOGICAL_CAPABILITY)
        self.server = await DesktopHttpServer(self.session, profiles=self.api).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[LOGICAL_CAPABILITY])),
            host=self.server.host, port=self.server.port)
        self.instance = self.session._instance_id
        self.proposal = {"config_id": "desktop_choice", "expected_version": None, "provider_id": "openai",
            "endpoint": "https://EXAMPLE.invalid:443/v1/", "credential_ref": "desktop_secret_ref",
            "model_id": "model_one", "thinking": False, "streaming": True}

    command = original.DesktopProfilesHttpTests.command
    dump = original.DesktopProfilesHttpTests.dump
    assert_no_execution = original.DesktopProfilesHttpTests.assert_no_execution

    async def socket(self, operation, body=None, *, method="POST", headers=(), authenticated=True, version=2):
        payload = body if type(body) is bytes else b"" if body is None else json.dumps(body).encode()
        lines = [f"{method} /desktop-profiles/v{version}/{operation} HTTP/1.1",
            f"Host: {self.server.host}:{self.server.port}", "Content-Type: application/json", f"Content-Length: {len(payload)}"]
        if authenticated:
            lines.append("Authorization: " + HEADER)
        lines.extend(headers)
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + payload)
        await writer.drain()
        return reader, writer

    async def exchange(self, operation, body=None, **kwargs):
        reader, writer = await self.socket(operation, body, **kwargs)
        try:
            response = await asyncio.wait_for(reader.read(), 10)
        finally:
            writer.close()
            await writer.wait_closed()
        head, document = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertNotIn(TOKEN.encode(), response)
        status = int(head.split()[1])
        if status == 200:
            decoded = wire.profiles_from_json(original._KINDS[operation], document)
            self.assertEqual((decoded["instance_id"], decoded["selection_mode"], decoded["registration_mode"],
                decoded["contract_version"]), (self.instance, "registered_only", "loop_only.v1", LOGICAL_CAPABILITY))
        else:
            decoded = json.loads(document)
        return status, decoded

    successful = original.DesktopProfilesHttpTests.successful

    async def test_original_key_replay_cas_mixed_history_and_old_api_refusal(self):
        proposal = DesktopProfileProposal(**self.proposal)
        old_receipt = self.legacy.register(proposal, idempotency_key="original")
        old_profile = self.legacy.get(proposal.config_id).profile
        before = self.dump()
        replay = await self.successful("register", self.command())
        self.assertEqual(replay["receipt"]["profile_sha256"], old_receipt.profile_sha256)
        self.assertEqual(replay["record"]["limits_mode"], "budget.v1")
        self.assertEqual(self.registry.snapshot().profiles, ())
        self.assertEqual(self.dump(), before)

        updated = await self.successful("register", self.command("upgrade", self.proposal | {"expected_version": 1}))
        self.assertEqual((updated["record"]["limits_mode"], updated["record"]["profile_version"]), ("loop_only.v1", 2))
        self.assertEqual(updated["record"]["model_profile"]["adapter_version"], "langchain_attempt_v1")
        self.assertEqual(updated["record"]["policy"], {"policy_id": "desktop-readonly-logical-v1", "version": 1,
            "max_output_tokens": 4096, "timeout_seconds": 60, "max_tool_calls": 4})
        current = self.registry.get(proposal.config_id).profile
        self.assertEqual(self.registry.snapshot().profiles, (current,))
        self.assertEqual(self.legacy.get(proposal.config_id, version=1).profile.content, old_profile.content)

        history_query = {"instance_id": self.instance, "config_id": proposal.config_id, "after_version": 0, "limit": 1}
        first = await self.successful("history", history_query)
        second = await self.successful("history", history_query | {"after_version": first["next_after_version"]})
        last = await self.successful("history", history_query | {"after_version": second["next_after_version"]})
        self.assertEqual([x["limits_mode"] for x in first["items"] + second["items"]], ["budget.v1", "loop_only.v1"])
        self.assertEqual((last["items"], last["next_after_version"]), ([], None))
        before = self.dump()
        old_api = DesktopProfilesApi(self.session, self.legacy)
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_PROTOCOL_MISMATCH") as raised:
            old_api._record(self.registry.get(proposal.config_id))
        self.assertEqual(profiles_error(raised.exception)[0], 409)
        resolved = await self.successful("resolve-register", self.command())
        self.assertEqual(resolved["record"]["status"], "historical")
        self.assertEqual(resolved["receipt"], replay["receipt"])
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_no_execution()

    async def test_explicit_protocol_capability_and_closed_requests_precede_mutation(self):
        for registry, contract in ((self.legacy, LOGICAL_CAPABILITY), (self.registry, CAPABILITY), (self.registry, "unknown")):
            with self.assertRaises(ValueError):
                DesktopProfilesApi(self.session, registry, contract_version=contract)
        before = self.dump()
        cases = [(self.command(), {"authenticated": False}, 401), (self.command(), {"version": 1}, 404),
            (b"", {"method": "GET"}, 405), (self.command() | {"instance_id": "old_instance"}, {}, 409),
            (self.command() | {"secret": "FORBIDDEN"}, {}, 422),
            (self.command(proposal=self.proposal | {"budget": {}}), {}, 422),
            (b" " * 16385, {}, 413), (b'{"instance_id":"x","instance_id":"y"}', {}, 422)]
        for body, options, expected in cases:
            with self.subTest(options=options, expected=expected):
                status, result = await self.exchange("register", body, **options)
                self.assertEqual(status, expected, result)
                self.assertNotIn("FORBIDDEN", json.dumps(result))
        original_caps = self.session._capabilities
        try:
            self.session._capabilities = ("desktop.lifecycle", CAPABILITY, "desktop-generation.v2", "run.observe")
            status, result = await self.exchange("register", self.command())
            self.assertEqual(status, 503, result)
        finally:
            self.session._capabilities = original_caps
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()

    async def test_revoke_and_resolve_preserve_original_logical_receipt_after_restart(self):
        result = await self.successful("register", self.command())
        command = {"instance_id": self.instance, "config_id": self.proposal["config_id"],
            "expected_version": 1, "idempotency_key": "revoke"}
        revoked = await self.successful("revoke", command)
        self.assertEqual(revoked["record"]["status"], "revoked")
        self.assertEqual(revoked["record"]["profile_sha256"], result["record"]["profile_sha256"])
        before = self.dump()
        self.server._profiles = DesktopProfilesApi(self.session, DesktopProfileRegistry(self.db, self.health,
            self.lease, self.installed, self.manager.metadata, logical=True), contract_version=LOGICAL_CAPABILITY)
        self.assertEqual(await self.successful("resolve-revoke", command), revoked)
        self.assertEqual(await self.successful("revoke", command), revoked)
        registered = await self.successful("resolve-register", self.command())
        self.assertEqual(registered["receipt"], result["receipt"])
        self.assertEqual(registered["record"], revoked["record"])
        listed = await self.successful("list", {"instance_id": self.instance, "after": "", "limit": 50})
        self.assertEqual(listed["items"], [revoked["record"]])
        self.assertIsNone(listed["next_after"])
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()

    async def test_cancelled_http_handler_joins_original_logical_registration_worker(self):
        await original.DesktopProfilesHttpTests.test_cancelled_http_handler_and_server_close_join_original_committed_worker(self)

    async def test_actual_source_sql_failure_faults_health_without_disclosing_details(self):
        await original.DesktopProfilesHttpTests.test_actual_source_sql_failure_faults_health_without_disclosing_details(self)


class LogicalProfilePageBoundaryTests(unittest.TestCase):
    def test_full_versioned_envelope_counts_terminal_null_and_preserves_all_rows(self):
        items = [record(version=index + 1, status="historical") for index in range(49)]
        for item in items:
            item["proposal"]["endpoint"] = item["provider_binding"]["endpoint"] = "https://example.com/" + "x" * 1981
            item["proposal"]["model_id"] = item["model_profile"]["model_id"] = "m"
        common = envelope()
        original_page = common | {"config_id": "config_one", "items": items, "next_after_version": 49}
        remaining = (wire.MAX_RESPONSE_BYTES - len(wire.profiles_to_json("ProfileHistory", original_page))) // 2
        self.assertGreater(remaining, 0)
        for item in items:
            extra = min(remaining, 255)
            item["proposal"]["model_id"] = item["model_profile"]["model_id"] = "m" * (1 + extra)
            remaining -= extra
        self.assertEqual(remaining, 0)
        self.assertIn(len(wire.profiles_to_json("ProfileHistory", original_page)), (wire.MAX_RESPONSE_BYTES - 1, wire.MAX_RESPONSE_BYTES))
        api = object.__new__(DesktopProfilesApi)
        with patch.object(api, "_record", side_effect=lambda item: item):
            first = api._page(tuple(items), {"config_id": "config_one", "limit": 50}, common, history=True)
            last = api._page(tuple(items[48:]), {"config_id": "config_one", "limit": 50}, common, history=True)
        self.assertEqual(first["next_after_version"], 48)
        self.assertIsNone(last["next_after_version"])
        self.assertEqual(first["items"] + last["items"], items)
        for page in (first, last):
            document = wire.profiles_to_json("ProfileHistory", common | page)
            self.assertLessEqual(len(document), wire.MAX_RESPONSE_BYTES)
            self.assertEqual(wire.profiles_from_json("ProfileHistory", document), common | page)


if __name__ == "__main__":
    unittest.main()
