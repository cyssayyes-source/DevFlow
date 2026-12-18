import asyncio
from contextlib import contextmanager, ExitStack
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

from contracts.validation import ContractError
from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.infrastructure.workspace.git import GIT_ENVIRONMENT, GitObserver
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.tool_execution.ports import ExecutionReservation, ExecutionSpec
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.executor import ExecutionControl
from devflow.tools.process import ForegroundProcessTool, SupervisedGitRunner
from devflow.tools.terminal import ExecuteShellTool, GitTools, _status_entries
from devflow.tools.terminal_contracts import terminal_input_schema, terminal_output_schema, validate_terminal_arguments
from devflow.tools.validation import SchemaCatalog


class TerminalContractTests(unittest.TestCase):
    def test_integral_float_limits_do_not_enter_terminal_or_git_observation(self):
        for tool, arguments in (
            ("execute_shell", {"command": {"mode": "direct", "executable": sys.executable, "argv": []},
                "cwd": ".", "timeout_seconds": 10, "max_output_bytes": 1024}),
            ("git_status", {"paths": [], "max_entries": 10, "max_output_bytes": 1024}),
            ("git_diff", {"comparison": "worktree", "paths": ["file.txt"], "max_output_bytes": 1024})):
            for key in ("timeout_seconds", "max_output_bytes", "max_entries"):
                if key in arguments:
                    with self.subTest(tool=tool, key=key), self.assertRaises(ContractError) as rejected:
                        validate_terminal_arguments(tool, {**arguments, key: float(arguments[key])})
                    self.assertEqual(rejected.exception.code, "TOOL_SCHEMA_VALIDATION_FAILED")

    def test_background_environment_and_ambiguous_commands_are_rejected(self):
        arguments = {"command": {"mode": "direct", "executable": sys.executable, "argv": []},
                     "cwd": ".", "timeout_seconds": 10, "max_output_bytes": 1024}
        validate_terminal_arguments("execute_shell", arguments)
        for changed in ({**arguments, "background": True}, {**arguments, "environment": {}},
                        {**arguments, "command": {**arguments["command"], "command_text": "echo hi"}},
                        {**arguments, "cwd": "../outside"}, {**arguments, "timeout_seconds": True}):
            with self.subTest(arguments=changed), self.assertRaises((ContractError, WorkspaceError)):
                validate_terminal_arguments("execute_shell", changed)

    def test_git_paths_are_exact_bounded_and_case_aliases_are_rejected(self):
        for paths in ([], ["../outside"], ["File", "file"], ["-c x"]):
            arguments = {"comparison": "worktree", "paths": paths, "max_output_bytes": 1024}
            if paths == ["-c x"]:
                validate_terminal_arguments("git_diff", arguments)
            else:
                with self.subTest(paths=paths), self.assertRaises((ContractError, WorkspaceError)):
                    validate_terminal_arguments("git_diff", arguments)

    def test_input_proposals_compile_without_weakening_schema_subset(self):
        from tests.tools.test_harness import MemoryArtifacts
        artifacts = MemoryArtifacts()
        catalog = SchemaCatalog(artifacts.read)
        for name in ("git_status", "git_diff", "execute_shell"):
            for document in (terminal_input_schema(name), terminal_output_schema(name)):
                reference = artifacts.put(document)
                catalog.compile({"schema_id": document["$id"], "sha256": reference["sha256"],
                                 "document_ref": reference})
        copied = terminal_input_schema("git_status")
        copied["properties"].clear()
        self.assertTrue(terminal_input_schema("git_status")["properties"])

    def test_nul_status_preserves_rename_order_and_rejects_incomplete_records(self):
        entries = _status_entries("R  new name.py\x00old name.py\x00?? untracked.py\x00", lambda: None)
        self.assertEqual(entries[0]["path"], "new name.py")
        self.assertEqual(entries[0]["original_path"], "old name.py")
        self.assertTrue(entries[0]["staged"])
        self.assertTrue(entries[1]["untracked"])
        for malformed in ("?? missing-null", "R  missing-source\x00", "xx file\x00", "?? ../escape\x00"):
            with self.subTest(output=malformed), self.assertRaises(WorkspaceError):
                _status_entries(malformed, lambda: None)


