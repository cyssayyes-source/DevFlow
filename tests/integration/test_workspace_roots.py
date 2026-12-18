"""Native directory registration refuses aliases and protected application roots."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.infrastructure.workspace.registration import WindowsWorkspaceObserver


@unittest.skipUnless(os.name == "nt", "Requires real Windows directory handles")
class WorkspaceRootTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.protected = self.root / "application"
        self.protected.mkdir()
        self.project = self.root / "project"
        self.project.mkdir()
        self.observer = WindowsWorkspaceObserver(protected_roots=(self.protected,))

    def test_real_identity_and_sibling_without_reading_contents(self):
        content = self.project / "unread.txt"
        content.write_bytes(b"unchanged")
        expected = WindowsWorkspace(self.project).root_identity
        with patch.object(WindowsWorkspace, "inspect_file", side_effect=AssertionError("No file reads")), \
                patch.object(WindowsWorkspace, "scandir", side_effect=AssertionError("No enumeration")), \
                patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("No file writes")):
            observed = self.observer(self.project.as_posix())
        self.assertEqual(observed.canonical_root, str(self.project))
        self.assertEqual(observed.identity, expected)
        self.assertEqual(content.read_bytes(), b"unchanged")
        self.assertEqual(list(self.project.iterdir()), [content])

    def test_protected_root_ancestors_and_descendants_rejected(self):
        child = self.protected / "child"
        child.mkdir()
        for path in (self.protected, self.root, child):
            with self.subTest(path=path), self.assertRaises(WorkspaceError) as caught:
                self.observer(str(path))
            self.assertEqual(caught.exception.code, "WORKSPACE_ROOT_PROTECTED")
        sibling = self.root / "application-other"
        sibling.mkdir()
        self.assertEqual(self.observer(str(sibling)).canonical_root, str(sibling))

    def test_raw_unsafe_paths_rejected_before_native_observation(self):
        prefix = str(self.project)
        for root in ("", ".", "project", "C:project", "C:\\", "C:/", "\\project",
                     "\\\\server\\share\\project", "\\\\?\\C:\\project", "\\\\.\\C:\\project",
                     prefix + "\\..\\project", prefix + "\\.\\child", prefix + "\\\\child",
                     prefix + "\\child.", prefix + "\\child ", prefix + "\\CON", prefix + "\\a:stream",
                     prefix + "\\a\x00b", prefix + "\\", True, None):
            with self.subTest(root=root), patch(
                "devflow.infrastructure.workspace.registration.WindowsWorkspace",
                side_effect=AssertionError("Must reject first"),
            ), self.assertRaises(WorkspaceError):
                self.observer(root)

    def test_missing_file_and_case_alias_refused(self):
        file = self.root / "file.txt"
        file.write_bytes(b"unchanged")
        for root in (self.root / "missing", file, self.root / "PROJECT"):
            with self.subTest(root=root), self.assertRaises(WorkspaceError):
                self.observer(str(root))

    def test_junction_root_and_ancestor_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "child").mkdir()
        link = self.root / "junction"
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                       check=True, capture_output=True)
        try:
            for root in (link, link / "child"):
                with self.subTest(root=root), self.assertRaises(WorkspaceError):
                    self.observer(str(root))
        finally:
            link.rmdir()
        self.assertEqual(list(outside.iterdir()), [outside / "child"])

    def test_protected_root_replacement_is_not_silently_trusted(self):
        original = self.root / "original-application"
        self.protected.rename(original)
        self.protected.mkdir()
        with self.assertRaises(WorkspaceError) as caught:
            self.observer(str(self.project))
        self.assertEqual(caught.exception.code, "WORKSPACE_PROTECTION_CHANGED")

    def test_protected_path_is_verified_at_construction(self):
        with self.assertRaises(WorkspaceError):
            WindowsWorkspaceObserver(protected_roots=(self.root / "missing",))


if __name__ == "__main__":
    unittest.main()
