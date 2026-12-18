import asyncio
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from contracts.validation import validate
from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.infrastructure.workspace.git import GIT_ENVIRONMENT, GitObserver
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.tool_execution.ports import ExecutionError, ExecutionReservation, ExecutionSpec
from devflow.tools.executor import ExecutionControl
from devflow.tools.process import ForegroundProcessTool, GitObserveTool, SupervisedGitRunner


@unittest.skipUnless(os.name == "nt", "Real Windows foreground process tools")
class ProcessToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.committed = {}
        self.backend = WindowsExecutionBackend(
            verify_reservation=lambda reservation: self.committed.get(reservation.reservation_id) == reservation,
            environment_profiles={"git_observation_v1": GIT_ENVIRONMENT})
        self.addCleanup(self.backend.close)
        self.workspace = self.backend.prepare(run_id="run", workspace_id="workspace", run_epoch=1,
                                              root=self.temporary.name, execution_policy_digest="a" * 64)
        self.tool = ForegroundProcessTool(self.backend)
        self.control = ExecutionControl(time.monotonic() + 30, lambda: False)

    def arguments(self, program="print('hello')", **changes):
        return {"command": {"mode": "direct", "executable": sys.executable,
                            "argv": ["-c", program]}, "cwd": ".", "timeout_seconds": 10,
                "max_output_bytes": 1048576, **changes}

    def prepare(self, arguments=None):
        spec = self.tool.prepare(arguments or self.arguments(), self.workspace,
                                 call_id="call", reservation_id="reservation")
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
                                           spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[reservation.reservation_id] = reservation
        return spec, reservation

    async def execute(self, arguments=None):
        spec, reservation = self.prepare(arguments)
        return await self.tool.execute(spec, reservation, self.control)

    async def test_real_process_retains_raw_output_and_bound_evidence(self):
        facts = await self.execute(self.arguments("import sys; print('hello'); print('error', file=sys.stderr)"))
        self.assertEqual(facts.outcome, "succeeded")
        self.assertIsNone(facts.error_code)
        self.assertEqual(facts.stdout, b"hello\r\n")
        self.assertEqual(facts.stderr, b"error\r\n")
        self.assertTrue(facts.observation.tree_stopped)
        self.assertTrue(facts.observation.writers_drained)
        self.assertEqual(facts.observation.identity.call_id, "call")
        native = facts.native_observation()
        self.assertEqual(native.evidence["stdout_sha256"], hashlib.sha256(facts.stdout).hexdigest())

    async def test_nonzero_exit_does_not_claim_success(self):
        facts = await self.execute(self.arguments("raise SystemExit(7)"))
        self.assertEqual(facts.outcome, "failed")
        self.assertEqual(facts.error_code, "PROCESS_EXIT_NONZERO")
        self.assertEqual(facts.observation.exit_code, 7)

    async def test_cancel_after_start_drains_tree_before_return(self):
        spec, reservation = self.prepare(self.arguments("import time; time.sleep(60)"))
        started = asyncio.Event()
        loop = asyncio.get_running_loop()
        original_start = self.backend.start

        def start(*args):
            identity = original_start(*args)
            loop.call_soon_threadsafe(started.set)
            return identity

        with patch.object(self.backend, "start", side_effect=start):
            task = asyncio.create_task(self.tool.execute(spec, reservation, self.control))
            await asyncio.wait_for(started.wait(), 5)
            task.cancel()
            facts = await asyncio.wait_for(task, 10)
        self.assertEqual(facts.outcome, "cancelled")
        self.assertTrue(facts.observation.tree_stopped)
        self.assertTrue(facts.observation.writers_drained)
        self.assertEqual(facts.observation.active_processes, 0)

    async def test_timeout_stops_process_and_is_failed_not_cancelled(self):
        facts = await self.execute(self.arguments("import time; time.sleep(60)", timeout_seconds=1))
        self.assertEqual(facts.outcome, "failed")
        self.assertEqual(facts.error_code, "TOOL_TIMEOUT")
        self.assertTrue(facts.observation.tree_stopped)

    async def test_unknown_stop_is_preserved_and_never_collected(self):
        spec, reservation = self.prepare(self.arguments("import time; time.sleep(60)"))
        original_inspect = self.backend.inspect
        original_stop = self.backend.stop

        def inspect(identity):
            return replace(original_inspect(identity), state="unknown", tree_stopped=False)

        def stop(identity):
            original_stop(identity)
            return replace(original_inspect(identity), state="unknown", tree_stopped=False)

        with patch.object(self.backend, "inspect", side_effect=inspect), \
                patch.object(self.backend, "stop", side_effect=stop), \
                patch.object(self.backend, "collect", side_effect=AssertionError("Must not collect unknown")):
            facts = await self.tool.execute(spec, reservation, self.control)
        self.assertEqual(facts.outcome, "unknown")
        self.assertEqual(facts.error_code, "EXECUTION_STOP_UNVERIFIED")
        self.assertFalse(facts.observation.tree_stopped)
        self.assertEqual(facts.stdout, b"")

    async def test_start_failure_is_not_assumed_to_mean_no_side_effects(self):
        spec, reservation = self.prepare()
        with patch.object(self.backend, "start", side_effect=ExecutionError("EXECUTION_START_FAILED")):
            facts = await self.tool.execute(spec, reservation, self.control)
        self.assertEqual(facts.outcome, "unknown")
        self.assertIsNone(facts.observation)

    async def test_invalid_started_identity_drains_the_original_windows_reservation(self):
        spec, reservation = self.prepare(self.arguments("import time; time.sleep(60)"))
        start = self.backend.start
        identities = []

        def invalid_identity(*args):
            identity = start(*args)
            identities.append(identity)
            return replace(identity, backend_id="different-backend")

        with patch.object(self.backend, "start", side_effect=invalid_identity), \
             patch.object(self.backend, "stop_reservation", wraps=self.backend.stop_reservation) as cleanup, \
             patch.object(self.backend, "stop", wraps=self.backend.stop) as stop:
            facts = await self.tool.execute(spec, reservation, self.control)
        cleanup.assert_called_once_with(spec.reservation_id)
        stop.assert_called_once_with(identities[0])
        self.assertEqual(facts.outcome, "failed")
        self.assertEqual(facts.error_code, "PROCESS_IDENTITY_MISMATCH")
        self.assertEqual(facts.observation.identity, identities[0])
        self.assertEqual(self.backend.inspect(identities[0]), facts.observation)
        self.assertTrue(facts.observation.tree_stopped)
        self.assertTrue(facts.observation.writers_drained)
        self.assertEqual(facts.observation.active_processes, 0)

    async def test_raw_and_text_output_limits_are_both_reported(self):
        facts = await self.execute(self.arguments("import sys; sys.stdout.buffer.write(b'x'*200000)",
                                                 max_output_bytes=100000))
        self.assertEqual(len(facts.stdout), 100000)
        self.assertTrue(facts.truncated)
        native = facts.native_observation()
        self.assertEqual(len(native.data["stdout"]), 65536)
        self.assertTrue(native.truncated)

    async def test_text_projection_truncation_without_backend_truncation(self):
        facts = await self.execute(self.arguments("import sys; sys.stdout.buffer.write(b'x'*70000)"))
        self.assertFalse(facts.truncated)
        self.assertTrue(facts.native_observation().truncated)

    async def test_changed_spec_does_not_reuse_reservation(self):
        spec, reservation = self.prepare()
        with patch.object(self.backend, "start", side_effect=AssertionError("Must not launch")):
            with self.assertRaisesRegex(ExecutionError, "RESERVATION_MISMATCH"):
                await self.tool.execute(replace(spec, argv=(sys.executable, "-c", "pass")), reservation, self.control)

    async def test_forged_output_identity_is_unknown(self):
        spec, reservation = self.prepare()
        original_collect = self.backend.collect

        def collect(identity):
            output = original_collect(identity)
            forged = replace(output.observation.identity, call_id="another-call")
            return replace(output, observation=replace(output.observation, identity=forged))

        with patch.object(self.backend, "collect", side_effect=collect):
            facts = await self.tool.execute(spec, reservation, self.control)
        self.assertEqual(facts.outcome, "unknown")
        self.assertEqual(facts.stdout, b"")

    async def test_shell_and_relative_executable_are_explicitly_unavailable(self):
        shell = {"mode": "shell", "interpreter": "pwsh", "interpreter_version": "7.5", "command_text": "echo hi"}
        with self.assertRaisesRegex(ExecutionError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            self.prepare(self.arguments(command=shell))
        with self.assertRaisesRegex(ExecutionError, "EXECUTABLE_UNSUPPORTED"):
            self.prepare(self.arguments(command={"mode": "direct", "executable": "python.exe", "argv": []}))


@unittest.skipUnless(os.name == "nt" and shutil.which("git"), "Real Windows Git process tools")
class GitToolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.git = shutil.which("git")
        self.committed = {}
        self.backend = WindowsExecutionBackend(
            verify_reservation=lambda reservation: self.committed.get(reservation.reservation_id) == reservation,
            environment_profiles={"git_observation_v1": GIT_ENVIRONMENT})
        self.addCleanup(self.backend.close)
        self.workspace = self.backend.prepare(run_id="run", workspace_id="workspace", run_epoch=1,
                                              root=str(self.root), execution_policy_digest="a" * 64)
        self.process = ForegroundProcessTool(self.backend)
        self.sequence = 0
        self.runner = SupervisedGitRunner(self.process, self.workspace, reserve=self.reserve, checkpoint=lambda: None)
        self.observer = GitObserver(WindowsWorkspace(self.root), executable=self.git,
                                    executable_sha256=hashlib.sha256(Path(self.git).read_bytes()).hexdigest(),
                                    runner=self.runner)
        self.tool = GitObserveTool(self.observer, checkpoint=lambda: None)
        self.git_command("init")
        self.git_command("config", "user.name", "Tests")
        self.git_command("config", "user.email", "tests@example.invalid")

    def git_command(self, *args):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_ENVIRONMENT)
        subprocess.run([self.git, *args], cwd=self.root, env=env, capture_output=True, check=True)

    def reserve(self, command, workspace):
        self.sequence += 1
        spec = ExecutionSpec(workspace.run_id, workspace.workspace_id, workspace.run_epoch,
                             f"call-{self.sequence}", f"reservation-{self.sequence}",
                             workspace.execution_workspace_ref, workspace.execution_policy_digest,
                             command.argv, timeout_seconds=command.timeout_seconds,
                             max_output_bytes=command.max_output_bytes,
                             environment_profile_ref=command.environment_profile)
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
                                           spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[reservation.reservation_id] = reservation
        return spec, reservation

    def test_unborn_repository_head_is_an_observation(self):
        result = self.tool.observe({"observation": "head", "paths": [], "max_output_bytes": 4096})
        self.assertIsNone(result.data["head"])
        self.assertFalse(result.truncated)
        validate("tools.schema.json#/$defs/GitObserveData", result.data)

    def test_dirty_user_content_and_index_are_preserved(self):
        file = self.root / "file.txt"
        file.write_bytes(b"base\n")
        self.git_command("add", "file.txt")
        self.git_command("commit", "-m", "baseline")
        file.write_bytes(b"user staged\n")
        self.git_command("add", "file.txt")
        file.write_bytes(b"user unstaged\n")
        (self.root / "untracked.txt").write_bytes(b"untracked\n")
        index = (self.root / ".git/index").read_bytes()
        for operation in ("status", "diff_worktree", "diff_index", "head"):
            result = self.tool.observe({"observation": operation, "paths": [], "max_output_bytes": 4096})
            validate("tools.schema.json#/$defs/GitObserveData", result.data)
            self.assertEqual(result.evidence["index_before_sha256"], result.evidence["index_after_sha256"])
            self.assertEqual((self.root / ".git/index").read_bytes(), index)
            self.assertEqual(file.read_bytes(), b"user unstaged\n")

    def test_reserved_git_command_cannot_change_the_profile(self):
        original = self.runner._reserve

        def reserve(command, workspace):
            spec, reservation = original(command, workspace)
            return replace(spec, environment_profile_ref="minimal.v1"), reservation

        self.runner._reserve = reserve
        with patch.object(self.backend, "start", side_effect=AssertionError("Must not launch")):
            with self.assertRaisesRegex(ExecutionError, "RESERVATION_MISMATCH"):
                self.tool.observe({"observation": "status", "paths": [], "max_output_bytes": 4096})


if __name__ == "__main__":
    unittest.main()
