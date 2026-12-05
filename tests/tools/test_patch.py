from dataclasses import replace
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch as mock_patch

from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.patch import PatchPreflight


class _Guard:
    def __init__(self):
        self.plans = []

    def verify(self, plan):
        self.plans.append(plan)


@unittest.skipUnless(os.name == "nt", "Real Windows identity and write checks")
class PatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.guard = _Guard()
        self.workspace = WindowsWorkspace(self.root, write_guard=self.guard)
        self.preflight = PatchPreflight(self.workspace, lambda path, operation: True, lambda: None)

    def operation(self, content=b"old\n", *, path="file.txt", patch=None, kind="modify"):
        if kind != "create":
            (self.root / path).write_bytes(content)
        op = {"path": path, "operation": kind, "before": {
            "exists": kind != "create", "sha256": hashlib.sha256(content).hexdigest() if kind != "create" else None,
        }}
        if kind != "delete":
            op["patch"] = patch or f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-old\n+new\n"
        return op

    def prepare(self, *operations):
        return self.preflight.prepare({"operations": list(operations)})

    def test_preserves_original_bytes_until_journal_guarded_write(self):
        op = self.operation()
        prepared = self.prepare(op).files[0]
        self.assertEqual((self.root / "file.txt").read_bytes(), b"old\n")
        self.assertEqual(self.guard.plans, [])
        result = self.workspace.write_file(prepared.plan.expected, prepared.after)
        self.assertEqual(result.status, "applied")
        self.assertEqual(self.guard.plans, [prepared.plan])
        self.assertEqual((self.root / "file.txt").read_bytes(), b"new\n")

    def test_preserves_bom_encoding_crlf_and_unmodified_user_content(self):
        for encoding, bom in (("utf-8", b""), ("utf-8", b"\xef\xbb\xbf"),
                              ("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")):
            with self.subTest(encoding=encoding, bom=bom):
                raw = bom + "user change\r\nold\r\nuntouched\r\n".encode(encoding)
                op = self.operation(raw, patch="--- a/file.txt\n+++ b/file.txt\n@@ -2 +2 @@\n-old\n+new\n")
                prepared = self.prepare(op).files[0]
                self.assertEqual(prepared.before.content, raw)
                self.assertEqual(prepared.after, bom + "user change\r\nnew\r\nuntouched\r\n".encode(encoding))

    def test_supports_no_newline_and_multiple_hunks(self):
        patch = "--- a/file.txt\n+++ b/file.txt\n@@ -1 +1 @@\n-old\n+new\n@@ -3 +3 @@\n-tail\n\\ No newline at end of file\n+end\n\\ No newline at end of file\n"
        prepared = self.prepare(self.operation(b"old\nmiddle\ntail", patch=patch)).files[0]
        self.assertEqual(prepared.after, b"new\nmiddle\nend")

    def test_supports_insertion_and_deletion_hunks(self):
        patch = "--- a/file.txt\n+++ b/file.txt\n@@ -0,0 +1 @@\n+first\n@@ -2 +2,0 @@\n-last\n"
        self.assertEqual(self.prepare(self.operation(b"old\nlast\n", patch=patch)).files[0].after, b"first\nold\n")

    def test_empty_file_modification_and_explicit_create_delete(self):
        create = self.operation(kind="create", patch="--- /dev/null\n+++ b/file.txt\n@@ -0,0 +1 @@\n+new\n")
        self.assertEqual(self.prepare(create).files[0].after, b"new\n")
        empty = self.operation(b"", patch="--- a/file.txt\n+++ b/file.txt\n@@ -0,0 +1 @@\n+new\n")
        self.assertEqual(self.prepare(empty).files[0].after, b"new\n")
        deletion = self.operation(kind="delete")
        self.assertIsNone(self.prepare(deletion).files[0].after)
        self.assertTrue((self.root / "file.txt").exists())

    def test_all_targets_preflight_before_any_mutation(self):
        first = self.operation(path="one.txt")
        second = self.operation(path="two.txt", patch="--- a/two.txt\n+++ b/two.txt\n@@ -1 +1 @@\n-wrong\n+new\n")
        with self.assertRaisesRegex(WorkspaceError, "exact current file"):
            self.prepare(first, second)
        self.assertEqual((self.root / "one.txt").read_bytes(), b"old\n")
        self.assertEqual(self.guard.plans, [])

    def test_rejects_changed_precondition_and_write_race(self):
        op = self.operation()
        prepared = self.prepare(op).files[0]
        (self.root / "file.txt").write_bytes(b"user changed\n")
        with self.assertRaises(WorkspaceError) as raised:
            self.prepare(op)
        self.assertEqual(raised.exception.code, "FILE_PRECONDITION_CHANGED")
        self.assertEqual(self.workspace.write_file(prepared.plan.expected, prepared.after).status, "not_applied")
        self.assertEqual((self.root / "file.txt").read_bytes(), b"user changed\n")

    def test_rejects_path_mismatch_and_unsupported_metadata(self):
        base = self.operation()["patch"]
        patches = [base.replace("a/file.txt", "a/other.txt"), base.replace("b/file.txt", "b/../file.txt"),
                   base + "ignored trailing metadata\n", "garbage\n" + base,
                   "diff --git a/file.txt b/file.txt\nold mode 100644\nnew mode 100755\n" + base,
                   base + base, base.replace("--- a/file.txt", "--- a/file.txt\t2026-12-05"),
                   base + "\n", base.replace("+new\n", "+new"),
                   base.replace("@@ -1 +1 @@", "@@ -1,2 +1 @@"),
                   base.replace("@@ -1 +1 @@", "@@ -1 +2 @@")]
        for patch in patches:
            with self.subTest(patch=patch), self.assertRaises(WorkspaceError):
                self.prepare(self.operation(patch=patch))

    def test_rejects_overlap_and_missing_final_newline_in_middle(self):
        patch = self.operation()["patch"] + "@@ -1 +1 @@\n-old\n+other\n"
        with self.assertRaises(WorkspaceError):
            self.prepare(self.operation(patch=patch))
        patch = self.operation()["patch"] + "\\ No newline at end of file\n"
        with self.assertRaises(WorkspaceError):
            self.prepare(self.operation(b"old\nuntouched\n", patch=patch))

    def test_rejects_missing_or_invalid_parsed_hunk_positions_before_writes(self):
        from unidiff import PatchSet

        op = self.operation()
        for name, value in (("source_start", None), ("target_start", None), ("source_length", None),
                            ("target_length", -1), ("source_start", True), ("diff_line_no", None),
                            ("diff_line_no", 1), ("diff_line_no", 999)):
            parsed = PatchSet(op["patch"])
            target = parsed[0][0][0] if name == "diff_line_no" else parsed[0][0]
            setattr(target, name, value)
            with self.subTest(name=name, value=value), mock_patch("unidiff.PatchSet", return_value=parsed):
                with self.assertRaises(WorkspaceError) as raised:
                    self.prepare(op)
                self.assertEqual(raised.exception.code, "PATCH_INVALID")
                self.assertEqual((self.root / "file.txt").read_bytes(), b"old\n")
                self.assertEqual(self.guard.plans, [])

    def test_rejects_unknown_encoding_binary_and_mixed_line_endings(self):
        for raw in (b"\x80old\n", b"old\x00\n", b"old\r\nother\n", b"old\rother\r"):
            with self.subTest(raw=raw), self.assertRaises(WorkspaceError):
                self.prepare(self.operation(raw))
        with self.assertRaises(WorkspaceError):
            self.prepare(self.operation(patch=self.operation()["patch"].replace("+new", "+new\x00")))

    def test_rejects_duplicate_target_and_foreign_before_image(self):
        op = self.operation()
        with self.assertRaises(ContractError):
            self.prepare(op, op)
        snapshot = self.workspace.inspect_file("file.txt")
        class BrokenWorkspace:
            def inspect_file(self, path):
                return replace(snapshot, content=b"foreign\n")
        preflight = PatchPreflight(BrokenWorkspace(), lambda path, operation: True, lambda: None)
        with self.assertRaises(WorkspaceError) as raised:
            preflight.prepare({"operations": [op]})
        self.assertEqual(raised.exception.code, "FILE_OBSERVATION_INVALID")

    def test_path_read_authorization_and_cancellation_are_required(self):
        op = self.operation()
        denied = PatchPreflight(self.workspace, lambda path, operation: False, lambda: None)
        with self.assertRaises(WorkspaceError) as raised:
            denied.prepare({"operations": [op]})
        self.assertEqual(raised.exception.code, "FILE_ACCESS_DENIED")
        def cancelled():
            raise WorkspaceError("TOOL_CANCELLED", "Stopped")
        with self.assertRaises(WorkspaceError) as raised:
            PatchPreflight(self.workspace, lambda path, operation: True, cancelled).prepare({"operations": [op]})
        self.assertEqual(raised.exception.code, "TOOL_CANCELLED")
        self.assertEqual(self.guard.plans, [])

    def test_image_limits_include_all_before_and_after_images(self):
        op = self.operation()
        bounded = PatchPreflight(self.workspace, lambda path, operation: True, lambda: None, max_total_image_bytes=7)
        with self.assertRaises(WorkspaceError) as raised:
            bounded.prepare({"operations": [op]})
        self.assertEqual(raised.exception.code, "TOOL_LIMIT_EXCEEDED")


if __name__ == "__main__":
    unittest.main()
