"""Fast tests for preserving files without Agent write evidence."""

from dataclasses import replace
import hashlib
import json
import unittest
from unittest.mock import Mock

from contracts.execution_v2 import execution_to_wire
from devflow.application.workspace_protection.rollback import (
    CheckpointFileState,
    classify_unattributed_file,
    reverse_file,
)
from devflow.workspaces.models import FileIdentity, FileSnapshot, FileWritePlan, FileWriteResult, WorkspaceError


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


class EvidenceRollbackTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Mock()
        self.workspace.root_identity = FileIdentity(1, 1)
        self.original = b"uncommitted"
        self.before = FileSnapshot("file.txt", self.workspace.root_identity, FileIdentity(1, 2),
                                   FileIdentity(1, 3), True, hashlib.sha256(self.original).hexdigest(), len(self.original))
        self.after = replace(self.before, identity=FileIdentity(1, 4), size=5, sha256=hashlib.sha256(b"agent").hexdigest())
        self.workspace.inspect_file.return_value.snapshot = self.after
        self.factory = Mock()
        self.factory.return_value.write_file.return_value = FileWriteResult("applied", self.before, None)
        plan = FileWritePlan(self.before, self.after.sha256, self.after.size)
        self.step = dict(id="change", path="file.txt", status="applied", plan=json.dumps(execution_to_wire("FileWritePlan", plan)),
                         evidence_ref="result", before_ref="original")
        self.evidence = dict(file_change_id="change", status="applied",
                             result=execution_to_wire("FileWriteResult", FileWriteResult("applied", self.after, None)))

    def reverse(self, *steps):
        def read(reference, run_id):
            self.assertEqual(run_id, "run")
            return {"original": self.original, "result": json.dumps(self.evidence).encode()}[reference]

        return reverse_file(self.workspace, "run", list(steps), artifact=read, workspace_factory=self.factory)

    def test_verified_write_restores_dirty_content_with_one_use_guard(self):
        self.assertEqual(self.reverse(self.step), "restored")
        self.factory.return_value.write_file.assert_called_once_with(self.after, self.original)
        guard = self.factory.call_args.kwargs["write_guard"]
        plan = FileWritePlan(self.after, self.before.sha256, self.before.size)
        guard.verify(plan)
        with self.assertRaises(WorkspaceError):
            guard.verify(plan)

    def test_mismatched_evidence_never_opens_writer(self):
        self.evidence["file_change_id"] = "other"
        self.assertEqual(self.reverse(self.step), "FILE_WRITE_UNVERIFIED")
        self.factory.assert_not_called()

    def test_intervening_edit_breaks_the_chain(self):
        self.assertEqual(self.reverse(self.step, self.step), "INTERVENING_FILE_CHANGE")
        self.factory.assert_not_called()

    def test_parent_replacement_blocks_restore_even_for_identical_bytes(self):
        self.workspace.inspect_file.return_value.snapshot = replace(self.after, parent_identity=FileIdentity(1, 9))
        self.assertEqual(self.reverse(self.step), "FILE_PRECONDITION_CHANGED")
        self.factory.assert_not_called()
