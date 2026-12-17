"""Private shadow repository and content-addressed fallback invariants."""

import hashlib
from pathlib import Path
import subprocess
from shutil import which
import tempfile
import unittest

from devflow.infrastructure.workspace.protection.snapshots import ProtectionObjects
from devflow.workspaces.models import WorkspaceError
from devflow.infrastructure.workspace.protection.shadow_git import ShadowGitRepository
from devflow.infrastructure.execution.git_runner import GitCommandRunner


class ProtectionObjectTests(unittest.TestCase):
    def runner(self):
        executable = Path(which("git")).resolve()
        version = subprocess.check_output([str(executable), "--version"], timeout=5, text=True).strip()
        return GitCommandRunner(executable, versions=frozenset({version}))

    @unittest.skipUnless(which("git"), "Git executable is unavailable")
    def test_unverified_version_falls_back_before_repository_initialization(self):
        objects = ProtectionObjects(self.root)
        directory = objects.directory("workspace_fixture")
        runner = GitCommandRunner(Path(which("git")).resolve(), versions=frozenset())
        self.assertIsNone(ShadowGitRepository(runner, objects).commit(directory, "checkpoint_" + "0" * 32, []))
        self.assertFalse((directory / "git").exists())

    def setUp(self):
        self.fixture_root = Path("build/test-workspace-protection").resolve()
        self.fixture_root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="fixture-", dir=self.fixture_root)
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_invalid_content_address_is_rejected_before_publication(self):
        objects = ProtectionObjects(self.root)
        directory = objects.directory("workspace_fixture")
        with self.assertRaises(WorkspaceError) as error:
            objects.put(directory, "0" * 64, b"mismatched content")
        self.assertEqual(error.exception.code, "PROTECTION_STORE_CORRUPT")
        self.assertFalse((directory / "objects").exists())

    def test_legacy_store_is_the_same_adapter(self):
        from devflow.infrastructure.workspace.protection_store import ProtectionObjects as LegacyStore

        self.assertIs(LegacyStore, ProtectionObjects)

    def test_snapshot_fallback_verifies_object_content(self):
        objects = ProtectionObjects(self.root)
        shadow_git = ShadowGitRepository(None, objects)
        directory = objects.directory("workspace_fixture")
        content = b"pre-existing uncommitted user change\n"
        digest = hashlib.sha256(content).hexdigest()

        objects.put(directory, digest, content)

        self.assertEqual(objects.read(directory, digest, len(content)), content)
        self.assertIsNone(shadow_git.commit(directory, "checkpoint_" + "1" * 32, []))
        self.assertFalse((self.root / ".git").exists())

    def test_snapshot_retention_removes_only_unreferenced_objects(self):
        objects = ProtectionObjects(self.root)
        directory = objects.directory("workspace_fixture")
        retained = b"still referenced"
        expired = b"not referenced"
        retained_digest = hashlib.sha256(retained).hexdigest()
        expired_digest = hashlib.sha256(expired).hexdigest()
        objects.put(directory, retained_digest, retained)
        objects.put(directory, expired_digest, expired)

        objects.prune_unreferenced(directory, frozenset({retained_digest}))

        self.assertEqual(objects.read(directory, retained_digest, len(retained)), retained)
        self.assertFalse((directory / "objects" / expired_digest).exists())

    @unittest.skipUnless(which("git"), "Git executable is unavailable")
    def test_shadow_git_commit_contains_raw_worktree_bytes(self):
        objects = ProtectionObjects(self.root)
        shadow_git = ShadowGitRepository(self.runner(), objects)
        directory = objects.directory("workspace_fixture")
        content = b"original bytes\r\nwith no filters\n"
        digest = hashlib.sha256(content).hexdigest()
        objects.put(directory, digest, content)

        revision = shadow_git.commit(directory, "checkpoint_" + "2" * 32,
                                  [("src/example.py", digest, len(content))])

        self.assertIsNotNone(revision)
        result = subprocess.run(
            [str(Path(which("git")).resolve()), "--git-dir", str((directory / "git").resolve()),
             "show", revision + ":src/example.py"], capture_output=True, check=True, timeout=10,
        )
        self.assertEqual(result.stdout, content)
        self.assertFalse((self.root / ".git").exists())

    @unittest.skipUnless(which("git"), "Git executable is unavailable")
    def test_retention_removes_only_expired_checkpoint_reference(self):
        git = Path(which("git")).resolve()
        objects = ProtectionObjects(self.root)
        shadow_git = ShadowGitRepository(self.runner(), objects)
        directory = objects.directory("workspace_fixture")
        content = b"retained checkpoint\n"
        digest = hashlib.sha256(content).hexdigest()
        objects.put(directory, digest, content)
        expired = "checkpoint_" + "3" * 32
        retained = "checkpoint_" + "4" * 32
        shadow_git.commit(directory, expired, [("source.py", digest, len(content))])
        revision = shadow_git.commit(directory, retained, [("source.py", digest, len(content))])

        shadow_git.prune_revisions(directory, [expired])

        result = subprocess.run(
            [str(git), "--git-dir", str((directory / "git").resolve()), "show", revision + ":source.py"],
            capture_output=True, check=True, timeout=10,
        )
        self.assertEqual(result.stdout, content)


if __name__ == "__main__":
    unittest.main()
