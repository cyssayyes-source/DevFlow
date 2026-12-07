from dataclasses import replace
import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from jsonschema import Draft202012Validator

from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.text_write import TextWritePreflight, text_write_schema


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


class _Guard:
    def __init__(self):
        self.plans = []

    def verify(self, plan):
        self.plans.append(plan)


@unittest.skipUnless(os.name == "nt", "Actual Windows identity and write evidence")
class TextWriteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.guard = _Guard()
        self.workspace = WindowsWorkspace(self.root, write_guard=self.guard)
        self.preflight = TextWritePreflight(self.workspace, lambda path, operation: True, lambda: None)

    def write(self, *, raw=None, content="new\n", path="file.txt"):
        creating = raw is None
        if not creating:
            (self.root / path).write_bytes(raw)
        return {"path": path, "mode": "create" if creating else "replace", "content": content,
                "before": {"exists": not creating, "sha256": None if creating else _sha(raw)},
                "encoding": "utf-8" if creating else "preserve", "newline": "lf" if creating else "preserve"}

    def edit(self, raw=b"user change\nold\nuntouched\n", **values):
        (self.root / "file.txt").write_bytes(raw)
        return {"path": "file.txt", "old_text": "old", "new_text": "new", "expected_sha256": _sha(raw), **values}

    def assert_code(self, code, operation, arguments):
        with self.assertRaises((WorkspaceError, ContractError)) as caught:
            getattr(self.preflight, operation)(arguments)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.guard.plans, [])

    def test_create_returns_exact_journal_plan_without_mutation(self):
        arguments = self.write()
        prepared = self.preflight.write_file(arguments)
        self.assertFalse((self.root / "file.txt").exists())
        self.assertEqual(self.guard.plans, [])
        self.assertEqual(prepared.total_image_bytes, 4)
        item, = prepared.files
        self.assertEqual(item.operation, "create")
        self.assertIsNone(item.before.content)
        self.assertFalse(item.plan.expected.exists)
        self.assertEqual(item.after, b"new\n")
        self.assertEqual(item.plan.after_sha256, _sha(item.after))
        result = self.workspace.write_file(item.plan.expected, item.after)
        self.assertEqual(result.status, "applied")
        self.assertEqual(self.guard.plans, [item.plan])
        self.assertEqual((self.root / "file.txt").read_bytes(), b"new\n")

    def test_replace_preserves_each_supported_encoding_bom_and_crlf(self):
        for encoding, bom in (("utf-8", b""), ("utf-8", b"\xef\xbb\xbf"),
                              ("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")):
            with self.subTest(encoding=encoding, bom=bom):
                raw = bom + "old\r\n\u4e2d\r\n".encode(encoding)
                arguments = self.write(raw=raw, content="new\r\n\u4e2d\r\n")
                prepared = self.preflight.write_file(arguments)
                item, = prepared.files
                self.assertEqual(item.before.content, raw)
                self.assertEqual(item.after, bom + "new\r\n\u4e2d\r\n".encode(encoding))
                self.assertEqual((self.root / "file.txt").read_bytes(), raw)
                self.assertEqual(prepared.total_image_bytes, len(raw) + len(item.after))

    def test_create_explicit_encodings_and_empty_text(self):
        for encoding, prefix in (("utf-8", b""), ("utf-8-sig", b"\xef\xbb\xbf"),
                                 ("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")):
            for content in ("", "line\r\n"):
                with self.subTest(encoding=encoding, content=content):
                    arguments = self.write(content=content)
                    arguments.update(encoding=encoding, newline="crlf")
                    raw = self.preflight.write_file(arguments).files[0].after
                    codec = "utf-8" if encoding == "utf-8-sig" else encoding
                    self.assertEqual(raw, prefix + content.encode(codec))

    def test_edit_preserves_user_changes_and_exact_bytes(self):
        for encoding, bom in (("utf-8", b""), ("utf-8", b"\xef\xbb\xbf"),
                              ("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")):
            with self.subTest(encoding=encoding, bom=bom):
                raw = bom + "user change\r\nold\r\nuntouched".encode(encoding)
                item, = self.preflight.edit_file(self.edit(raw)).files
                self.assertEqual(item.operation, "modify")
                self.assertEqual(item.after, bom + "user change\r\nnew\r\nuntouched".encode(encoding))
                self.assertEqual(item.before.content, raw)
                self.assertEqual((self.root / "file.txt").read_bytes(), raw)

    def test_edit_requires_all_exact_matches_and_explicit_multiple_count(self):
        arguments = self.edit(b"old old old")
        self.assert_code("EDIT_MATCH_COUNT_MISMATCH", "edit_file", arguments)
        arguments["expected_matches"] = 3
        item, = self.preflight.edit_file(arguments).files
        self.assertEqual(item.after, b"new new new")
        arguments["expected_matches"] = 4
        self.assert_code("EDIT_MATCH_COUNT_MISMATCH", "edit_file", arguments)

    def test_zero_case_sensitive_and_overlapping_matches_are_refused(self):
        arguments = self.edit(b"OLD")
        self.assert_code("EDIT_MATCH_COUNT_MISMATCH", "edit_file", arguments)
        arguments = self.edit(b"aaa", old_text="aa", expected_matches=2)
        self.assert_code("EDIT_MATCH_AMBIGUOUS", "edit_file", arguments)

    def test_empty_old_and_no_change_are_refused(self):
        arguments = self.edit()
        arguments["old_text"] = ""
        self.assert_code("TOOL_SCHEMA_VALIDATION_FAILED", "edit_file", arguments)
        arguments["old_text"] = arguments["new_text"] = "old"
        self.assert_code("EDIT_NO_CHANGE", "edit_file", arguments)

    def test_replace_and_edit_reject_changed_hash_and_preserve_current_file(self):
        for operation, arguments in (("write_file", self.write(raw=b"old\n")),
                                     ("edit_file", self.edit(b"old\n"))):
            with self.subTest(operation=operation):
                (self.root / "file.txt").write_bytes(b"user changed\n")
                self.assert_code("FILE_PRECONDITION_CHANGED", operation, arguments)
                self.assertEqual((self.root / "file.txt").read_bytes(), b"user changed\n")

    def test_original_plan_cannot_overwrite_a_later_user_change(self):
        for operation, arguments in (("write_file", self.write(raw=b"old\n")),
                                     ("edit_file", self.edit(b"old\n"))):
            with self.subTest(operation=operation):
                (self.root / "file.txt").write_bytes(b"old\n")
                item, = getattr(self.preflight, operation)(arguments).files
                (self.root / "file.txt").write_bytes(b"later user change\n")
                result = self.workspace.write_file(item.plan.expected, item.after)
                self.assertEqual(result.status, "not_applied")
                self.assertEqual((self.root / "file.txt").read_bytes(), b"later user change\n")

    def test_create_and_replace_existence_are_distinct_from_empty(self):
        creating = self.write()
        (self.root / "file.txt").write_bytes(b"")
        self.assert_code("FILE_PRECONDITION_CHANGED", "write_file", creating)
        replacing = self.write(raw=b"")
        self.assertEqual(self.preflight.write_file(replacing).files[0].before.content, b"")
        (self.root / "file.txt").unlink()
        self.assert_code("FILE_PRECONDITION_CHANGED", "write_file", replacing)

    def test_policies_and_before_image_must_match_write_mode(self):
        base = self.write()
        for values in ({"mode": "replace"}, {"encoding": "preserve"}, {"newline": "preserve"},
                       {"before": {"exists": True, "sha256": "a" * 64}}):
            with self.subTest(values=values), self.assertRaises(ContractError):
                self.preflight.write_file({**base, **values})
        replacing = self.write(raw=b"old\n")
        for values in ({"encoding": "utf-8"}, {"newline": "lf"},
                       {"before": {"exists": True, "sha256": "G" * 64}}):
            with self.subTest(values=values), self.assertRaises(ContractError):
                self.preflight.write_file({**replacing, **values})

    def test_unknown_binary_mixed_and_bare_cr_files_are_rejected(self):
        for raw in (b"\x80bad", b"old\x00", b"old\r\nline\n", b"old\rline"):
            with self.subTest(raw=raw):
                self.assert_code("ENCODING_UNSUPPORTED", "write_file", self.write(raw=raw))
                self.assert_code("ENCODING_UNSUPPORTED", "edit_file", self.edit(raw))

    def test_new_text_cannot_change_newlines_or_introduce_binary(self):
        self.assert_code("FILE_TEXT_POLICY_INVALID", "write_file",
                         self.write(raw=b"old\r\n", content="new\n"))
        self.assert_code("ENCODING_UNSUPPORTED", "edit_file",
                         self.edit(b"old\r\n", new_text="new\n"))
        self.assert_code("FILE_TEXT_POLICY_INVALID", "edit_file",
                         self.edit(b"old\r\n", old_text="old\r\n", new_text="new\n"))
        self.assert_code("ENCODING_UNSUPPORTED", "write_file", self.write(raw=b"old\n", content="new\x00"))
        self.assert_code("ENCODING_UNSUPPORTED", "edit_file", self.edit(new_text="new\x00"))
        self.assertEqual(self.preflight.edit_file(self.edit(b"old", new_text="new\n")).files[0].after, b"new\n")

    def test_denied_paths_are_not_read_and_stop_checkpoint_is_observed(self):
        class Unreadable:
            def inspect_file(self, path):
                raise AssertionError("Unauthorized read")
        arguments = self.write()
        denied = TextWritePreflight(Unreadable(), lambda path, operation: False, lambda: None)
        with self.assertRaises(WorkspaceError) as caught:
            denied.write_file(arguments)
        self.assertEqual(caught.exception.code, "FILE_ACCESS_DENIED")
        def stopped():
            raise WorkspaceError("TOOL_CANCELLED", "Stopped")
        cancelled = TextWritePreflight(Unreadable(), lambda path, operation: True, stopped)
        with self.assertRaises(WorkspaceError) as caught:
            cancelled.write_file(arguments)
        self.assertEqual(caught.exception.code, "TOOL_CANCELLED")

    def test_outside_alias_and_device_paths_fail_before_read(self):
        for path in ("../outside", "C:/outside", "NUL.txt", "file.txt:stream", "folder\\file", "file. "):
            with self.subTest(path=path):
                self.assert_code("PATH_INVALID", "write_file", self.write(path=path))

    def test_image_and_expansion_limits_fail_without_any_write(self):
        bounded = TextWritePreflight(self.workspace, lambda path, operation: True, lambda: None,
                                     max_file_bytes=16, max_total_image_bytes=20)
        arguments = self.write(raw=b"old\n", content="x" * 17)
        with self.assertRaises(WorkspaceError) as caught:
            bounded.write_file(arguments)
        self.assertEqual(caught.exception.code, "FILE_TOO_LARGE")
        arguments["content"] = "x" * 16
        bounded.write_file(arguments)
        aggregate = TextWritePreflight(self.workspace, lambda path, operation: True, lambda: None,
                                       max_file_bytes=16, max_total_image_bytes=19)
        with self.assertRaises(WorkspaceError) as caught:
            aggregate.write_file(arguments)
        self.assertEqual(caught.exception.code, "TOOL_LIMIT_EXCEEDED")
        arguments["content"] += "\n"
        with self.assertRaises(WorkspaceError):
            bounded.write_file(arguments)
        arguments = self.edit(b"xxxxxxxxxx", old_text="x", new_text="y" * 16, expected_matches=10)
        with self.assertRaises(WorkspaceError) as caught:
            bounded.edit_file(arguments)
        self.assertEqual(caught.exception.code, "FILE_TOO_LARGE")
        self.assertEqual((self.root / "file.txt").read_bytes(), b"xxxxxxxxxx")
        self.assertEqual(self.guard.plans, [])

    def test_invalid_observation_cannot_supply_a_foreign_image(self):
        arguments = self.edit(b"old\n")
        original = self.workspace.inspect_file("file.txt")
        for observation in (replace(original, content=b"foreign\n"),
                            replace(original, snapshot=replace(original.snapshot, path="other")),
                            replace(original, snapshot=replace(original.snapshot, identity=None))):
            class Broken:
                def inspect_file(self, path):
                    return observation
            preflight = TextWritePreflight(Broken(), lambda path, operation: True, lambda: None)
            with self.assertRaises(WorkspaceError) as caught:
                preflight.edit_file(arguments)
            self.assertEqual(caught.exception.code, "FILE_OBSERVATION_INVALID")

    def test_owned_arguments_cannot_change_during_authorized_read(self):
        arguments = self.write()
        def mutate(path, operation):
            arguments["content"] = "different"
            return True
        preflight = TextWritePreflight(self.workspace, mutate, lambda: None)
        self.assertEqual(preflight.write_file(arguments).files[0].after, b"new\n")

    def test_closed_schema_match_limits_and_unicode_validation(self):
        arguments = self.edit(b"old")
        for values in ({"expected_matches": 0}, {"expected_matches": True}, {"expected_matches": 1.0},
                       {"expected_matches": 1001}, {"expected_sha256": "A" * 64},
                       {"new_text": "\ud800"}, {"permission": "allow"}):
            with self.subTest(values=values), self.assertRaises(ContractError):
                self.preflight.edit_file({**arguments, **values})
        for operation in ("write_file", "edit_file"):
            schema = text_write_schema(operation)
            Draft202012Validator.check_schema(schema)
            schema["properties"].clear()
            self.assertTrue(text_write_schema(operation)["properties"])
        with self.assertRaises(ContractError):
            text_write_schema("write_file", 2)
        with self.assertRaises(ContractError):
            text_write_schema("write_file", True)


if __name__ == "__main__":
    unittest.main()
