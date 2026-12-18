"""Actual normal CLI, original fd3, versioned logical profiles and restart."""

import base64
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from contracts.desktop_generation_v2 import generation_to_json
from contracts.desktop_profiles_v2 import profiles_to_json
from contracts.desktop_v2 import desktop_to_json
from devflow.api.desktop import verify_listening
from devflow.bootstrap import VERSIONS
from tests.integration import test_readonly_desktop_bootstrap as support


@unittest.skipUnless(sys.platform == "win32", "Actual Windows owner pipe and logical desktop")
class LogicalDesktopBootstrapTests(unittest.TestCase):
    exchange = support.ReadonlyDesktopBootstrapTests.exchange
    stop = support.ReadonlyDesktopBootstrapTests.stop
    assert_no_execution = support.ReadonlyDesktopBootstrapTests.assert_no_execution

    def launch(self, directory):
        startup = {"protocol_version": 2, "launch_id": "logical_bootstrap", "token": "cd" * 32,
            "supported_versions": {key: [value] for key, value in VERSIONS.items()},
            "required_capabilities": ["desktop.owner_watch", "desktop-generation.v2", "desktop-profiles.v2",
                                      "logical-observation.v1", "run.control"],
            "owner_watch": {"transport": "inherited_pipe", "descriptor": 3}}
        child = support._OwnedChild(directory, startup, "logical")
        self.addCleanup(child.cleanup)
        frame = base64.b64decode(child.receive("listening")["frame"], validate=True)
        if not frame:
            self.fail("CLI did not listen: " + json.dumps(child.receive("exit")).replace(child.token, "[token]"))
        self.assertEqual(int.from_bytes(frame[:4], "big"), len(frame) - 4)
        child.binding = verify_listening(desktop_to_json("StartupRequest", startup), frame[4:], protocol_version=2)
        child.listening = json.loads(frame[4:])
        self.assertTrue(child.binding.compatible)
        self.assertTrue({"desktop-generation.v1", "desktop-profiles.v1", "run.recover"}.isdisjoint(child.listening["capabilities"]))
        self.assertEqual(self.exchange(child, "GET", "/desktop/v1/readiness")["phase"], "ready")
        return child

    def profile(self, child, operation, body, kind):
        value = self.exchange(child, "POST", "/desktop-profiles/v2/" + operation,
            {"instance_id": child.listening["instance_id"], **body})
        profiles_to_json(kind, value)
        self.assertEqual((value["selection_mode"], value["registration_mode"]), ("current_on_prepare", "loop_only.v1"))
        return value

    def test_logical_cli_registers_prepares_and_reopens_original_exact_profile(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        project = self.enterContext(tempfile.TemporaryDirectory())
        marker = Path(project, "original.txt")
        marker.write_bytes(b"No generated changes")
        child = self.launch(directory)
        self.assertEqual(self.profile(child, "list", {"after": "", "limit": 50}, "ProfilePage")["items"], [])
        command = {"idempotency_key": "logical_config", "proposal": {
            "config_id": "logical", "expected_version": None, "provider_id": "openai",
            "endpoint": "https://EXAMPLE.invalid:443/v1/", "credential_ref": "not_read",
            "model_id": "logical-model", "thinking": False, "streaming": False}}
        registered = self.profile(child, "register", command, "MutationResult")
        record = registered["record"]
        self.assertEqual(record["limits_mode"], "loop_only.v1")
        self.assertEqual(record["model_profile"]["adapter_version"], "langchain_attempt_v1")
        self.assertEqual(record["policy"]["policy_id"], "desktop-readonly-logical-v1")
        self.assertEqual(record["tool_catalog"]["version"], 18)
        workspace = self.exchange(child, "POST", "/api/v2/workspaces", {"name": "Original", "root": project}, status=201)
        session = self.exchange(child, "POST", "/api/v2/sessions", {"workspace_id": workspace["id"], "title": "Send"}, status=201)
        request = {"contract_version": "desktop-generation.v2", "instance_id": child.listening["instance_id"],
            "session_id": session["id"], "idempotency_key": "logical_intent", "confirmation_scope": "original_main_send",
            "request": {"contract_version": "logical-run.v1", "text": "Inspect original file",
                "execution_mode": "controlled_local", "execution_limits": {"mode": "loop_only.v1", "max_loops": 2},
                "model": {name: record["model_profile"][name] for name in ("provider_id", "api_profile", "model_id")}
                    | {"configuration_ref": "logical"}}}
        prepared = self.exchange(child, "POST", "/desktop-generation/v2/prepare", request)
        generation_to_json("PreparedGeneration", prepared)
        self.assertTrue(prepared["status"]["confirmable"])
        self.assertEqual(prepared["request"], request["request"])
        self.assertEqual(prepared["profile_sha256"], record["profile_sha256"])
        self.assertNotIn("budget", prepared["request"])
        revoked = self.exchange(child, "POST", "/desktop-generation/v2/revoke", {
            "instance_id": child.listening["instance_id"], "intent": prepared["intent"],
            "expected_run_version": None, "idempotency_key": "unused_revoke"})
        generation_to_json("GenerationStatus", revoked)
        self.assertEqual((revoked["state"], revoked["run"]), ("revoked", None))
        self.assert_no_execution(directory, intent_count=1)
        self.stop(child, directory, "logical_exit")
        with closing(sqlite3.connect(Path(directory, "business.sqlite3"))) as reader:
            availability = reader.execute("SELECT * FROM tool_availability ORDER BY tool_id,version").fetchall()
        reopened = self.launch(directory)
        self.assertNotEqual(reopened.listening["instance_id"], child.listening["instance_id"])
        self.assertEqual(self.profile(reopened, "get", {"config_id": "logical", "version": None}, "RecordResult")["record"], record)
        self.assertEqual(self.profile(reopened, "resolve-register", command, "MutationResult")["receipt"], registered["receipt"])
        original = self.exchange(reopened, "POST", "/desktop-generation/v2/resolve", {
            "instance_id": reopened.listening["instance_id"], "intent": prepared["intent"]})
        generation_to_json("GenerationStatus", original)
        self.assertEqual((original["state"], original["run"]), ("revoked", None))
        self.stop(reopened, directory, "reopened_exit")
        self.assert_no_execution(directory, intent_count=1)
        with closing(sqlite3.connect(Path(directory, "business.sqlite3"))) as reader:
            self.assertEqual(reader.execute("SELECT * FROM tool_availability ORDER BY tool_id,version").fetchall(), availability)
        self.assertEqual(marker.read_bytes(), b"No generated changes")

    def test_cli_refuses_missing_owner_and_conflicting_modes_before_storage(self):
        program = "import sys,runpy;sys.path=" + repr([str(Path("backend/src").resolve()), *sys.path]) + ";runpy.run_module('devflow',run_name='__main__')"
        with tempfile.TemporaryDirectory() as directory:
            for flags, code in ((["--desktop-logical-agent"], 1),
                    (["--desktop-logical-agent", "--desktop-readonly-agent"], 2)):
                with self.subTest(flags=flags):
                    result = subprocess.run([sys._base_executable, "-c", program, "--desktop", "--data-dir", directory,
                        *flags], input=b"", capture_output=True, timeout=15)
                    self.assertEqual((result.returncode, result.stdout), (code, b""))
                    self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
