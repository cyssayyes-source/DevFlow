import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.application.tool_execution.ports import ExecutionError
from devflow.tools.process import ForegroundProcessTool, ShellProfile
from devflow.tools.terminal import ExecuteShellTool


@unittest.skipUnless(os.name == "nt", "Actual Windows PowerShell binary profile")
class PowerShellProfileTests(unittest.TestCase):
    def setUp(self):
        self.executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        self.digest = hashlib.sha256(self.executable.read_bytes()).hexdigest()
        self.profile = ShellProfile("powershell", "5.1.26100.9818", str(self.executable), self.digest)
        self.command = {"mode": "shell", "interpreter": "powershell", "interpreter_version": self.profile.version,
                        "command_text": "Write-Output 'a; $(literal)'; Write-Output \"quoted\""}

    def test_fixed_noninteractive_no_profile_argv_preserves_original_text(self):
        argv = self.profile.argv(self.command)
        self.assertEqual(argv, (str(self.executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                               self.command["command_text"]))

    def test_changed_version_or_digest_cannot_compile_a_shell_spec(self):
        for changed in ({**self.command, "interpreter_version": "unverified"},
                        {**self.command, "interpreter": "pwsh"}):
            with self.assertRaises(ExecutionError):
                self.profile.argv(changed)
        with self.assertRaises(ExecutionError):
            ShellProfile("powershell", self.profile.version, str(self.executable), "0" * 64).argv(self.command)

    def test_profile_configuration_does_not_bypass_real_backend_shell_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            backend = WindowsExecutionBackend(verify_reservation=lambda reservation: False)
            self.addCleanup(backend.close)
            workspace = backend.prepare(run_id="run", workspace_id="workspace", run_epoch=1,
                root=directory, execution_policy_digest="a" * 64)
            tool = ExecuteShellTool(ForegroundProcessTool(backend, shell_profiles=(self.profile,)))
            with self.assertRaises(ExecutionError) as raised:
                tool.prepare({"command": self.command, "cwd": ".", "timeout_seconds": 10, "max_output_bytes": 1024},
                             workspace, call_id="call", reservation_id="reservation")
            self.assertEqual(raised.exception.code, "EXECUTION_CAPABILITY_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
