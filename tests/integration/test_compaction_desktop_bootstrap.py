"""Explicit state12 profiles use the original desktop generation and exit owner."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts import desktop_generation_v2, logical_observation_v1
from contracts.desktop_v1 import desktop_to_json
from devflow.bootstrap import run_desktop
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.desktop_execution import DesktopExecutionOptions
from devflow.runtime.models import ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from tests.support.run_queries import run_queries
from devflow.application.runs.profiles import TrustedRunProfiles
from tests.api.test_desktop import startup
from tests.integration import test_active_desktop_bootstrap as desktop_support
from tests.integration import test_compaction_execution_owner as owner_support


@unittest.skipUnless(os.name == "nt", "Actual Windows desktop, SQLite and owner lifecycle")
class CompactionDesktopBootstrapTests(unittest.IsolatedAsyncioTestCase):
    listening = desktop_support.ActiveDesktopBootstrapTests.listening
    transport = desktop_support.ActiveDesktopBootstrapTests.transport
    socket = desktop_support.ActiveDesktopBootstrapTests.socket
    exchange = desktop_support.ActiveDesktopBootstrapTests.exchange
    assert_lease_held = desktop_support.ActiveDesktopBootstrapTests.assert_lease_held
    close_boot = desktop_support.ActiveDesktopBootstrapTests.close_boot

    async def asyncSetUp(self):
        self.f = owner_support.CompactionExecutionOwnerTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        await self.f.asyncSetUp()
        self.options = DesktopExecutionOptions(TrustedRunProfiles((self.f.profiled,)), self.f.bindings,
            ApprovalRedactionPolicy("compaction_desktop_test", 1), model_protocol=ModelProtocol.ATTEMPT_V1)
        await self.f.saver.close()
        self.f.probe.close()
        self.f.lease.close()
        self.workspace = self.enterContext(tempfile.TemporaryDirectory(prefix="devflow-compaction-desktop-"))
        Path(self.workspace, "note.txt").write_bytes(b"Original workspace")
        self.ready, self.entered = asyncio.Event(), asyncio.Event()
        self.release_request = asyncio.Event()
        self.transports, self.sent = [], []
        self.boot = None
        self.addAsyncCleanup(self.close_boot)

    def startup_document(self):
        return desktop_to_json("StartupRequest", startup(required_capabilities=[
            "desktop.lifecycle", "desktop-generation.v2", "logical-observation.v1", "run.control"]))

    async def test_explicit_profile_http_confirm_retains_original_close_and_shutdown(self):
        with patch("devflow.bootstrap.write_listening_pipe", self.listening):
            self.boot = asyncio.create_task(run_desktop(self.f.root, self.startup_document(),
                execution_options=self.options, http_transport_factory=self.transport))
            await asyncio.wait_for(self.ready.wait(), 30)
            self.assertTrue({"desktop-generation.v1", "desktop-profiles.v1", "desktop-profiles.v2",
                             "desktop-profiles.v3", "run.recover"}.isdisjoint(self.binding["capabilities"]))
            self.assertEqual((await self.exchange("GET", "/desktop/v1/readiness"))["phase"], "ready")
            workspace = await self.exchange("POST", "/api/v2/workspaces",
                {"name": "Original external workspace", "root": self.workspace}, status=201)
            session = await self.exchange("POST", "/api/v2/sessions",
                {"workspace_id": workspace["id"], "title": "Explicit compaction profile"}, status=201)
            instance = {"instance_id": self.binding["instance_id"]}
            prepared = await self.exchange("POST", "/desktop-generation/v2/prepare", instance | {
                "contract_version": "desktop-generation.v2", "session_id": session["id"],
                "idempotency_key": "state12_create", "confirmation_scope": "original_main_send",
                "request": self.f.creation})
            desktop_generation_v2.validate_generation("PreparedGeneration", prepared)
            self.assertEqual(prepared["profile_sha256"], self.f.profiled.sha256)
            self.assertEqual(prepared["request"], self.f.creation)
            secret = "offline-compaction-desktop-marker"
            confirm = instance | {"intent": prepared["intent"],
                "confirmation_id": "original_state12_send", "secret": secret}
            started = await self.exchange("POST", "/desktop-generation/v2/confirm", confirm)
            desktop_generation_v2.validate_generation("GenerationStatus", started)
            self.assertEqual(started["execution"], "started")
            run_id = started["run"]["id"]
            await asyncio.wait_for(self.entered.wait(), 90)
            snapshot = await self.exchange("GET", "/logical-observation/v1/runs/" + run_id)
            logical_observation_v1.encode_snapshot(snapshot)
            self.assertEqual(snapshot["accounting"]["consumed"]["logical_steps"], 1)
            self.assertEqual(snapshot["accounting"]["limits"], self.f.creation["execution_limits"])
            self.assertEqual(len(self.sent), 1)
            resolved = await self.exchange("POST", "/desktop-generation/v2/resolve",
                instance | {"intent": prepared["intent"]})
            self.assertEqual(resolved["run"], started["run"])
            duplicate = await self.exchange("POST", "/desktop-generation/v2/confirm", confirm, status=409)
            self.assertEqual(duplicate["error_code"], "GENERATION_ALREADY_RECEIVED")

            self.boot.cancel()
            await asyncio.wait_for(self.transports[0].closing.wait(), 20)
            self.boot.cancel()
            await asyncio.sleep(0)
            self.assertFalse(self.boot.done())
            self.assert_lease_held()
            with self.f.db.snapshot() as reader:
                configuration = reader.execute("SELECT * FROM run_configurations WHERE run_id=?", (run_id,)).fetchone()
                self.assertEqual((configuration["graph_version"], configuration["state_schema_version"],
                    configuration["budget_limits"], configuration["deadline_at"]),
                    (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, None, None))
                self.assertEqual(self.f.runs.runtime_profile(run_id), self.f.profiled)
                self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                                                (run_id,)).fetchone()[0], 1)
                self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'",
                                                (run_id,)).fetchone()[0], 0)
            self.transports[0].release_close.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(self.boot), 60)

        with DataDirectoryLease(self.f.root), self.f.db.snapshot() as reader:
            final = run_queries(self.f.db).logical_snapshot(run_id)
            logical_observation_v1.encode_snapshot(final)
            self.assertEqual((final["run"]["status"], final["run"]["validation_status"]), ("cancelled", "not_run"))
            self.assertEqual(final["accounting"]["reserved"], {"tokens": 0, "active_seconds": 0.0})
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'",
                                            (run_id,)).fetchone()[0], 1)
            self.assertEqual(reader.execute("SELECT count(*) FROM messages WHERE run_id=? AND usage_class='run_result'",
                                            (run_id,)).fetchone()[0], 1)
            dump = str(tuple(reader.iterdump()))
            for value in (secret, sha256(secret.encode()).hexdigest()):
                self.assertNotIn(value, dump)
                for artifact in (self.f.root / "artifacts").rglob("*"):
                    if artifact.is_file():
                        self.assertNotIn(value.encode(), artifact.read_bytes())
        self.assertEqual((len(self.sent), self.transports[0].close_count), (1, 1))
        self.assertEqual(Path(self.workspace, "note.txt").read_bytes(), b"Original workspace")

    async def test_generic_owner_refuses_state12_profile_without_listening_or_sending(self):
        options = replace(self.options, model_protocol=ModelProtocol.GENERIC_V2)
        with patch("devflow.bootstrap.write_listening_pipe", self.listening):
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_PROFILE_UNSUPPORTED"):
                await run_desktop(self.f.root, self.startup_document(), execution_options=options,
                                  http_transport_factory=self.transport)
        self.assertFalse(self.ready.is_set())
        self.assertEqual((self.sent, self.transports), ([], []))
        with DataDirectoryLease(self.f.root):
            pass


if __name__ == "__main__":
    unittest.main()
