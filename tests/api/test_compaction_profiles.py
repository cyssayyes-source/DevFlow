"""Compaction registration preserves original records over authenticated HTTP."""

import asyncio
import json
import unittest

from contracts import desktop_profiles_v4 as wire
from contracts.desktop_v1 import desktop_to_json
from devflow.api.desktop import DesktopSession, DrainFacts
from devflow.api.profiles import AGENT_CAPABILITY, COMPACTION_CAPABILITY, LOGICAL_CAPABILITY, DesktopProfilesApi
from devflow.api.server import DesktopHttpServer
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.runtime.native_catalog import NativeReadCatalog
from tests.api import test_desktop_profiles as original
from tests.api import test_logical_profiles as logical
from tests.api.test_desktop import TOKEN, VERSIONS, startup
from tests.runtime.support import NOW, RuntimeFixture


class CompactionProfilesHttpTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.setup_runtime()
        self.manager = NativeAgentCatalog(self.db, self.store)
        self.catalog = self.manager.install(created_at=NOW)
        self.registry = self.compaction_registry()
        self.combined = DesktopProfileRegistry(self.db, self.health, self.lease,
            self.catalog, self.manager.metadata, logical=True)
        reads = NativeReadCatalog(self.db, self.store)
        read_catalog = reads.install(created_at=NOW)
        self.logical = DesktopProfileRegistry(self.db, self.health, self.lease,
            read_catalog, reads.metadata, logical=True)
        self.legacy = DesktopProfileRegistry(self.db, self.health, self.lease,
            read_catalog, reads.metadata)

        async def no_execution():
            return DrainFacts(True, True, True, True, True, True, True)

        lifecycle = DesktopLifecycle(self.db, self.health, self.lease, no_execution,
            instance_id="compaction_profiles_api")
        lifecycle.reconcile()
        self.session = DesktopSession(self.health, lifecycle, versions=VERSIONS,
            capabilities=("desktop.lifecycle", COMPACTION_CAPABILITY, AGENT_CAPABILITY, LOGICAL_CAPABILITY))
        self.api = DesktopProfilesApi(self.session, self.registry, contract_version=COMPACTION_CAPABILITY)
        self.server = await DesktopHttpServer(self.session, profiles=self.api).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest",
            startup(required_capabilities=[COMPACTION_CAPABILITY])), host=self.server.host, port=self.server.port)
        self.instance = self.session._instance_id
        self.proposal = {"config_id": "compaction_choice", "expected_version": None, "provider_id": "openai",
            "endpoint": "https://EXAMPLE.invalid:443/v1/", "credential_ref": "opaque_credential_ref",
            "model_id": "model", "thinking": False, "streaming": True}

    def compaction_registry(self):
        return DesktopProfileRegistry(self.db, self.health, self.lease, self.catalog,
            self.manager.metadata, logical=True, compaction=True)

    command = original.DesktopProfilesHttpTests.command
    dump = original.DesktopProfilesHttpTests.dump
    assert_no_execution = original.DesktopProfilesHttpTests.assert_no_execution
    successful = original.DesktopProfilesHttpTests.successful

    async def exchange(self, operation, body=None, **kwargs):
        reader, writer = await logical.LogicalProfilesHttpTests.socket(self, operation, body,
            **({"version": 4} | kwargs))
        try:
            response = await asyncio.wait_for(reader.read(), 15)
        finally:
            writer.close()
            await writer.wait_closed()
        head, document = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertNotIn(TOKEN.encode(), response)
        status = int(head.split()[1])
        if status == 200:
            decoded = wire.profiles_from_json(original._KINDS[operation], document)
            self.assertEqual((decoded["contract_version"], decoded["instance_id"], decoded["selection_mode"],
                decoded["registration_mode"]), (COMPACTION_CAPABILITY, self.instance, "registered_only", "loop_only.v1"))
        else:
            decoded = json.loads(document)
        return status, decoded

    async def test_register_cas_history_and_revocation_preserve_original_profile(self):
        before = self.dump()
        missing = await self.successful("resolve-register", self.command())
        self.assertEqual((missing["receipt"], missing["record"]), (None, None))
        self.assertEqual(self.dump(), before)
        first = await self.successful("register", self.command())
        persisted = self.registry.get(self.proposal["config_id"]).profile
        document = persisted.document()
        self.assertEqual(document["version"], 3)
        self.assertEqual(first["record"]["profile_sha256"], persisted.sha256)
        self.assertEqual(first["record"]["proposal"]["endpoint"], "https://example.invalid/v1")
        self.assertEqual(first["record"]["policy"]["policy_id"], "desktop-agent-compaction-v1")
        self.assertEqual(first["record"]["model_profile"]["adapter_version"], "langchain_attempt_v1")
        for field in ("compaction_policy", "compaction_instruction", "tool_catalog", "capabilities"):
            self.assertEqual(first["record"][field], document[field], field)
        self.assertNotIn("role_instructions", first["record"])
        self.assertNotIn("instruction_body", json.dumps(first))
        before = self.dump()
        canonical = self.command(proposal=self.proposal | {"endpoint": "https://example.invalid/v1"})
        self.assertEqual(await self.successful("register", canonical), first)
        self.assertEqual(await self.successful("resolve-register", canonical), first)
        for command, error_code in (
                (self.command(proposal=self.proposal | {"model_id": "other"}), "DESKTOP_PROFILE_REQUEST_CONFLICT"),
                (self.command("missing_expected"), "DESKTOP_PROFILE_VERSION_CONFLICT")):
            status, result = await self.exchange("register", command)
            self.assertEqual((status, result["error_code"]), (409, error_code))
        self.assertEqual(self.dump(), before)

        update = self.command("upgrade", self.proposal | {"expected_version": 1, "model_id": "second_model"})
        second = await self.successful("register", update)
        self.assertEqual(second["record"]["profile_version"], 2)
        self.assertNotEqual(second["record"]["profile_sha256"], persisted.sha256)
        self.assertEqual(self.registry.get(self.proposal["config_id"], version=1).profile.content, persisted.content)
        before = self.dump()
        status, result = await self.exchange("register", self.command("stale", update["proposal"]))
        self.assertEqual((status, result["error_code"]), (409, "DESKTOP_PROFILE_VERSION_CONFLICT"))
        self.assertEqual(self.dump(), before)

        revoke = {"instance_id": self.instance, "config_id": self.proposal["config_id"],
            "expected_version": 2, "idempotency_key": "revoke"}
        revoked = await self.successful("revoke", revoke)
        self.assertEqual(revoked["record"]["status"], "revoked")
        self.assertEqual(revoked["record"]["profile_sha256"], second["record"]["profile_sha256"])
        self.assertIsNotNone(revoked["record"]["revoked_at"])
        before = self.dump()
        self.server._profiles = DesktopProfilesApi(self.session, self.compaction_registry(),
            contract_version=COMPACTION_CAPABILITY)
        self.assertEqual(await self.successful("resolve-revoke", revoke), revoked)
        self.assertEqual(await self.successful("revoke", revoke), revoked)
        resolved = await self.successful("resolve-register", self.command())
        self.assertEqual(resolved["receipt"], first["receipt"])
        self.assertEqual(resolved["record"]["status"], "historical")
        history = {"instance_id": self.instance, "config_id": self.proposal["config_id"],
            "after_version": 0, "limit": 1}
        page = await self.successful("history", history)
        last = await self.successful("history", history | {"after_version": page["next_after_version"]})
        end = await self.successful("history", history | {"after_version": last["next_after_version"]})
        self.assertEqual(page["items"] + last["items"], [resolved["record"], revoked["record"]])
        self.assertEqual((end["items"], end["next_after_version"]), ([], None))
        current = await self.successful("get", {"instance_id": self.instance,
            "config_id": self.proposal["config_id"], "version": None})
        listed = await self.successful("list", {"instance_id": self.instance, "after": "", "limit": 50})
        self.assertEqual(current["record"], revoked["record"])
        self.assertEqual((listed["items"], listed["next_after"]), ([revoked["record"]], None))
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_no_execution()

    async def test_old_mode_receipts_replay_and_v3_reader_refuses_new_profile_without_fault(self):
        snapshots = []
        for index, registry in enumerate((self.legacy, self.logical, self.combined)):
            proposal = self.proposal | {"expected_version": index or None}
            key = f"old_mode_{index}"
            receipt = registry.register(DesktopProfileProposal(**proposal), idempotency_key=key)
            profile = registry.get(self.proposal["config_id"]).profile
            before = self.dump()
            replay = await self.successful("register", self.command(key, proposal))
            self.assertEqual(replay["receipt"]["profile_sha256"], receipt.profile_sha256)
            self.assertEqual(replay["record"]["limits_mode"], "budget.v1" if index == 0 else "loop_only.v1")
            self.assertNotIn("compaction_policy", replay["record"])
            self.assertNotIn("compaction_instruction", replay["record"])
            self.assertEqual(self.dump(), before)
            snapshots.append((key, proposal, profile, replay["receipt"]))
        command = self.command("compaction", self.proposal | {"expected_version": 3})
        upgraded = await self.successful("register", command)
        self.assertEqual(upgraded["record"]["profile_version"], 4)
        before = self.dump()
        for key, proposal, profile, receipt in snapshots:
            resolved = await self.successful("resolve-register", self.command(key, proposal))
            self.assertEqual(resolved["receipt"], receipt)
            self.assertEqual(resolved["record"]["status"], "historical")
            self.assertEqual(self.registry.get(self.proposal["config_id"],
                version=receipt["config_version"]).profile.content, profile.content)
        query = {"instance_id": self.instance, "config_id": self.proposal["config_id"],
            "after_version": 0, "limit": 2}
        first = await self.successful("history", query)
        second = await self.successful("history", query | {"after_version": first["next_after_version"]})
        self.assertEqual([item["profile_version"] for item in first["items"] + second["items"]], [1, 2, 3, 4])

        self.server._profiles = DesktopProfilesApi(self.session, self.combined, contract_version=AGENT_CAPABILITY)
        try:
            for operation, request in (("get", {"instance_id": self.instance,
                    "config_id": self.proposal["config_id"], "version": None}),
                    ("history", query | {"after_version": 3}), ("resolve-register", command)):
                with self.subTest(operation=operation):
                    status, result = await self.exchange(operation, request, version=3)
                    self.assertEqual((status, result["error_code"]), (409, "DESKTOP_PROFILE_PROTOCOL_MISMATCH"))
                    self.assertEqual(self.health.snapshot().status, "healthy")
        finally:
            self.server._profiles = self.api
        self.assertEqual(self.dump(), before)
        self.assert_no_execution()

    async def test_explicit_capability_and_closed_request_checks_precede_all_mutation(self):
        for registry, contract in ((self.combined, COMPACTION_CAPABILITY), (self.registry, AGENT_CAPABILITY),
                (self.registry, LOGICAL_CAPABILITY), (self.registry, "unknown")):
            with self.subTest(contract=contract), self.assertRaises(ValueError):
                DesktopProfilesApi(self.session, registry, contract_version=contract)
        before = self.dump()
        cases = ((self.command(), {"authenticated": False}, 401), (self.command(), {"version": 3}, 404),
            (b"", {"method": "GET"}, 405), (self.command() | {"instance_id": "foreign"}, {}, 409),
            (self.command() | {"secret": "FORBIDDEN"}, {}, 422),
            (self.command(proposal=self.proposal | {"compaction_policy": {}}), {}, 422),
            (self.command(proposal=self.proposal | {"graph_version": "untrusted"}), {}, 422),
            (b" " * 16385, {}, 413), (b'{"instance_id":"first","instance_id":"second"}', {}, 422))
        for body, options, expected in cases:
            with self.subTest(options=options, expected=expected):
                status, result = await self.exchange("register", body, **options)
                self.assertEqual(status, expected, result)
                self.assertNotIn("FORBIDDEN", json.dumps(result))
        capabilities = self.session._capabilities
        try:
            self.session._capabilities = ("desktop.lifecycle", AGENT_CAPABILITY, LOGICAL_CAPABILITY,
                "desktop-generation.v3", "run.control")
            status, result = await self.exchange("register", self.command())
            self.assertEqual(status, 503, result)
        finally:
            self.session._capabilities = capabilities
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_no_execution()


if __name__ == "__main__":
    unittest.main()
