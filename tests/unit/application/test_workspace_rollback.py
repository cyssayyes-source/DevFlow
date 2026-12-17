"""Fast tests for preserving files without Agent write evidence."""

import unittest

from devflow.application.workspace_protection.rollback import (
    CheckpointFileState,
    classify_unattributed_file,
)
from devflow.workspaces.models import FileIdentity, FileSnapshot


class UnattributedRollbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.identity = FileIdentity(1, 10)
        self.parent = FileIdentity(1, 2)
        self.state = CheckpointFileState("same-content", 4, "1:10", "1:2")

    def snapshot(self, *, exists: bool = True, sha256: str | None = "same-content",
                 identity: FileIdentity | None = None, parent: FileIdentity | None = None) -> FileSnapshot:
        return FileSnapshot("file.txt", FileIdentity(1, 1), parent or self.parent,
                            self.identity if identity is None and exists else identity,
                            exists, sha256 if exists else None, 4 if exists else 0)

    def test_identical_checkpoint_and_live_state_is_skipped(self) -> None:
        self.assertEqual(classify_unattributed_file(self.state, self.state, self.snapshot()), "unchanged")

    def test_user_content_change_is_reported(self) -> None:
        changed = self.snapshot(sha256="user-edit")
        self.assertEqual(classify_unattributed_file(self.state, self.state, changed), "FILE_PRECONDITION_CHANGED")

    def test_replacement_with_same_content_is_reported(self) -> None:
        replacement = self.snapshot(identity=FileIdentity(1, 11))
        self.assertEqual(classify_unattributed_file(self.state, self.state, replacement), "FILE_PRECONDITION_CHANGED")

    def test_unattributed_change_is_never_restored(self) -> None:
        changed_checkpoint = CheckpointFileState("agent-or-command-change", 4, "1:10", "1:2")
        self.assertEqual(
            classify_unattributed_file(self.state, changed_checkpoint, self.snapshot(sha256="agent-or-command-change")),
            "UNATTRIBUTED_WORKSPACE_CHANGE",
        )

    def test_added_or_deleted_unattributed_file_is_conflict(self) -> None:
        self.assertEqual(classify_unattributed_file(None, self.state, self.snapshot()), "UNATTRIBUTED_WORKSPACE_CHANGE")
        missing = self.snapshot(exists=False)
        self.assertEqual(classify_unattributed_file(self.state, None, missing), "UNATTRIBUTED_WORKSPACE_CHANGE")
