import base64
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.directory_search import DirectorySearchTools, directory_search_schemas
from devflow.tools.readonly import ReadOnlyLimits
from devflow.tools.validation import SchemaCatalog, canonical_bytes


@unittest.skipUnless(os.name == "nt", "Real Windows directory tool observations")
class DirectorySearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.denied = set()
        self.calls = []
        self.workspace = WindowsWorkspace(self.root)
        self.tool = DirectorySearchTools(self.workspace, access_guard=self.guard, checkpoint=lambda: None)

    def guard(self, path, operation):
        self.calls.append((path, operation))
        return path not in self.denied

    def write(self, path, content=b"content"):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def validate(self, name, observation):
        schema = directory_search_schemas(name)[1]
        body = canonical_bytes(schema)
        sha = hashlib.sha256(body).hexdigest()
        reference = {"schema_id": schema["$id"], "sha256": sha, "document_ref": {
            "artifact_id": "schema", "classification": "restricted_raw", "sha256": sha, "size_bytes": len(body)}}
        catalog = SchemaCatalog(lambda ref, maximum: body)
        catalog.validate(reference, observation.data, 262144)

    def test_integral_float_bounds_are_rejected_before_directory_observation(self):
        for operation, arguments, keys in (
            ("list_directory", {"path": ".", "max_depth": 1, "max_entries": 10}, ("max_depth", "max_entries")),
            ("glob_search", {"scope": ".", "patterns": ["*.py"], "max_depth": 1, "max_results": 10},
             ("max_depth", "max_results"))):
            for key in keys:
                with self.subTest(operation=operation, key=key), self.assertRaises(ContractError) as rejected:
                    getattr(self.tool, operation)({**arguments, key: float(arguments[key])})
                self.assertEqual(rejected.exception.code, "TOOL_SCHEMA_VALIDATION_FAILED")
        self.assertEqual(self.calls, [])

    def test_depth_reports_bounded_coverage_and_pages(self):
        self.write("a.txt")
        self.write("dir/sub/deep.txt")
        arguments = {"path": ".", "max_depth": 1, "max_entries": 1}
        with patch.object(self.workspace, "scandir", wraps=self.workspace.scandir) as scan:
            first = self.tool.list_directory(arguments)
        scan.assert_called_once_with(".")
        self.validate("list_directory", first)
        second = self.tool.list_directory({**arguments, "cursor": first.data["next_cursor"]})
        self.validate("list_directory", second)
        self.assertEqual(first.data["entries"], [{"path": "a.txt", "kind": "file", "depth": 1}])
        self.assertEqual(second.data["entries"], [{"path": "dir", "kind": "directory", "depth": 1}])
        self.assertEqual(second.data["coverage"]["incomplete_reasons"], ["depth_limit"])
        self.assertTrue(second.truncated)
        complete = self.tool.list_directory({"path": ".", "max_depth": 4, "max_entries": 10})
        self.assertFalse(complete.truncated)
        self.assertEqual(complete.data["entries"][-1], {"path": "dir/sub/deep.txt", "kind": "file", "depth": 3})

    def test_inventory_change_scope_depth_and_cursor_forgery_rejected(self):
        self.write("a.txt")
        self.write("b.txt")
        arguments = {"path": ".", "max_depth": 1, "max_entries": 1}
        cursor = self.tool.list_directory(arguments).data["next_cursor"]
        raw = bytearray(base64.urlsafe_b64decode(cursor))
        raw[-1] ^= 1
        with self.assertRaises(WorkspaceError):
            self.tool.list_directory({**arguments, "cursor": base64.urlsafe_b64encode(raw).decode()})
        with self.assertRaises(WorkspaceError):
            self.tool.list_directory({**arguments, "max_depth": 2, "cursor": cursor})
        self.write("c.txt")
        with self.assertRaises(WorkspaceError):
            self.tool.list_directory({**arguments, "cursor": cursor})

    def test_denied_directory_is_never_opened_or_named_in_evidence(self):
        self.write("secret/private.txt")
        self.write("public.txt")
        self.denied.add("secret")
        result = self.tool.list_directory({"path": ".", "max_depth": 4, "max_entries": 10})
        self.assertEqual([item["path"] for item in result.data["entries"]], ["public.txt"])
        self.assertEqual(result.data["coverage"]["excluded_entries"], 1)
        self.assertNotIn("secret", str(result.evidence))
        self.assertNotIn(("secret/private.txt", "list"), self.calls)
        self.assertTrue(result.truncated)

    def test_glob_mature_profile_recursive_hidden_case_and_scope(self):
        for path in ("root.py", ".hidden.py", "src/mod.py", "src/deep/a.py", "src/UPPER.PY", "src/a.txt"):
            self.write(path)
        self.write(".gitignore", b"*.py\n")
        args = {"scope": ".", "patterns": ["**/*.py"], "max_depth": 5, "max_results": 10}
        result = self.tool.glob_search(args)
        self.validate("glob_search", result)
        self.assertEqual([item["path"] for item in result.data["entries"]],
                         [".hidden.py", "root.py", "src/deep/a.py", "src/mod.py"])
        self.assertFalse(result.truncated)
        scoped = self.tool.glob_search({**args, "scope": "src", "patterns": ["*.txt", "deep/**"]})
        self.assertEqual([item["path"] for item in scoped.data["entries"]], ["src/a.txt", "src/deep/a.py"])
        self.assertEqual(scoped.evidence["ignore_policy"], "trusted_access_guard_only")

    def test_glob_patterns_bound_to_cursor_and_dependency_fail_closed(self):
        self.write("a.py")
        self.write("b.py")
        args = {"scope": ".", "patterns": ["*.py"], "max_depth": 4, "max_results": 1}
        first = self.tool.glob_search(args)
        self.assertIsInstance(first.data["next_cursor"], str)
        second = self.tool.glob_search({**args, "cursor": first.data["next_cursor"]})
        self.validate("glob_search", second)
        self.assertFalse(second.truncated)
        with self.assertRaises(WorkspaceError):
            self.tool.glob_search({**args, "patterns": ["**/*.py"], "cursor": first.data["next_cursor"]})
        with patch("devflow.tools.directory_search.version", return_value="0.0"):
            with self.assertRaises(WorkspaceError) as raised:
                self.tool.glob_search(args)
        self.assertEqual(raised.exception.code, "EXECUTION_CAPABILITY_UNAVAILABLE")

    def test_unsupported_glob_patterns_and_scan_limit_rejected(self):
        args = {"scope": ".", "patterns": ["*.py"], "max_depth": 4, "max_results": 10}
        for pattern in ("!*.py", "#comment", "../*.py", "a\\*.py", "/a", "a//b", "a/", "*" * 17):
            with self.subTest(pattern=pattern), self.assertRaises(WorkspaceError):
                self.tool.glob_search({**args, "patterns": [pattern]})
        self.write("a.txt")
        self.write("b.txt")
        limited = DirectorySearchTools(self.workspace, access_guard=self.guard, checkpoint=lambda: None,
                                       limits=ReadOnlyLimits(max_scan_entries=1))
        with self.assertRaises(WorkspaceError) as raised:
            limited.list_directory({"path": ".", "max_depth": 1, "max_entries": 10})
        self.assertEqual(raised.exception.code, "TOOL_SCAN_LIMIT")

    def test_junction_and_hardlink_never_followed_or_globbed(self):
        self.write("file.py")
        os.link(self.root / "file.py", self.root / "hard.py")
        with tempfile.TemporaryDirectory() as outside:
            Path(outside, "private.py").write_bytes(b"private")
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(self.root / "junction"), outside],
                           check=True, capture_output=True)
            try:
                result = self.tool.list_directory({"path": ".", "max_depth": 4, "max_entries": 10})
                self.assertEqual({entry["path"]: entry["kind"] for entry in result.data["entries"]},
                                 {"file.py": "unsupported", "hard.py": "unsupported", "junction": "link"})
                glob = self.tool.glob_search({"scope": ".", "patterns": ["**/*.py"], "max_depth": 4, "max_results": 10})
                self.assertEqual(glob.data["entries"], [])
            finally:
                (self.root / "junction").rmdir()

    def test_cancellation_checkpoint_propagates(self):
        self.write("a.txt")
        calls = 0
        def stop():
            nonlocal calls
            calls += 1
            if calls >= 3:
                raise WorkspaceError("TOOL_CANCELLED", "Stopped")
        tool = DirectorySearchTools(self.workspace, access_guard=self.guard, checkpoint=stop)
        with self.assertRaises(WorkspaceError) as raised:
            tool.list_directory({"path": ".", "max_depth": 1, "max_entries": 10})
        self.assertEqual(raised.exception.code, "TOOL_CANCELLED")

    def test_list_uses_entry_snapshot_when_callback_changes_original_arguments(self):
        self.write("a.txt")
        self.write("other/private.txt")
        arguments = {"path": ".", "max_depth": 1, "max_entries": 1}
        changed = False
        def mutate():
            nonlocal changed
            if not changed:
                arguments.update(path="other", max_depth=64, max_entries=1000, cursor="forged")
                changed = True
        tool = DirectorySearchTools(self.workspace, access_guard=self.guard, checkpoint=mutate)
        result = tool.list_directory(arguments)
        self.assertTrue(changed)
        self.assertEqual(result.data["scope"], ".")
        self.assertEqual(result.data["max_depth"], 1)
        self.assertEqual(result.data["entries"], [{"path": "a.txt", "kind": "file", "depth": 1}])
        self.assertNotIn(("other/private.txt", "list"), self.calls)

    def test_glob_snapshots_nested_patterns_and_scope_before_guard_callbacks(self):
        self.write("a.py")
        self.write("b.txt")
        self.write("other/private.py")
        arguments = {"scope": ".", "patterns": ["*.py"], "max_depth": 1, "max_results": 1}
        changed = False
        def mutate():
            nonlocal changed
            if not changed:
                arguments["patterns"][:] = ["*.txt"]
                arguments.update(scope="other", max_depth=64, max_results=1000, cursor="forged")
                changed = True
        tool = DirectorySearchTools(self.workspace, access_guard=self.guard, checkpoint=mutate)
        result = tool.glob_search(arguments)
        self.assertTrue(changed)
        self.assertEqual(result.data["scope"], ".")
        self.assertEqual(result.data["max_depth"], 1)
        self.assertEqual(result.data["entries"], [{"path": "a.py", "kind": "file", "depth": 1}])
        self.assertNotIn(("other/private.py", "list"), self.calls)
