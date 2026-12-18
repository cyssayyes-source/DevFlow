"""Normal named-tool CLI retains original startup, profile and exit ownership."""

import base64
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from contracts.desktop_profiles_v3 import profiles_to_json
from contracts.desktop_v2 import desktop_to_json
from devflow.api.desktop import verify_listening
from devflow.bootstrap import VERSIONS
from tests.integration import test_readonly_desktop_bootstrap as support


@unittest.skipUnless(sys.platform == "win32", "Actual original Windows owner pipe")
class NamedDesktopBootstrapTests(unittest.TestCase):
    exchange = support.ReadonlyDesktopBootstrapTests.exchange
    stop = support.ReadonlyDesktopBootstrapTests.stop
    assert_no_execution = support.ReadonlyDesktopBootstrapTests.assert_no_execution

    def launch(self, directory):
        startup = {"protocol_version": 2, "launch_id": "named_bootstrap", "token": "de" * 32,
            "supported_versions": {key: [value] for key, value in VERSIONS.items()},
            "required_capabilities": ["desktop.owner_watch", "desktop-generation.v2", "desktop-profiles.v3",
                                      "logical-observation.v2", "run.control"],
            "owner_watch": {"transport": "inherited_pipe", "descriptor": 3}}
        program = support._NODE_OWNER.replace(
            "if(process.argv[5]==='logical')args.push('--desktop-logical-agent');",
            "if(process.argv[5]==='tools')args.push('--desktop-logical-tools-agent');")
        started = time.monotonic()
        with patch.object(support, "_NODE_OWNER", program):
            child = support._OwnedChild(directory, startup, "tools")
        self.addCleanup(child.cleanup)
        frame = base64.b64decode(child.receive("listening")["frame"], validate=True)
        self.assertLess(time.monotonic() - started, 20, "Normal desktop startup deadline")
        if not frame:
            self.fail("CLI did not listen: " + json.dumps(child.receive("exit")).replace(child.token, "[token]"))
        child.binding = verify_listening(desktop_to_json("StartupRequest", startup), frame[4:], protocol_version=2)
        child.listening = json.loads(frame[4:])
        self.assertTrue(child.binding.compatible)
        self.assertEqual(self.exchange(child, "GET", "/desktop/v1/readiness")["phase"], "ready")
        return child

    def test_fresh_cli_registers_exact_named_profile_and_reopens_without_authorizing_execution(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        child = self.launch(directory)
        command = {"instance_id": child.listening["instance_id"], "idempotency_key": "named_config",
            "proposal": {"config_id": "named", "expected_version": None, "provider_id": "openai",
                "endpoint": "https://example.invalid/v1", "credential_ref": "not_read",
                "model_id": "named-model", "thinking": False, "streaming": False}}
        result = self.exchange(child, "POST", "/desktop-profiles/v3/register", command)
        profiles_to_json("MutationResult", result)
        self.assertEqual(result["record"]["tool_catalog"]["version"], 10)
        self.assertEqual(result["record"]["policy"]["policy_id"], "desktop-agent-logical-v1")
        self.assert_no_execution(directory, intent_count=0)
        self.stop(child, directory, "named_exit")
        with closing(sqlite3.connect(Path(directory, "business.sqlite3"))) as reader:
            originals = reader.execute("SELECT * FROM tool_definitions ORDER BY tool_id,version,owner_id").fetchall()
            names = {row[0] for row in reader.execute(
                "SELECT tool_id FROM tool_definitions WHERE owner_id='devflow_native_agent'")}
        self.assertEqual(names, {"native." + name for name in (
            "list_files", "read_file", "search_text", "list_directory", "apply_patch", "write_file",
            "edit_file", "execute_process", "parse_symbols", "build_index", "semantic_search",
            "search_skills", "read_skill")})
        reopened = self.launch(directory)
        observed = self.exchange(reopened, "POST", "/desktop-profiles/v3/get", {
            "instance_id": reopened.listening["instance_id"], "config_id": "named", "version": None})
        profiles_to_json("RecordResult", observed)
        self.assertEqual(observed["record"], result["record"])
        self.stop(reopened, directory, "named_reopened_exit")
        with closing(sqlite3.connect(Path(directory, "business.sqlite3"))) as reader:
            self.assertEqual(reader.execute("SELECT * FROM tool_definitions ORDER BY tool_id,version,owner_id").fetchall(), originals)
        self.assert_no_execution(directory, intent_count=0)
