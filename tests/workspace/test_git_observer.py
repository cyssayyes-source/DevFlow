from dataclasses import replace
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid

from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.infrastructure.workspace.git import GIT_ENVIRONMENT, GitCommandResult, GitObserver
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.tool_execution.ports import ExecutionReservation, ExecutionSpec
from devflow.runtime.ports.workspace import WorkspaceError


@unittest.skipUnless(os.name == "nt" and shutil.which("git"), "Real Windows Git tests")
class GitObserverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git = str(Path(shutil.which("git")).resolve())
        self.git_command("init")
        self.git_command("config", "user.name", "Acceptance")
        self.git_command("config", "user.email", "acceptance@example.invalid")
        (self.root / "file.txt").write_bytes(b"base\n")
        self.git_command("add", "file.txt")
        self.git_command("commit", "-m", "baseline")
        self.committed = {}
        self.backend = WindowsExecutionBackend(
            verify_reservation=lambda reservation: self.committed.get(reservation.reservation_id) == reservation,
            environment_profiles={"git_observation_v1": GIT_ENVIRONMENT})
        self.addCleanup(self.backend.close)
        self.execution = self.backend.prepare(run_id="run-test", workspace_id="workspace-test", run_epoch=1,
                                             root=str(self.root), execution_policy_digest="a" * 64)
        self.commands = []
        self.observer = GitObserver(WindowsWorkspace(self.root), executable=self.git,
                                    executable_sha256=hashlib.sha256(Path(self.git).read_bytes()).hexdigest(),
                                    runner=self.run_reserved_command)

    def git_command(self, *args):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_ENVIRONMENT)
        return subprocess.run([self.git, *args], cwd=self.root, env=env, check=True, capture_output=True).stdout

    def run_reserved_command(self, command):
        self.commands.append(command)
        identity = uuid.uuid4().hex
        spec = ExecutionSpec("run-test", "workspace-test", 1, "call-" + identity, "reservation-" + identity,
                             self.execution.execution_workspace_ref, "a" * 64, command.argv,
                             timeout_seconds=command.timeout_seconds, max_output_bytes=command.max_output_bytes,
                             environment_profile_ref=command.environment_profile)
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
                                           spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[reservation.reservation_id] = reservation
        process = self.backend.start(spec, reservation)
        self.backend.wait(process, command.timeout_seconds + 5)
        output = self.backend.collect(process)
        observation = output.observation
        return GitCommandResult(output.stdout, output.stderr, observation.exit_code,
                                observation.tree_stopped, observation.writers_drained, output.truncated)

    def test_dirty_status_and_diff_preserve_index_and_files(self):
        file = self.root / "file.txt"
        file.write_bytes(b"user staged\n")
        self.git_command("add", "file.txt")
        file.write_bytes(b"user unstaged\n")
        (self.root / "untracked.txt").write_bytes(b"untracked\n")
        index_before = (self.root / ".git/index").read_bytes()
        for operation in ("status", "diff_worktree", "diff_index", "head"):
            with self.subTest(operation=operation):
                observed = self.observer.observe(operation)
                self.assertEqual(observed.index_before_sha256, observed.index_after_sha256)
                self.assertEqual((self.root / ".git/index").read_bytes(), index_before)
                self.assertEqual(file.read_bytes(), b"user unstaged\n")
                self.assertFalse(observed.truncated)
                self.assertEqual(len(observed.head), 40)

    def test_execution_configuration_rejected_before_git_runs(self):
        original = (self.root / ".git/config").read_bytes()
        marker = self.root / "executed-marker.txt"
        malicious = 'cmd /d /c "echo unsafe>' + str(marker) + '"'
        cases = [
            ("core.fsmonitor", malicious), ("diff.external", malicious),
            ("diff.inject.textconv", malicious), ("core.pager", malicious),
            ("include.path", str(self.root / "included.config")),
            ("filter.inject.clean", malicious),
        ]
        (self.root / "included.config").write_text('[core]\nfsmonitor = ' + malicious, encoding="utf-8")
        (self.root / ".gitattributes").write_text("*.txt diff=inject filter=inject\n", encoding="utf-8")
        for key, value in cases:
            with self.subTest(key=key):
                (self.root / ".git/config").write_bytes(original)
                self.git_command("config", "--local", key, value)
                before = len(self.commands)
                with self.assertRaises(WorkspaceError) as raised:
                    self.observer.observe("diff_worktree")
                self.assertEqual(raised.exception.code, "GIT_PROFILE_UNSUPPORTED")
                self.assertEqual(len(self.commands), before)
                self.assertFalse(marker.exists())

    def test_head_output_slice_reports_truncation(self):
        expected_head = self.git_command("rev-parse", "HEAD").decode("ascii").strip()
        observed = self.observer.observe("head", max_output_bytes=1)
        self.assertEqual(observed.output, expected_head[:1])
        self.assertEqual(observed.head, expected_head)
        self.assertTrue(observed.truncated)

    def test_runner_truncation_is_preserved(self):
        (self.root / "untracked.txt").write_bytes(b"untracked\n")
        observed = self.observer.observe("status", max_output_bytes=1)
        self.assertEqual(len(observed.output.encode("utf-8")), 1)
        self.assertTrue(observed.truncated)

    def test_environment_injection_ignored(self):
        from unittest.mock import patch
        marker = self.root / "inherited-marker.txt"
        with patch.dict(os.environ, {"GIT_EXTERNAL_DIFF": f'cmd /c echo unsafe>{marker}',
                                     "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsmonitor",
                                     "GIT_CONFIG_VALUE_0": f'cmd /c echo unsafe>{marker}',
                                     "PAGER": f'cmd /c echo unsafe>{marker}'}):
            (self.root / "file.txt").write_bytes(b"changed\n")
            result = self.observer.observe("diff_worktree")
        self.assertIn("changed", result.output)
        self.assertFalse(marker.exists())

    def test_external_git_metadata_is_rejected(self):
        (self.root / ".git/objects/info/alternates").write_text(str(self.root.parent), encoding="utf-8")
        with self.assertRaises(WorkspaceError):
            self.observer.observe("status")
        self.assertEqual(self.commands, [])

    def test_worktree_junction_rejected_before_git_runs(self):
        with tempfile.TemporaryDirectory() as outside:
            junction = self.root / "outside"
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(junction), outside],
                           check=True, capture_output=True)
            try:
                with self.assertRaises(WorkspaceError):
                    self.observer.observe("status")
                self.assertEqual(self.commands, [])
            finally:
                junction.rmdir()

    def test_unverified_stop_never_accepted(self):
        self.observer.runner = lambda command: GitCommandResult(b"", b"", 0, False, True)
        with self.assertRaises(WorkspaceError) as raised:
            self.observer.observe("status")
        self.assertEqual(raised.exception.code, "GIT_STOP_UNVERIFIED")

    def test_malformed_runner_facts_refuse_each_command_boundary(self):
        results = (
            GitCommandResult(b"git version 2.53.0.windows.1\n", b"", 0, True, True),
            GitCommandResult(b"a" * 40 + b"\n", b"", 0, True, True),
            GitCommandResult(b"?? untracked.txt\0", b"", 0, True, True),
        )
        invalid = (
            ({"tree_stopped": "not-stopped"}, "GIT_STOP_UNVERIFIED"),
            ({"tree_stopped": 1}, "GIT_STOP_UNVERIFIED"),
            ({"writers_drained": "not-drained"}, "GIT_STOP_UNVERIFIED"),
            ({"writers_drained": 1}, "GIT_STOP_UNVERIFIED"),
            ({"exit_code": False}, "GIT_STOP_UNVERIFIED"),
            ({"exit_code": True}, "GIT_STOP_UNVERIFIED"),
            ({"exit_code": 0.0}, "GIT_STOP_UNVERIFIED"),
            ({"exit_code": -1}, "GIT_STOP_UNVERIFIED"),
            ({"exit_code": 0x100000000}, "GIT_STOP_UNVERIFIED"),
            ({"stdout": bytearray(b"mutable")}, "GIT_OBSERVATION_FAILED"),
            ({"stdout": "text"}, "GIT_OBSERVATION_FAILED"),
            ({"stderr": bytearray()}, "GIT_OBSERVATION_FAILED"),
            ({"stderr": None}, "GIT_OBSERVATION_FAILED"),
            ({"truncated": 0}, "GIT_OBSERVATION_FAILED"),
            ({"truncated": "false"}, "GIT_OBSERVATION_FAILED"),
        )
        for stage in range(len(results)):
            for changes, code in invalid:
                with self.subTest(stage=stage, changes=changes):
                    calls = []

                    def malformed(command):
                        index = len(calls)
                        calls.append(command)
                        result = results[index]
                        return replace(result, **changes) if index == stage else result

                    self.observer.runner = malformed
                    with self.assertRaises(WorkspaceError) as raised:
                        self.observer.observe("status")
                    self.assertEqual(raised.exception.code, code)
                    self.assertEqual(len(calls), stage + 1)

    def test_runner_result_requires_the_declared_fact_type(self):
        self.observer.runner = lambda command: {"stdout": b"", "stderr": b"", "exit_code": 0,
            "tree_stopped": True, "writers_drained": True, "truncated": False}
        with self.assertRaises(WorkspaceError) as raised:
            self.observer.observe("status")
        self.assertEqual(raised.exception.code, "GIT_OBSERVATION_FAILED")

    def test_pinned_executable_hash_mismatch_refuses_commands(self):
        self.observer.executable_sha256 = "0" * 64
        with self.assertRaises(WorkspaceError):
            self.observer.observe("status")
        self.assertEqual(self.commands, [])


if __name__ == "__main__":
    unittest.main()
