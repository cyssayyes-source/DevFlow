"""Internal combined mode must fit the original Node-owned startup gate."""

import base64
import json
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from contracts.desktop_v2 import desktop_to_json
from devflow.api.desktop import verify_listening
from devflow.bootstrap import VERSIONS
from tests.integration import test_readonly_desktop_bootstrap as support


@unittest.skipUnless(sys.platform == "win32", "Actual Windows owner pipe")
class CombinedCatalogStartupTests(unittest.TestCase):
    exchange = support.ReadonlyDesktopBootstrapTests.exchange
    stop = support.ReadonlyDesktopBootstrapTests.stop
    assert_no_execution = support.ReadonlyDesktopBootstrapTests.assert_no_execution

    def test_combined_mode_listens_within_original_owner_gate(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        startup = {"protocol_version": 2, "launch_id": "combined_startup", "token": "ce" * 32,
            "supported_versions": {key: [value] for key, value in VERSIONS.items()},
            "required_capabilities": ["desktop.owner_watch", "desktop-generation.v2", "desktop-profiles.v3",
                                      "logical-observation.v1", "run.control"],
            "owner_watch": {"transport": "inherited_pipe", "descriptor": 3}}
        popen = subprocess.Popen

        def internal_mode(arguments, **kwargs):
            arguments = list(arguments)
            # Select the existing Python-only mode in the disposable child.
            # Production CLI flags and the original Node fd3 harness are unchanged.
            entry = "runpy.run_module('devflow',run_name='__main__')\n"
            self.assertEqual(arguments[4].count(entry), 1)
            arguments[4] = arguments[4].replace(entry,
                "from devflow import bootstrap\n"
                "original=bootstrap.run_desktop\n"
                "def combined(*args,**kwargs):\n"
                " kwargs['logical_tools_agent']=True\n"
                " return original(*args,**kwargs)\n"
                "bootstrap.run_desktop=combined\n" + entry)
            return popen(arguments, **kwargs)

        started = time.perf_counter()
        with patch.object(support.subprocess, "Popen", internal_mode):
            child = support._OwnedChild(directory, startup, "metadata")
        self.addCleanup(child.cleanup)
        frame = base64.b64decode(child.receive("listening")["frame"], validate=True)
        elapsed = time.perf_counter() - started
        self.assertLessEqual(elapsed, 20)
        self.assertGreater(len(frame), 4)
        self.assertEqual(int.from_bytes(frame[:4], "big"), len(frame) - 4)
        child.binding = verify_listening(desktop_to_json("StartupRequest", startup), frame[4:], protocol_version=2)
        child.listening = json.loads(frame[4:])
        self.assertTrue(child.binding.compatible)
        self.assertEqual(self.exchange(child, "GET", "/desktop/v1/readiness")["phase"], "ready")
        self.assert_no_execution(directory, intent_count=0)
        self.stop(child, directory, "combined_startup_exit")
        print(f"combined Node-owned Listening: {elapsed:.3f}s", flush=True)


if __name__ == "__main__":
    unittest.main()
