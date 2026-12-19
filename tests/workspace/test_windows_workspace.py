import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.execution_v2 import execution_to_wire
from devflow.application.workspace_protection.rollback import reverse_file
from devflow.infrastructure.workspace.windows import WindowsWorkspace, decode_text, validate_relative_path
from devflow.workspaces.models import WorkspaceError
from devflow.workspaces.policy import is_permitted_workspace_path


class RecordedGuard:
    def __init__(self):
        self.plans = []
        self.action = None

    def verify(self, plan):
        self.plans.append(plan)
        if self.action:
            self.action()


@unittest.skipUnless(os.name == "nt", "Real Windows handle tests")
class WindowsWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.guard = RecordedGuard()
        self.workspace = WindowsWorkspace(self.root, write_guard=self.guard)

    def test_preserves_original_bytes_and_writes_verified_unicode(self):
        for data in (b"\xef\xbb\xbfalpha\r\nbeta\r\n", b"\xff\xfea\x00\r\x00\n\x00", b"\xfe\xff\x00a\x00\n"):
            with self.subTest(data=data):
                (self.root / "file.txt").write_bytes(data)
                observed = self.workspace.inspect_file("file.txt")
                self.assertEqual(observed.content, data)
                self.assertEqual(observed.snapshot.sha256, hashlib.sha256(data).hexdigest())
                result = self.workspace.write_file(observed.snapshot, data)
                self.assertEqual(result.status, "applied")
                self.assertEqual((self.root / "file.txt").read_bytes(), data)

    def test_create_empty_and_delete_distinguish_absence(self):
        absent = self.workspace.inspect_file("new.txt").snapshot
        result = self.workspace.write_file(absent, b"")
        self.assertEqual(result.status, "applied")
        self.assertTrue(result.observation.exists)
        self.assertNotEqual(result.observation.sha256, absent.sha256)
        deleted = self.workspace.write_file(result.observation, None)
        self.assertEqual(deleted.status, "applied")
        self.assertFalse(deleted.observation.exists)

    def test_rollback_preserves_user_edit_after_verified_agent_write(self):
        path = self.root / "file.txt"
        path.write_bytes(b"original")
        before = self.workspace.inspect_file(path.name)
        written = self.workspace.write_file(before.snapshot, b"agent")
        self.assertEqual(written.status, "applied")
        step = {
            "id": "change", "path": path.name, "status": "applied",
            "plan": json.dumps(execution_to_wire("FileWritePlan", self.guard.plans[0])),
            "evidence_ref": "result", "before_ref": "original",
        }
        evidence = {"file_change_id": "change", "status": "applied",
                    "result": execution_to_wire("FileWriteResult", written)}
        artifacts = {"original": before.content, "result": json.dumps(evidence).encode()}
        path.write_bytes(b"human")
        disposition = reverse_file(self.workspace, "run", [step], workspace_factory=WindowsWorkspace,
                                   artifact=lambda reference, run_id: artifacts[reference])
        self.assertEqual(disposition, "FILE_PRECONDITION_CHANGED")
        self.assertEqual(path.read_bytes(), b"human")

    def test_create_metadata_failure_preserves_unknown_side_effect(self):
        expected = self.workspace.inspect_file("new.txt").snapshot
        original_info = self.workspace._info
        def fail_file_info(handle):
            info = original_info(handle)
            if not info.attributes & 0x10:
                raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Injected post-create metadata failure.")
            return info
        with patch.object(self.workspace, "_info", side_effect=fail_file_info):
            result = self.workspace.write_file(expected, b"after")
        self.assertTrue((self.root / "new.txt").exists())
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.error_code, "FILE_WRITE_UNKNOWN")
        (self.root / "new.txt").unlink()  # The failed open must release its handle.

    def test_create_collision_does_not_claim_a_side_effect(self):
        expected = self.workspace.inspect_file("new.txt").snapshot
        self.guard.action = lambda: (self.root / "new.txt").write_bytes(b"external")
        result = self.workspace.write_file(expected, b"after")
        self.assertEqual(result.status, "not_applied")
        self.assertEqual((self.root / "new.txt").read_bytes(), b"external")

    def test_evidence_required_and_failure_prevents_write(self):
        (self.root / "file.txt").write_bytes(b"secret-before")
        observation = self.workspace.inspect_file("file.txt")
        with self.assertRaisesRegex(WorkspaceError, "journal"):
            WindowsWorkspace(self.root).write_file(observation.snapshot, b"after")
        def fail():
            raise OSError("storage unavailable")
        self.guard.action = fail
        with self.assertRaises(OSError):
            self.workspace.write_file(observation.snapshot, b"after")
        self.assertEqual((self.root / "file.txt").read_bytes(), b"secret-before")

    def test_changed_hash_and_same_bytes_replaced_identity_reject(self):
        file = self.root / "file.txt"
        file.write_bytes(b"before")
        expected = self.workspace.inspect_file("file.txt").snapshot
        file.write_bytes(b"user change")
        self.assertEqual(self.workspace.write_file(expected, b"after").status, "not_applied")
        file.write_bytes(b"before")
        replacement = self.root / "replacement.txt"
        replacement.write_bytes(b"before")
        os.replace(replacement, file)
        self.assertEqual(self.workspace.write_file(expected, b"after").status, "not_applied")
        self.assertEqual(file.read_bytes(), b"before")

    def test_change_during_evidence_guard_rechecked(self):
        file = self.root / "file.txt"
        file.write_bytes(b"before")
        expected = self.workspace.inspect_file("file.txt").snapshot
        self.guard.action = lambda: file.write_bytes(b"concurrent")
        self.assertEqual(self.workspace.write_file(expected, b"after").status, "not_applied")
        self.assertEqual(file.read_bytes(), b"concurrent")

    def test_root_and_parent_replacement_rejected(self):
        (self.root / "folder").mkdir()
        file = self.root / "folder" / "file.txt"
        file.write_bytes(b"before")
        expected = self.workspace.inspect_file("folder/file.txt").snapshot
        (self.root / "folder").rename(self.root / "old")
        (self.root / "folder").mkdir()
        file.write_bytes(b"before")
        self.assertEqual(self.workspace.write_file(expected, b"after").status, "not_applied")

    def test_hardlink_and_case_alias_rejected(self):
        file = self.root / "File.txt"
        file.write_bytes(b"original")
        with self.assertRaises(WorkspaceError):
            self.workspace.inspect_file("file.txt")
        os.link(file, self.root / "hard.txt")
        with self.assertRaises(WorkspaceError):
            self.workspace.inspect_file("hard.txt")

    def test_junction_rejected_without_traversal(self):
        import subprocess
        with tempfile.TemporaryDirectory() as outside:
            Path(outside, "secret.txt").write_bytes(b"outside")
            junction = self.root / "junction"
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(junction), outside],
                           check=True, capture_output=True)
            try:
                with self.assertRaises(WorkspaceError):
                    self.workspace.inspect_file("junction/secret.txt")
            finally:
                junction.rmdir()

    def test_limited_file_read_releases_handle(self):
        file = self.root / "large.txt"
        file.write_bytes(b"12345")
        workspace = WindowsWorkspace(self.root, max_file_bytes=4)
        with self.assertRaises(WorkspaceError):
            workspace.inspect_file("large.txt")
        file.unlink()

    def test_locked_read_blocks_writer_and_delete(self):
        file = self.root / "file.txt"
        file.write_bytes(b"before")
        with self.workspace.locked_file("file.txt"):
            with self.assertRaises(OSError):
                file.write_bytes(b"after")
            with self.assertRaises(OSError):
                file.unlink()


class PathAndEncodingTests(unittest.TestCase):
    def test_path_aliases_rejected(self):
        for path in ("../x", "/x", "C:/x", "x\\y", "x:stream", "x/../y", "x//y",
                     "CON.txt", "x/NUL", "x.", "x ", "x/COM1.txt", "x\x00y"):
            with self.subTest(path=path), self.assertRaises(WorkspaceError):
                validate_relative_path(path)

    def test_shared_access_policy_rejects_private_and_credential_paths(self):
        for path in (".git/config", ".env", ".env.local", ".ssh/id_rsa", "certs/client.pem"):
            with self.subTest(path=path):
                self.assertFalse(is_permitted_workspace_path(path))
        for path in ("src/main.py", "docs/readme.md"):
            with self.subTest(path=path):
                self.assertTrue(is_permitted_workspace_path(path))

    def test_unknown_encoding_is_not_replaced(self):
        with self.assertRaises(WorkspaceError):
            decode_text(b"\xffinvalid")
        with self.assertRaises(WorkspaceError):
            decode_text(b"a\x00b")


if __name__ == "__main__":
    unittest.main()