@unittest.skipUnless(os.name == "nt", "Real Windows named foreground tools")
class NamedForegroundTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.committed = {}
        self.backend = WindowsExecutionBackend(
            verify_reservation=lambda reservation: self.committed.get(reservation.reservation_id) == reservation)
        self.addCleanup(self.backend.close)
        self.workspace = self.backend.prepare(run_id="run", workspace_id="workspace", run_epoch=1,
            root=self.temporary.name, execution_policy_digest="a" * 64)
        self.tool = ExecuteShellTool(ForegroundProcessTool(self.backend))

    def prepare(self, program="print('named foreground')", **changes):
        arguments = {"command": {"mode": "direct", "executable": sys.executable,
            "argv": ["-c", program]}, "cwd": ".", "timeout_seconds": 10,
            "max_output_bytes": 1024, **changes}
        spec = self.tool.prepare(arguments, self.workspace, call_id="call", reservation_id="reservation")
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
            spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[reservation.reservation_id] = reservation
        return spec, reservation

    async def test_real_foreground_uses_exact_reservation_and_stop_evidence(self):
        spec, reservation = self.prepare()
        facts = await self.tool.execute(spec, reservation, ExecutionControl(time.monotonic() + 20, lambda: False))
        self.assertEqual(facts.outcome, "succeeded")
        self.assertEqual(facts.stdout, b"named foreground\r\n")
        self.assertEqual(facts.spec_digest, execution_spec_digest(spec))
        self.assertTrue(facts.observation.tree_stopped)
        self.assertTrue(facts.observation.writers_drained)
        self.assertEqual(facts.observation.active_processes, 0)

    async def test_timeout_and_cancel_drain_original_process(self):
        spec, reservation = self.prepare("import time; time.sleep(60)", timeout_seconds=1)
        facts = await self.tool.execute(spec, reservation, ExecutionControl(time.monotonic() + 10, lambda: False))
        self.assertEqual((facts.outcome, facts.error_code), ("failed", "TOOL_TIMEOUT"))
        self.assertTrue(facts.observation.tree_stopped)
        self.assertTrue(facts.observation.writers_drained)

    async def test_cancel_signals_and_waits_for_real_tree_stop(self):
        spec, reservation = self.prepare("import time; time.sleep(60)")
        task = asyncio.create_task(self.tool.execute(spec, reservation,
            ExecutionControl(time.monotonic() + 20, lambda: False)))
        await asyncio.sleep(0.1)
        task.cancel()
        facts = await task
        self.assertEqual((facts.outcome, facts.error_code), ("cancelled", "TOOL_CANCELLED"))
        self.assertTrue(facts.observation.tree_stopped)
        self.assertTrue(facts.observation.writers_drained)

    async def test_changed_argv_cannot_reuse_original_reservation(self):
        spec, reservation = self.prepare()
        with patch.object(self.backend, "start", side_effect=AssertionError("Changed command must not start")):
            with self.assertRaisesRegex(Exception, "RESERVATION_MISMATCH"):
                await self.tool.execute(replace(spec, argv=(sys.executable, "-c", "pass")), reservation,
                    ExecutionControl(time.monotonic() + 20, lambda: False))


