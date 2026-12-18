import os
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.infrastructure.workspace.workspace_snapshot import capture_workspace_snapshot


@unittest.skipUnless(os.name == "nt", "Uses rooted Windows file handles")
class WorkspaceSnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.identity = WindowsWorkspace(self.root).root_identity
        self.target = "services/example/src/main.py"
        self.put(self.target, b"pass\n")

    def put(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def capture(self, *, target=None, guard=lambda path, operation: True):
        return capture_workspace_snapshot("registered", str(self.root), self.identity,
            self.target if target is None else target, access_guard=guard, checkpoint=lambda: None)

    def test_probes_only_bounded_ancestor_entries_and_updates_hashes(self):
        self.put("pyproject.toml", b"[project]\nname = 'root'\n")
        path = "services/example/pyproject.toml"
        self.put(path, b"[project]\nname = 'nearby'\n")
        self.put("services/pyproject.toml", b"outside nearby scopes")
        self.put("services/other/pyproject.toml", b"outside ancestors")
        self.put("package.json", b"other ecosystem")
        self.put(".git/HEAD", b"ref: refs/heads/private\n")
        inspected = []
        inspect = WindowsWorkspace.inspect_file

        def record(workspace, path):
            inspected.append(path)
            return inspect(workspace, path)

        with (patch.object(WindowsWorkspace, "inspect_file", record),
              patch.object(WindowsWorkspace, "scandir", side_effect=AssertionError("Unexpected scan"))):
            snapshot = self.capture()
        self.assertEqual(inspected, [
            "services/example/src/pyproject.toml", "services/example/src/requirements.txt",
            path, "services/example/requirements.txt", "pyproject.toml", "requirements.txt",
        ])
        self.assertEqual((snapshot.workspace_id, snapshot.root_identity, snapshot.canonical_root,
                          snapshot.language_hint), ("registered", self.identity, str(self.root), "Python"))
        self.assertEqual([entry.path for entry in snapshot.build_entries], [path, "pyproject.toml"])
        self.assertEqual(snapshot.build_entries[0].sha256, sha256(b"[project]\nname = 'nearby'\n").hexdigest())
        self.put(path, b"[project]\nname = 'edited'\n")
        self.assertNotEqual(self.capture(), snapshot)
        (self.root / path).unlink()
        self.assertEqual([entry.path for entry in self.capture().build_entries], ["pyproject.toml"])

    def test_unavailable_denied_and_oversize_entries_fall_back(self):
        self.put("pyproject.toml", b"authorized initially")
        self.put("requirements.txt", b"x" * (16 * 1024 + 1))
        self.put("services/example/pyproject.toml", b"never opened")
        denied = {"services/example/pyproject.toml"}
        inspect = WindowsWorkspace.inspect_file

        def revoke_after_read(workspace, path):
            self.assertNotIn(path, denied)
            observed = inspect(workspace, path)
            if path == "pyproject.toml":
                denied.add(path)
            return observed

        with patch.object(WindowsWorkspace, "inspect_file", revoke_after_read):
            self.assertIsNone(self.capture(guard=lambda path, operation: operation == "read" and path not in denied))
        self.assertIsNone(self.capture(target="notes.txt"))

    def test_traversal_denied_target_and_replaced_root_are_rejected(self):
        with self.assertRaises(WorkspaceError):
            self.capture(target="../elsewhere.py")
        with self.assertRaisesRegex(WorkspaceError, "outside the authorized scope"):
            self.capture(guard=lambda path, operation: False)
        old = self.root / "original"
        old.mkdir()
        identity = WindowsWorkspace(old).root_identity
        old.rename(self.root / "renamed")
        old.mkdir()
        with self.assertRaisesRegex(WorkspaceError, "root has changed"):
            capture_workspace_snapshot("registered", str(old), identity, "main.py",
                access_guard=lambda path, operation: True, checkpoint=lambda: None)
