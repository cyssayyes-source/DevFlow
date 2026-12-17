"""Exercise the Git transport bounds without starting a workspace or a Run."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.execution.git_runner import GitCommandError, _execute


class GitRunnerTests(unittest.TestCase):
    def assert_reaped(self, script, timeout):
        children = []
        launch = subprocess.Popen

        def capture(*args, **kwargs):
            child = launch(*args, **kwargs)
            children.append(child)
            return child

        Path("output").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=Path("output")) as root:
            try:
                with patch.object(subprocess, "Popen", side_effect=capture), self.assertRaises(GitCommandError) as error:
                    _execute((sys.executable, "-I", "-S", "-c", script), Path(root), dict(os.environ), b"", timeout)
                self.assertEqual(len(children), 1)
                self.assertIsNotNone(children[0].returncode)
                return error.exception
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                    child.wait()

    def test_timeout_stops_child(self):
        error = self.assert_reaped("import time; time.sleep(10)", 0.2)
        self.assertIsInstance(error.__cause__, subprocess.TimeoutExpired)

    def test_excessive_output_stops_child_before_timeout(self):
        error = self.assert_reaped("import sys; sys.stdout.buffer.write(b'x' * 65536)", 5)
        self.assertIsNone(error.__cause__)