@unittest.skipUnless(os.name == "nt" and shutil.which("git"), "Real Windows named Git tools")
class NamedGitTests(unittest.TestCase):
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
        self.sequence = 0
        runner = SupervisedGitRunner(ForegroundProcessTool(self.backend), self.workspace,
            reserve=self.reserve, checkpoint=lambda: None)
        self.observer = GitObserver(WindowsWorkspace(self.root), executable=self.git,
            executable_sha256=hashlib.sha256(Path(self.git).read_bytes()).hexdigest(), runner=runner)
        self.tool = GitTools(self.observer, access_guard=lambda path, operation: path != "secret.txt",
                             checkpoint=lambda: None)
        self.git_command("init")
        self.git_command("config", "user.name", "Tests")
        self.git_command("config", "user.email", "tests@example.invalid")

    def git_command(self, *args):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_ENVIRONMENT)
        return subprocess.run([self.git, *args], cwd=self.root, env=env, capture_output=True, check=True)

    def trusted_fixture_scope(self):
        fixture = self

        class Scope:
            @contextmanager
            def hold(self, comparison, paths):
                # This fixture owns a known loose-ref repository. Production C
                # must supply its own versioned, supervised scope implementation.
                with ExitStack() as held:
                    head = held.enter_context(fixture.observer.workspace.locked_file(".git/HEAD"))
                    if not head.startswith(b"ref: refs/heads/"):
                        raise AssertionError("Fixture requires a loose branch reference")
                    reference = head.decode("ascii").strip()[5:]
                    held.enter_context(fixture.observer.workspace.locked_file(".git/" + reference))
                    held.enter_context(fixture.observer.workspace.locked_file(".git/index"))
                    index_paths = fixture.git_command("ls-files", "-z", "--", *paths).stdout.split(b"\x00")[:-1]
                    head_paths = fixture.git_command("ls-tree", "-rz", "--name-only", "HEAD", "--", *paths).stdout.split(b"\x00")[:-1]
                    allowed = {path.encode("utf-8") for path in paths}
                    if not set(index_paths) <= allowed or not set(head_paths) <= allowed:
                        raise WorkspaceError("GIT_DIFF_SCOPE_UNVERIFIED", "Historical directory pathspec is not one file.")
                    yield

        return Scope()

    def reserve(self, command, workspace):
        self.sequence += 1
        spec = ExecutionSpec(workspace.run_id, workspace.workspace_id, workspace.run_epoch,
            f"call-{self.sequence}", f"reservation-{self.sequence}", workspace.execution_workspace_ref,
            workspace.execution_policy_digest, command.argv, timeout_seconds=command.timeout_seconds,
            max_output_bytes=command.max_output_bytes, environment_profile_ref=command.environment_profile)
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
            spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[reservation.reservation_id] = reservation
        return spec, reservation

    def test_status_retains_staged_unstaged_untracked_and_coverage(self):
        (self.root / "tracked.txt").write_bytes(b"before\n")
        self.git_command("add", "tracked.txt")
        self.git_command("commit", "-m", "initial")
        (self.root / "tracked.txt").write_bytes(b"staged\n")
        self.git_command("add", "tracked.txt")
        (self.root / "tracked.txt").write_bytes(b"unstaged\n")
        (self.root / "untracked.txt").write_bytes(b"new\n")
        (self.root / "secret.txt").write_bytes(b"private\n")
        result = self.tool.git_status({"paths": [], "max_entries": 100, "max_output_bytes": 65536})
        entries = {entry["path"]: entry for entry in result.data["entries"]}
        self.assertTrue(entries["tracked.txt"]["staged"])
        self.assertTrue(entries["tracked.txt"]["unstaged"])
        self.assertTrue(entries["untracked.txt"]["untracked"])
        self.assertNotIn("secret.txt", entries)
        self.assertEqual(result.data["coverage"], {"complete": False, "excluded_entries": 1, "omitted_entries": 0})
        self.assertEqual(result.evidence["index_before_sha256"], result.evidence["index_after_sha256"])
        self.assertEqual(len(result.data["head"]), 40)
        limited = self.tool.git_status({"paths": ["tracked.txt", "untracked.txt"], "max_entries": 1, "max_output_bytes": 65536})
        self.assertEqual(limited.data["coverage"]["omitted_entries"], 1)
        self.assertTrue(limited.truncated)

    def test_diff_retains_raw_bytes_comparison_and_validated_artifact(self):
        (self.root / "tracked.txt").write_bytes(b"before\n")
        self.git_command("add", "tracked.txt")
        self.git_command("commit", "-m", "initial")
        (self.root / "tracked.txt").write_bytes(b"staged\n")
        self.git_command("add", "tracked.txt")
        (self.root / "tracked.txt").write_bytes(b"unstaged\n")
        tool = GitTools(self.observer, access_guard=lambda path, operation: path == "tracked.txt",
                        checkpoint=lambda: None, diff_scope=self.trusted_fixture_scope())
        for comparison, removed, added in (("worktree", b"-staged", b"+unstaged"), ("index", b"-before", b"+staged")):
            with self.subTest(comparison=comparison):
                facts = tool.git_diff({"comparison": comparison, "paths": ["tracked.txt"], "max_output_bytes": 65536})
                self.assertIn(removed, facts.raw_diff)
                self.assertIn(added, facts.raw_diff)
                reference = {"artifact_id": "diff", "sha256": hashlib.sha256(facts.raw_diff).hexdigest(),
                             "size_bytes": len(facts.raw_diff), "classification": "restricted_raw"}
                observed = facts.native_observation(reference)
                self.assertEqual(observed.data["base_kind"], "index" if comparison == "worktree" else "head")
                self.assertFalse(observed.truncated)
                with self.assertRaises(WorkspaceError):
                    facts.native_observation({**reference, "sha256": "0" * 64})
                with self.assertRaises(WorkspaceError):
                    facts.native_observation({**reference, "classification": "redacted_projection"})

    def test_diff_denies_content_before_git_or_directory_scan(self):
        with patch.object(self.observer, "observe", side_effect=AssertionError("No Git after access refusal")):
            with self.assertRaisesRegex(WorkspaceError, "not authorized"):
                self.tool.git_diff({"comparison": "worktree", "paths": ["secret.txt"], "max_output_bytes": 1024})
        (self.root / "directory").mkdir()
        with patch.object(self.observer, "observe", side_effect=AssertionError("No directory-wide content reads")):
            with self.assertRaisesRegex(WorkspaceError, "exact file paths"):
                self.tool.git_diff({"comparison": "worktree", "paths": ["directory"], "max_output_bytes": 1024})

    def test_guard_callback_cannot_replace_the_validated_status_arguments(self):
        (self.root / "public.txt").write_bytes(b"public\n")
        (self.root / "secret.txt").write_bytes(b"private\n")
        arguments = {"paths": ["public.txt"], "max_entries": 100, "max_output_bytes": 65536}

        def mutate_original(path, operation):
            arguments["paths"][:] = ["secret.txt"]
            arguments["max_output_bytes"] = 1
            return path == "public.txt"

        tool = GitTools(self.observer, access_guard=mutate_original, checkpoint=lambda: None)
        result = tool.git_status(arguments)
        self.assertEqual([entry["path"] for entry in result.data["entries"]], ["public.txt"])
        self.assertEqual(result.evidence["paths"], ["public.txt"])

    def test_guard_callback_cannot_replace_the_validated_diff_arguments(self):
        for name in ("public.txt", "secret.txt"):
            (self.root / name).write_bytes(b"before\n")
        self.git_command("add", "public.txt", "secret.txt")
        self.git_command("commit", "-m", "tracked scope")
        (self.root / "public.txt").write_bytes(b"public change\n")
        (self.root / "secret.txt").write_bytes(b"private change\n")
        arguments = {"comparison": "worktree", "paths": ["public.txt"], "max_output_bytes": 65536}

        def mutate_original(path, operation):
            arguments["paths"][:] = ["secret.txt"]
            arguments["comparison"] = "index"
            arguments["max_output_bytes"] = 1
            return path == "public.txt"

        tool = GitTools(self.observer, access_guard=mutate_original, checkpoint=lambda: None,
                        diff_scope=self.trusted_fixture_scope())
        facts = tool.git_diff(arguments)
        self.assertEqual(facts.paths, ("public.txt",))
        self.assertEqual(facts.comparison, "worktree")
        self.assertIn(b"+public change", facts.raw_diff)
        self.assertNotIn(b"private change", facts.raw_diff)

    def test_deleted_directory_is_rejected_before_its_descendant_content_is_read(self):
        (self.root / "removed").mkdir()
        secret = b"private historical descendant\n"
        (self.root / "removed" / "secret.txt").write_bytes(secret)
        self.git_command("add", "removed/secret.txt")
        self.git_command("commit", "-m", "tracked directory")
        shutil.rmtree(self.root / "removed")
        baseline = self.observer.observe("diff_worktree", ("removed",), max_output_bytes=65536)
        self.assertIn(secret.strip().decode(), baseline.output)
        with patch.object(self.observer, "observe", side_effect=AssertionError("No diff reads for missing target")) as observe:
            with self.assertRaises(WorkspaceError) as rejected:
                self.tool.git_diff({"comparison": "worktree", "paths": ["removed"], "max_output_bytes": 65536})
        self.assertEqual(rejected.exception.code, "GIT_DIFF_SCOPE_UNVERIFIED")
        observe.assert_not_called()
        self.assertEqual(self.git_command("show", "HEAD:removed/secret.txt").stdout, secret)
        self.assertFalse((self.root / "removed").exists())

    def test_existing_file_cannot_prove_historical_directory_scope(self):
        (self.root / "replaced").mkdir()
        secret = b"private historical directory\n"
        (self.root / "replaced" / "secret.txt").write_bytes(secret)
        self.git_command("add", "replaced/secret.txt")
        self.git_command("commit", "-m", "historical directory")
        shutil.rmtree(self.root / "replaced")
        (self.root / "replaced").write_bytes(b"new plain file\n")
        with patch.object(self.observer, "observe", side_effect=AssertionError("Scope must precede diff reads")) as observe:
            with self.assertRaises(WorkspaceError) as rejected:
                self.tool.git_diff({"comparison": "worktree", "paths": ["replaced"], "max_output_bytes": 65536})
        self.assertEqual(rejected.exception.code, "GIT_DIFF_SCOPE_UNVERIFIED")
        observe.assert_not_called()
        scoped = GitTools(self.observer, access_guard=lambda path, operation: path == "replaced",
                          checkpoint=lambda: None, diff_scope=self.trusted_fixture_scope())
        with patch.object(self.observer, "observe", side_effect=AssertionError("Historical descendants are unauthorized")):
            with self.assertRaises(WorkspaceError) as rejected:
                scoped.git_diff({"comparison": "worktree", "paths": ["replaced"], "max_output_bytes": 65536})
        self.assertEqual(rejected.exception.code, "GIT_DIFF_SCOPE_UNVERIFIED")
        self.assertEqual(self.git_command("show", "HEAD:replaced/secret.txt").stdout, secret)

    def test_type_change_after_stat_is_rejected_before_git(self):
        (self.root / "target").write_bytes(b"plain file\n")
        self.git_command("add", "target")
        self.git_command("commit", "-m", "target file")
        original_stat = self.observer.workspace.stat

        def replace_after_stat(path):
            info = original_stat(path)
            (self.root / "target").unlink()
            (self.root / "target").mkdir()
            (self.root / "target" / "secret.txt").write_bytes(b"not authorized\n")
            return info

        tool = GitTools(self.observer, access_guard=lambda path, operation: path == "target",
                        checkpoint=lambda: None, diff_scope=self.trusted_fixture_scope())
        with patch.object(self.observer.workspace, "stat", side_effect=replace_after_stat), \
             patch.object(self.observer, "observe", side_effect=AssertionError("Changed file type cannot start Git")) as observe:
            with self.assertRaises(WorkspaceError) as rejected:
                tool.git_diff({"comparison": "worktree", "paths": ["target"], "max_output_bytes": 65536})
        self.assertEqual(rejected.exception.code, "FILE_ACCESS_CONFLICT")
        observe.assert_not_called()
        self.assertEqual((self.root / "target" / "secret.txt").read_bytes(), b"not authorized\n")

    def test_file_and_parent_handles_are_retained_until_git_finishes(self):
        (self.root / "parent").mkdir()
        (self.root / "parent" / "target.txt").write_bytes(b"before\n")
        self.git_command("add", "parent/target.txt")
        self.git_command("commit", "-m", "target file")
        (self.root / "parent" / "target.txt").write_bytes(b"after\n")
        original_observe = self.observer.observe
        attempts = []

        def attempt_path_swap(*args, **kwargs):
            with self.assertRaises(PermissionError):
                (self.root / "parent" / "target.txt").unlink()
            with self.assertRaises(PermissionError):
                (self.root / "parent").rename(self.root / "renamed")
            attempts.append(True)
            return original_observe(*args, **kwargs)

        tool = GitTools(self.observer, access_guard=lambda path, operation: path == "parent/target.txt",
                        checkpoint=lambda: None, diff_scope=self.trusted_fixture_scope())
        with patch.object(self.observer, "observe", side_effect=attempt_path_swap):
            facts = tool.git_diff({"comparison": "worktree", "paths": ["parent/target.txt"], "max_output_bytes": 65536})
        self.assertEqual(attempts, [True])
        self.assertIn(b"+after", facts.raw_diff)
        self.assertEqual((self.root / "parent" / "target.txt").read_bytes(), b"after\n")

    def test_git_options_in_paths_remain_literal_and_non_git_is_not_initialized(self):
        (self.root / "--stat").write_bytes(b"untracked\n")
        observed = self.tool.git_status({"paths": ["--stat"], "max_entries": 100, "max_output_bytes": 65536})
        self.assertEqual([entry["path"] for entry in observed.data["entries"]], ["--stat"])
        shutil.rmtree(self.root / ".git")
        with self.assertRaises((WorkspaceError, FileNotFoundError)):
            self.tool.git_status({"paths": [], "max_entries": 100, "max_output_bytes": 65536})
        self.assertFalse((self.root / ".git").exists())


if __name__ == "__main__":
    unittest.main()
