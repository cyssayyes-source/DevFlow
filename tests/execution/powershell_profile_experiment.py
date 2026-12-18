"""Opt-in OS experiment, not a production shell backend or discoverable test suite."""

import argparse
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from devflow.infrastructure.execution.windows import (
    WindowsExecutionBackend, _directory, _identity, execution_spec_digest,
)
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.tool_execution.ports import ExecutionError, ExecutionReservation, ExecutionSpec


@dataclass(frozen=True)
class PinnedInterpreter:
    executable: str
    version: str
    sha256: str

    def argv(self, command):
        if not isinstance(command, str) or not command or "\0" in command or len(command) > 8192:
            raise ExecutionError("INVALID_PROBE_COMMAND")
        return (self.executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command)

    @contextmanager
    def hold(self):
        import msvcrt

        executable = Path(self.executable)
        if (not executable.is_absolute() or executable.name not in {"powershell.exe", "pwsh.exe"}
                or re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", self.version) is None
                or re.fullmatch(r"[0-9a-f]{64}", self.sha256) is None):
            raise ExecutionError("POWERSHELL_PROBE_PROFILE_MISMATCH")
        workspace = WindowsWorkspace(executable.parent)
        with workspace.directory():
            kernel = workspace._kernel
            handle = kernel.CreateFileW(str(executable), 0x80000000, 1, None, 3, 0x00200000, None)
            if handle == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                info = workspace._info(handle)
                size = (info.size_high << 32) | info.size_low
                if info.attributes & (0x400 | 0x10) or not 1 <= size <= 64 * 1048576:
                    raise ExecutionError("POWERSHELL_PROBE_PROFILE_MISMATCH")
                workspace._check_name(handle, executable.name)
                identity = workspace._identity(handle)
                descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            except BaseException:
                kernel.CloseHandle(handle)
                raise
            # System installation hard links share this same deny-write/delete handle.
            with os.fdopen(descriptor, "rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != self.sha256:
                    raise ExecutionError("POWERSHELL_PROBE_PROFILE_MISMATCH")
                yield {"identity": asdict(identity), "links": info.links}


class _ExperimentBackend(WindowsExecutionBackend):
    """Reuse the original Job lifecycle with a test-only, exact-command admission.

    Production _validate still rejects shells. This override accepts only a spec
    registered by this harness; it is neither a Gateway nor approval evidence.
    """

    def __init__(self, profile, *, native_extensions=None):
        if native_extensions not in (None, ".EXE"):
            raise ValueError("Only the fixed experimental EXE extension profile is supported")
        self.profile = profile
        self.admitted = {}
        super().__init__(verify_reservation=self._current, backend_id="windows-powershell-probe.v1")
        self.environment_profile_ref = "minimal.v1"
        if native_extensions is not None:
            self.environment_profile_ref = "powershell_exe_probe.v1"
            self._profiles[self.environment_profile_ref] = {**self._profiles["minimal.v1"], "PATHEXT": native_extensions}
        if profile is not None:
            self._environment_digest = hashlib.sha256(json.dumps(
                {"environment": self._environment_digest, "interpreter": asdict(profile),
                 "command_environment": self._profiles[self.environment_profile_ref]},
                sort_keys=True).encode()).hexdigest()

    def _current(self, reservation):
        pair = self.admitted.get(reservation.reservation_id)
        return pair is not None and pair[1] == reservation

    def admit(self, workspace, command, *, timeout=10, maximum=65536):
        if self.profile is None:
            raise ExecutionError("POWERSHELL_PROBE_DISABLED")
        if not 0 < timeout <= 15 or not 1 <= maximum <= 65536:
            raise ValueError("Experiment limits exceeded")
        sequence = str(len(self.admitted) + 1)
        spec = ExecutionSpec(workspace.run_id, workspace.workspace_id, workspace.run_epoch,
            "call-" + sequence, "reservation-" + sequence, workspace.execution_workspace_ref,
            workspace.execution_policy_digest, self.profile.argv(command), ".", timeout, maximum,
            self.environment_profile_ref)
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch,
            spec.call_id, spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.admitted[spec.reservation_id] = (spec, reservation)
        return spec, reservation

    def _validate(self, spec, reservation):
        if self.profile is None:
            raise ExecutionError("POWERSHELL_PROBE_DISABLED")
        if self.admitted.get(spec.reservation_id) != (spec, reservation):
            raise ExecutionError("RESERVATION_MISMATCH")
        if reservation.spec_digest != execution_spec_digest(spec):
            raise ExecutionError("RESERVATION_MISMATCH")
        workspace = self._workspaces.get(spec.execution_workspace_ref)
        if workspace is None or any(getattr(workspace, name) != getattr(spec, name) for name in (
                "run_id", "workspace_id", "run_epoch", "execution_policy_digest")):
            raise ExecutionError("EXECUTION_BINDING_MISMATCH")
        root = _directory(Path(workspace.root))
        if _identity(root) != workspace.root_identity or Path(self.profile.executable).is_relative_to(root):
            raise ExecutionError("WORKSPACE_IDENTITY_CHANGED")
        return root


class PowerShellExperiment(unittest.TestCase):
    profile = None
    native_extensions = None

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)
        self.backend = _ExperimentBackend(self.profile, native_extensions=self.native_extensions)
        self.addCleanup(self.backend.close)
        self.workspace = self.backend.prepare(run_id="run-probe", workspace_id="workspace-probe",
            run_epoch=1, root=str(self.root), execution_policy_digest="a" * 64)

    def execute(self, command, **limits):
        spec, reservation = self.backend.admit(self.workspace, command, **limits)
        identity = self.backend.start(spec, reservation)
        observed = self.backend.wait(identity, 20)
        self.assertEqual(observed.state, "stopped")
        self.assertTrue(observed.tree_stopped and observed.writers_drained)
        self.assertEqual(observed.active_processes, 0)
        return identity, self.backend.collect(identity)

    def test_default_production_backend_still_refuses_shell(self):
        with WindowsExecutionBackend(verify_reservation=lambda _: True) as original:
            workspace = original.prepare(run_id="run-probe", workspace_id="workspace-probe",
                run_epoch=1, root=str(self.root), execution_policy_digest="a" * 64)
            spec, reservation = self.backend.admit(workspace, "[Console]::Write('unreachable')")
            with patch.object(original._api, "suspended_process", wraps=original._api.suspended_process) as start:
                with self.assertRaisesRegex(ExecutionError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
                    original.start(spec, reservation)
            start.assert_not_called()
            self.assertIn("shell", original.capabilities().unsupported)
        disabled = _ExperimentBackend(None)
        self.addCleanup(disabled.close)
        with self.assertRaisesRegex(ExecutionError, "POWERSHELL_PROBE_DISABLED"):
            disabled.admit(self.workspace, "[Console]::Write('unreachable')")

    def test_exact_command_and_reservation_cannot_be_changed_or_replayed(self):
        spec, reservation = self.backend.admit(self.workspace, "[Console]::Write('once')")
        for changed in (replace(spec, argv=self.profile.argv("[Console]::Write('changed')")),
                        replace(spec, cwd=".."), replace(spec, max_output_bytes=1)):
            with self.assertRaisesRegex(ExecutionError, "RESERVATION_MISMATCH"):
                self.backend.start(changed, reservation)
        identity = self.backend.start(spec, reservation)
        self.assertEqual(self.backend.wait(identity, 20).state, "stopped")
        self.assertEqual(self.backend.collect(identity).stdout, b"once")
        with self.assertRaisesRegex(ExecutionError, "RESERVATION_ALREADY_USED"):
            self.backend.start(spec, reservation)

    def test_wrong_binary_digest_is_rejected_without_launch(self):
        with patch.object(self.backend._api, "suspended_process", wraps=self.backend._api.suspended_process) as start:
            with self.assertRaisesRegex(ExecutionError, "POWERSHELL_PROBE_PROFILE_MISMATCH"):
                with replace(self.profile, sha256="0" * 64).hold():
                    self.execute("[IO.File]::WriteAllText('marker','bad')")
        start.assert_not_called()
        self.assertFalse((self.root / "marker").exists())

    def test_revoke_while_suspended_prevents_script_side_effect(self):
        spec, reservation = self.backend.admit(self.workspace, "[IO.File]::WriteAllText('marker','bad')")
        checks = []
        def verify(current):
            checks.append(current)
            return len(checks) == 1 and self.backend._current(current)
        self.backend._verify = verify
        with self.assertRaisesRegex(ExecutionError, "RESERVATION_NOT_CURRENT"):
            self.backend.start(spec, reservation)
        self.assertEqual(checks, [reservation, reservation])
        self.assertFalse((self.root / "marker").exists())

    def test_assignment_failure_never_runs_script(self):
        spec, reservation = self.backend.admit(self.workspace, "[IO.File]::WriteAllText('marker','bad')")
        with patch.object(self.backend._api.k, "AssignProcessToJobObject", return_value=0):
            with self.assertRaisesRegex(ExecutionError, "EXECUTION_START_FAILED"):
                self.backend.start(spec, reservation)
        self.assertFalse((self.root / "marker").exists())

    def test_quotes_unicode_and_shell_operators_preserve_exact_text(self):
        text = 'literal "quotes" $value; & | < > C:\\space path\\ \u4e2d\u6587'
        _, result = self.execute("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
                                "[Console]::Write('" + text + "')")
        self.assertEqual(result.stdout, text.encode())
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.observation.exit_code, 0)

    def test_parent_environment_is_not_inherited_and_prompt_does_not_wait(self):
        with patch.dict(os.environ, {"DEVFLOW_FAKE_SHELL_SECRET": "must-not-inherit"}):
            _, result = self.execute("[Console]::Write($null -eq [Environment]::GetEnvironmentVariable('DEVFLOW_FAKE_SHELL_SECRET'))")
        self.assertEqual(result.stdout, b"True")
        _, result = self.execute("Read-Host 'must not prompt'", timeout=5)
        self.assertNotEqual(result.observation.exit_code, 0)
        self.assertIsNone(result.observation.stop_reason)
        self.assertTrue(result.stderr)

    def test_exit_zero_does_not_imply_no_script_errors(self):
        for command, code, stdout, stderr in (
            ("exit 7", 7, b"", False),
            ("throw 'expected-probe-error'", 1, b"", True),
            ("Write-Error 'expected-probe-error';[Console]::Write('after')", 0, b"after", True),
        ):
            with self.subTest(command=command):
                _, result = self.execute(command)
                self.assertEqual(result.observation.exit_code, code)
                self.assertEqual(result.stdout, stdout)
                self.assertEqual(bool(result.stderr), stderr)
                self.assertIsNone(result.observation.stop_reason)

    def test_native_status_needs_extension_profile_and_explicit_script_propagation(self):
        executable = sys.executable.replace("'", "''")
        native = "& '" + executable + "' -I -S -c 'import sys;print(123);sys.exit(7)'"
        _, missing = self.execute(native + ";[Console]::Write('last:' + $LASTEXITCODE)")
        self.assertEqual((missing.observation.exit_code, missing.stdout, missing.stderr), (0, b"last:", b""))

        fixture = PowerShellExperiment()
        fixture.profile = self.profile
        fixture.native_extensions = ".EXE"
        try:
            fixture.setUp()
            self.assertNotEqual(fixture.workspace.environment_digest, self.workspace.environment_digest)
            self.assertNotIn("PATHEXT", fixture.backend._profiles["minimal.v1"])
            self.assertEqual(fixture.backend.environment_profile_ref, "powershell_exe_probe.v1")
            for tail, code, stdout in (
                ("", 1, b"123\r\n"),
                (";[Console]::Write('after:' + $LASTEXITCODE)", 0, b"123\r\nafter:7"),
                (";exit $LASTEXITCODE", 7, b"123\r\n"),
            ):
                with self.subTest(tail=tail):
                    _, result = fixture.execute(native + tail)
                    self.assertEqual(result.observation.exit_code, code)
                    self.assertEqual(result.stdout, stdout)
                    self.assertEqual(result.stderr, b"")
                    self.assertIsNone(result.observation.stop_reason)
        finally:
            self.assertTrue(fixture.doCleanups())

    def test_output_limit_and_timeout_keep_original_stop_facts(self):
        _, result = self.execute("[Console]::Out.Write('x' * 100000);[Console]::Error.Write('y' * 10000)", maximum=1024)
        self.assertEqual(len(result.stdout) + len(result.stderr), 1024)
        self.assertTrue(result.truncated)
        _, result = self.execute("[Threading.Thread]::Sleep(60000)", timeout=1)
        self.assertEqual(result.observation.stop_reason, "timeout")

    def test_exited_shell_parent_does_not_release_live_descendant(self):
        executable = self.profile.executable.replace("'", "''")
        command = ("$p=Start-Process -FilePath '" + executable + "' -ArgumentList "
            "'-NoLogo','-NoProfile','-NonInteractive','-Command','[Threading.Thread]::Sleep(60000)' "
            "-NoNewWindow -PassThru;[IO.File]::WriteAllText('child.pid',[string]$p.Id)")
        spec, reservation = self.backend.admit(self.workspace, command, timeout=15)
        identity = self.backend.start(spec, reservation)
        api = self.backend._api
        self.assertEqual(api.k.WaitForSingleObject(self.backend._record(identity).process, 10000), 0)
        observed = self.backend.inspect(identity)
        self.assertFalse(observed.tree_stopped)
        self.assertGreater(observed.active_processes, 0)
        pid = int((self.root / "child.pid").read_text())
        api.k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        api.k.OpenProcess.restype = wintypes.HANDLE
        handle = api.check(api.k.OpenProcess(0x100000 | 0x1000, False, pid))
        self.addCleanup(api.close, handle)
        created = api.creation_time(handle)
        self.assertEqual(api.k.WaitForSingleObject(handle, 0), 0x102)
        with self.assertRaisesRegex(ExecutionError, "EXECUTION_NOT_DRAINED"):
            self.backend.dispose(self.workspace.execution_workspace_ref)
        stopped = self.backend.stop(identity)
        self.assertTrue(stopped.tree_stopped and stopped.writers_drained)
        self.assertEqual(api.k.WaitForSingleObject(handle, 10000), 0)
        self.assertEqual(api.creation_time(handle), created)
        self.assertEqual(self.backend.collect(identity).observation, stopped)

    def test_unknown_observation_cannot_be_collected(self):
        identity, _ = self.execute("[Console]::Write('complete')")
        with patch.object(self.backend._api, "active_processes", side_effect=OSError("probe fault")):
            self.assertEqual(self.backend.inspect(identity).state, "unknown")
            with self.assertRaisesRegex(ExecutionError, "EXECUTION_NOT_DRAINED"):
                self.backend.collect(identity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--sha256", required=True)
    arguments = parser.parse_args()
    profile = PinnedInterpreter(arguments.executable, arguments.version, arguments.sha256)
    started = time.monotonic()
    with profile.hold() as binary:
        fixture = PowerShellExperiment()
        fixture.profile = profile
        fixture.setUp()
        try:
            _, output = fixture.execute("$PSVersionTable.PSVersion.ToString()")
            if output.stdout.decode("ascii").strip() != profile.version or output.stderr or output.observation.exit_code:
                raise ExecutionError("POWERSHELL_PROBE_VERSION_MISMATCH")
        finally:
            if not fixture.doCleanups():
                raise RuntimeError("Version probe cleanup failed")
        PowerShellExperiment.profile = profile
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(PowerShellExperiment))
    print(json.dumps({"profile": asdict(profile), "binary": binary, "tests": result.testsRun,
                      "successful": result.wasSuccessful(), "skipped": len(result.skipped),
                      "elapsed_seconds": round(time.monotonic() - started, 3)}))
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
