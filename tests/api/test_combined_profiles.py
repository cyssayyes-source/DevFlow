"""Combined registration over the original authenticated HTTP and SQLite."""

import asyncio
import json
import unittest

from contracts import desktop_profiles_v3 as wire
from contracts.desktop_v1 import desktop_to_json
from devflow.api.desktop import DesktopSession, DrainFacts
from devflow.api.profiles import AGENT_CAPABILITY, LOGICAL_CAPABILITY, DesktopProfilesApi
from devflow.api.server import DesktopHttpServer
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.runtime.native_catalog import NativeReadCatalog
from tests.api import test_desktop_profiles as original
from tests.api import test_logical_profiles as logical
from tests.api.test_desktop import TOKEN, VERSIONS, startup
from tests.runtime.support import NOW, RuntimeFixture


class CombinedProfilesHttpTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.setup_runtime()
        manager = NativeAgentCatalog(self.db, self.store)
        catalog = manager.install(created_at=NOW)
        self.registry = DesktopProfileRegistry(self.db, self.health, self.lease, catalog, manager.metadata, logical=True)
        reads = NativeReadCatalog(self.db, self.store)
        self.reads = DesktopProfileRegistry(self.db, self.health, self.lease,
            reads.install(created_at=NOW), reads.metadata, logical=True)

        async def no_execution():
            return DrainFacts(True, True, True, True, True, True, True)

        lifecycle = DesktopLifecycle(self.db, self.health, self.lease, no_execution, instance_id="combined_api")
        lifecycle.reconcile()
        self.session = DesktopSession(self.health, lifecycle, versions=VERSIONS,
            capabilities=("desktop.lifecycle", AGENT_CAPABILITY, LOGICAL_CAPABILITY))
        self.api = DesktopProfilesApi(self.session, self.registry, contract_version=AGENT_CAPABILITY)
        self.server = await DesktopHttpServer(self.session, profiles=self.api).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup(required_capabilities=[AGENT_CAPABILITY])),
            host=self.server.host, port=self.server.port)
        self.instance = self.session._instance_id
        self.proposal = {"config_id": "combined_choice", "expected_version": None, "provider_id": "openai",
            "endpoint": "https://EXAMPLE.invalid:443/v1/", "credential_ref": "opaque",
            "model_id": "model", "thinking": False, "streaming": False}

    command = original.DesktopProfilesHttpTests.command
    dump = original.DesktopProfilesHttpTests.dump
    assert_no_execution = original.DesktopProfilesHttpTests.assert_no_execution
    successful = original.DesktopProfilesHttpTests.successful

    async def exchange(self, operation, body=None, **kwargs):
        reader, writer = await logical.LogicalProfilesHttpTests.socket(self, operation, body, **({"version": 3} | kwargs))
        try:
            response = await asyncio.wait_for(reader.read(), 15)
        finally:
            writer.close()
            await writer.wait_closed()
        head, document = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertNotIn(TOKEN.encode(), response)
        status = int(head.split()[1])
        return status, (wire.profiles_from_json(original._KINDS[operation], document)
                        if status == 200 else json.loads(document))

    async def test_cas_replay_history_revocation_and_frozen_reader_protocol_refusal(self):
        original_receipt = self.reads.register(DesktopProfileProposal(**self.proposal), idempotency_key="original")
        before = self.dump()
        replay = await self.successful("register", self.command())
        self.assertEqual(replay["receipt"]["profile_sha256"], original_receipt.profile_sha256)
        self.assertEqual(replay["record"]["policy"]["policy_id"], "desktop-readonly-logical-v1")
        self.assertEqual(self.dump(), before)
        upgraded = await self.successful("register", self.command("upgrade", self.proposal | {"expected_version": 1}))
        self.assertEqual(upgraded["contract_version"], AGENT_CAPABILITY)
        self.assertEqual(upgraded["record"]["policy"]["policy_id"], "desktop-agent-logical-v1")
        self.assertEqual(upgraded["record"]["tool_catalog"]["catalog_id"], "devflow_native_agent")
        self.assertEqual(upgraded["record"]["capabilities"], ["process_execute", "workspace_read", "workspace_write"])
        query = {"instance_id": self.instance, "config_id": "combined_choice", "after_version": 0, "limit": 1}
        first = await self.successful("history", query)
        second = await self.successful("history", query | {"after_version": first["next_after_version"]})
        self.assertEqual([value["profile_version"] for value in first["items"] + second["items"]], [1, 2])
        self.assertEqual((await self.successful("get", {"instance_id": self.instance,
            "config_id": "combined_choice", "version": 1}))["record"], first["items"][0])
        before = self.dump()
        self.server._profiles = DesktopProfilesApi(self.session, self.reads, contract_version=LOGICAL_CAPABILITY)
        try:
            code, result = await self.exchange("get", {"instance_id": self.instance,
                "config_id": "combined_choice", "version": None}, version=2)
            self.assertEqual((code, result["error_code"]), (409, "DESKTOP_PROFILE_PROTOCOL_MISMATCH"))
        finally:
            self.server._profiles = self.api
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        revoke = {"instance_id": self.instance, "config_id": "combined_choice", "expected_version": 2,
            "idempotency_key": "revoke"}
        revoked = await self.successful("revoke", revoke)
        before = self.dump()
        self.assertEqual(await self.successful("resolve-revoke", revoke), revoked)
        resolved = await self.successful("resolve-register", self.command())
        self.assertEqual(resolved["receipt"], replay["receipt"])
        listed = await self.successful("list", {"instance_id": self.instance, "after": "", "limit": 50})
        self.assertEqual(listed["items"], [revoked["record"]])
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()

    async def test_explicit_v3_capability_and_request_validation_precede_mutation(self):
        with self.assertRaises(ValueError):
            DesktopProfilesApi(self.session, self.registry, contract_version=LOGICAL_CAPABILITY)
        with self.assertRaises(ValueError):
            DesktopProfilesApi(self.session, self.reads, contract_version=AGENT_CAPABILITY)
        before = self.dump()
        for options, body, expected in (({"authenticated": False}, self.command(), 401),
                ({"version": 2}, self.command(), 404), ({}, self.command() | {"instance_id": "foreign"}, 409),
                ({}, self.command() | {"secret": "FORBIDDEN"}, 422), ({}, b" " * 16385, 413)):
            with self.subTest(options=options, expected=expected):
                code, result = await self.exchange("register", body, **options)
                self.assertEqual(code, expected, result)
                self.assertNotIn("FORBIDDEN", json.dumps(result))
        self.session._capabilities = ("desktop.lifecycle", LOGICAL_CAPABILITY, "desktop-generation.v2", "run.control")
        code, result = await self.exchange("register", self.command())
        self.assertEqual(code, 503, result)
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()


if __name__ == "__main__":
    unittest.main()
