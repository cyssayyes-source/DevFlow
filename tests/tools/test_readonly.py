import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from contracts.tools import validate_tool_result
from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.readonly import ReadOnlyLimits, ReadOnlyTools
from devflow.tools.validation import SchemaCatalog, canonical_bytes


@unittest.skipUnless(os.name == "nt", "Real Windows handle tests")
class ReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.accesses = []
        self.denied = set()
        self.checks = 0
        self.workspace = WindowsWorkspace(self.root)
        self.tools = ReadOnlyTools(self.workspace, access_guard=self.guard, checkpoint=self.checkpoint)

    def guard(self, path, operation):
        self.accesses.append((path, operation))
        return (path, operation) not in self.denied

    def checkpoint(self):
        self.checks += 1

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def validate(self, name, args, observation):
        validate_tool_result(name, 1, {
            "call_id": "call-test", "tool_version": 1, "outcome": "succeeded",
            "summary": "Observed", "data": observation.data, "artifact_refs": [],
            "error_code": None, "evidence": [], "truncated": observation.truncated,
        }, call_id="call-test", arguments=args)

    def test_recursive_listing_pages_are_bound_to_inventory(self):
        for path in ("a.txt", "dir/b.txt", "dir/c.txt"):
            self.write(path, b"content")
        args = {"path": ".", "recursive": True, "max_entries": 2}
        first = self.tools.list_files(args)
        self.validate("list_files", args, first)
        self.assertEqual(first.data["entries"], [{"path": "a.txt", "kind": "file"},
                                                 {"path": "dir", "kind": "directory"}])
        self.assertTrue(first.truncated)
        self.assertLess(len(first.data["next_cursor"]), 2048)
        second_args = {**args, "cursor": first.data["next_cursor"]}
        second = self.tools.list_files(second_args)
        self.validate("list_files", second_args, second)
        self.assertEqual([item["path"] for item in second.data["entries"]], ["dir/b.txt", "dir/c.txt"])
        self.assertIsNone(second.data["next_cursor"])
        self.assertFalse(second.truncated)
        self.write("new.txt", b"new")
        with self.assertRaisesRegex(WorkspaceError, "inventory"):
            self.tools.list_files(second_args)

    def test_cursor_forgery_other_scope_and_other_instance_rejected(self):
        self.write("a.txt", b"a")
        self.write("b.txt", b"b")
        args = {"path": ".", "recursive": False, "max_entries": 1}
        cursor = self.tools.list_files(args).data["next_cursor"]
        raw = bytearray(base64.urlsafe_b64decode(cursor))
        raw[-2] ^= 1
        for invalid in (base64.urlsafe_b64encode(raw).decode(), "not-a-cursor"):
            with self.assertRaises(WorkspaceError):
                self.tools.list_files({**args, "cursor": invalid})
        with self.assertRaises(WorkspaceError):
            self.tools.list_files({**args, "recursive": True, "cursor": cursor})
        other = ReadOnlyTools(self.workspace, access_guard=self.guard, checkpoint=self.checkpoint)
        with self.assertRaises(WorkspaceError):
            other.list_files({**args, "cursor": cursor})

    def test_two_real_listing_pages_validate_against_nullable_catalog_schema(self):
        schema = {"$id": "urn:test:list-files-output", "type": "object", "additionalProperties": False,
                  "required": ["entries", "next_cursor"], "properties": {
                      "entries": {"type": "array", "maxItems": 2, "items": {
                          "type": "object", "additionalProperties": False, "required": ["path", "kind"],
                          "properties": {"path": {"type": "string", "maxLength": 4096},
                                         "kind": {"type": "string", "enum": ["file", "directory"], "maxLength": 9}}}},
                      "next_cursor": {"type": ["string", "null"], "maxLength": 2048}}}
        data = canonical_bytes(schema)
        sha = hashlib.sha256(data).hexdigest()
        artifact = {"artifact_id": "listing_schema", "sha256": sha, "size_bytes": len(data), "classification": "restricted_raw"}
        ref = {"schema_id": schema["$id"], "sha256": sha, "document_ref": artifact}
        catalog = SchemaCatalog(lambda reference, maximum: data)
        self.write("a.txt", b"a")
        self.write("b.txt", b"b")
        args = {"path": ".", "recursive": False, "max_entries": 1}
        first = self.tools.list_files(args)
        self.assertIsInstance(first.data["next_cursor"], str)
        catalog.validate(ref, first.data, 8192)
        second = self.tools.list_files({**args, "cursor": first.data["next_cursor"]})
        self.assertIsNone(second.data["next_cursor"])
        catalog.validate(ref, second.data, 8192)
        self.assertEqual([item["path"] for page in (first, second) for item in page.data["entries"]], ["a.txt", "b.txt"])
        with self.assertRaises(ContractError):
            catalog.validate(ref, {**second.data, "next_cursor": False}, 8192)

    def test_read_original_hash_unicode_encodings_and_line_range(self):
        fixtures = [(b"\xef\xbb\xbfalpha\r\nbeta\r\ngamma\n", "utf-8-sig"),
                    (b"\xff\xfe" + "alpha\r\nbeta\r\ngamma\n".encode("utf-16-le"), "utf-16-le"),
                    (b"\xfe\xff" + "alpha\r\nbeta\r\ngamma\n".encode("utf-16-be"), "utf-16-be")]
        for original, encoding in fixtures:
            with self.subTest(encoding=encoding):
                self.write("file.txt", original)
                args = {"path": "file.txt", "start_line": 2, "max_lines": 1,
                        "expected_sha256": hashlib.sha256(original).hexdigest()}
                result = self.tools.read_file(args)
                self.validate("read_file", args, result)
                self.assertEqual(result.data["lines"], ["beta"])
                self.assertEqual(result.data["encoding"], encoding)
                self.assertEqual(result.data["sha256"], hashlib.sha256(original).hexdigest())
                self.assertTrue(result.truncated)
                self.assertEqual((self.root / "file.txt").read_bytes(), original)
                self.assertIsNotNone(result.evidence["file"]["identity"])

    def test_read_empty_beyond_end_missing_and_changed_precondition(self):
        self.write("empty.txt", b"")
        args = {"path": "empty.txt", "start_line": 1, "max_lines": 2}
        result = self.tools.read_file(args)
        self.assertEqual(result.data["lines"], [])
        self.assertFalse(result.truncated)
        self.write("file.txt", b"one\ntwo")
        result = self.tools.read_file({**args, "path": "file.txt", "start_line": 3})
        self.assertEqual(result.data["lines"], [])
        self.assertFalse(result.truncated)
        with self.assertRaises(WorkspaceError):
            self.tools.read_file({**args, "expected_sha256": "0" * 64})
        with self.assertRaises(WorkspaceError):
            self.tools.read_file({**args, "path": "missing.txt"})

    def test_read_unknown_encoding_binary_and_aliases_rejected(self):
        for content in (b"\xffbad", b"a\x00b"):
            self.write("File.txt", content)
            with self.assertRaises(WorkspaceError):
                self.tools.read_file({"path": "File.txt", "start_line": 1, "max_lines": 1})
        for path in ("file.txt", "../File.txt", "File.txt:stream", "File.txt."):
            with self.assertRaises((WorkspaceError, ContractError)):
                self.tools.read_file({"path": path, "start_line": 1, "max_lines": 1})

    def test_read_and_list_permissions_do_not_imply_each_other(self):
        self.write("secret.txt", b"private")
        self.denied.add(("secret.txt", "read"))
        with patch.object(self.workspace, "inspect_file", wraps=self.workspace.inspect_file) as inspect:
            with self.assertRaises(WorkspaceError):
                self.tools.read_file({"path": "secret.txt", "start_line": 1, "max_lines": 1})
            inspect.assert_not_called()
        listing = self.tools.list_files({"path": ".", "recursive": False, "max_entries": 10})
        self.assertEqual(listing.data["entries"][0]["path"], "secret.txt")
        search = self.tools.search_text({"path": ".", "query": "private", "case_sensitive": True, "max_matches": 10})
        self.assertEqual(search.data["matches"], [])
        self.assertTrue(search.truncated)
        self.denied.add(("secret.txt", "list"))
        listing = self.tools.list_files({"path": ".", "recursive": False, "max_entries": 10})
        self.assertEqual(listing.data["entries"], [])
        self.assertNotIn("secret.txt", json.dumps(listing.evidence))
        self.assertTrue(listing.truncated)

    def test_search_is_literal_casefolded_and_observes_full_file_hash(self):
        original = "a.*b\nAXXXB\nStra\u00dfe\nSTRASSE\n".encode()
        self.write("folder/file.txt", original)
        args = {"path": "folder", "query": "a.*b", "case_sensitive": True, "max_matches": 10}
        result = self.tools.search_text(args)
        self.validate("search_text", args, result)
        self.assertEqual([item["line"] for item in result.data["matches"]], [1])
        self.assertFalse(result.truncated)
        folded = self.tools.search_text({**args, "query": "strasse", "case_sensitive": False})
        self.assertEqual([item["line"] for item in folded.data["matches"]], [3, 4])
        self.assertEqual(folded.data["matches"][0]["sha256"], hashlib.sha256(original).hexdigest())
        exact = self.tools.search_text({**args, "path": "folder/file.txt", "query": "STRASSE"})
        self.assertEqual([item["line"] for item in exact.data["matches"]], [4])

    def test_search_limit_is_not_mistaken_for_complete_coverage(self):
        self.write("a.txt", b"hit\nhit\nlast")
        args = {"path": ".", "query": "hit", "case_sensitive": True, "max_matches": 1}
        result = self.tools.search_text(args)
        self.validate("search_text", args, result)
        self.assertEqual(len(result.data["matches"]), 1)
        self.assertTrue(result.truncated)
        exact = self.tools.search_text({**args, "max_matches": 2})
        self.assertEqual(len(exact.data["matches"]), 2)
        self.assertFalse(exact.truncated)

    def test_output_and_scan_limits_are_enforced(self):
        self.write("long.txt", b"x" * 70000 + b"\n" + b"x" * 70000)
        args = {"path": "long.txt", "start_line": 1, "max_lines": 2}
        result = self.tools.read_file(args)
        self.validate("read_file", args, result)
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.data["lines"][0]), 65536)
        small = ReadOnlyTools(self.workspace, access_guard=self.guard, checkpoint=self.checkpoint,
                              limits=ReadOnlyLimits(max_result_bytes=8192))
        result = small.read_file(args)
        self.assertTrue(result.truncated)
        self.assertLessEqual(len(json.dumps(result.data).encode()), 8192)
        search = self.tools.search_text({"path": "long.txt", "query": "x", "case_sensitive": True, "max_matches": 10})
        self.assertEqual(len(search.data["matches"][0]["text"]), 4096)
        self.assertTrue(search.truncated)
        self.write("second.txt", b"other")
        limited = ReadOnlyTools(self.workspace, access_guard=self.guard, checkpoint=self.checkpoint,
                                limits=ReadOnlyLimits(max_scan_entries=1))
        with self.assertRaises(WorkspaceError):
            limited.list_files({"path": ".", "recursive": True, "max_entries": 10})

    def test_links_are_reported_without_following_and_cannot_be_read(self):
        self.write("original.txt", b"private")
        os.link(self.root / "original.txt", self.root / "hard.txt")
        with tempfile.TemporaryDirectory() as outside:
            Path(outside, "secret.txt").write_bytes(b"outside-secret")
            junction = self.root / "junction"
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(junction), outside],
                           check=True, capture_output=True)
            try:
                result = self.tools.list_files({"path": ".", "recursive": True, "max_entries": 10})
                self.assertEqual({item["path"]: item["kind"] for item in result.data["entries"]},
                                 {"hard.txt": "unsupported", "junction": "link", "original.txt": "unsupported"})
                for path in ("hard.txt", "junction/secret.txt"):
                    with self.assertRaises(WorkspaceError):
                        self.tools.read_file({"path": path, "start_line": 1, "max_lines": 1})
                search = self.tools.search_text({"path": ".", "query": "secret", "case_sensitive": True, "max_matches": 10})
                self.assertEqual(search.data["matches"], [])
                self.assertTrue(search.truncated)
                with self.assertRaises(WorkspaceError):
                    self.tools.search_text({"path": "junction", "query": "secret", "case_sensitive": True, "max_matches": 10})
            finally:
                junction.rmdir()

    def test_cancellation_propagates_and_closes_directory_handles(self):
        self.write("dir/file.txt", b"line\n" * 20)
        class Cancelled(Exception):
            pass
        def cancel():
            self.checks += 1
            if self.checks > 5:
                raise Cancelled()
        tool = ReadOnlyTools(self.workspace, access_guard=self.guard, checkpoint=cancel)
        with self.assertRaises(Cancelled):
            tool.list_files({"path": ".", "recursive": True, "max_entries": 10})
        (self.root / "dir").rename(self.root / "renamed")
        self.assertTrue((self.root / "renamed" / "file.txt").exists())

    def test_validates_arguments_before_observation(self):
        with patch.object(self.workspace, "inspect_file") as inspect:
            for args in ({"path": "x", "start_line": 1, "max_lines": 0},
                         {"path": "x", "start_line": 1, "max_lines": 2, "extra": True}):
                with self.assertRaises(ContractError):
                    self.tools.read_file(args)
            inspect.assert_not_called()

    def test_search_read_limit_and_depth_limit_fail_closed(self):
        self.write("a/b/file.txt", b"hit")
        deep = ReadOnlyTools(self.workspace, access_guard=self.guard, checkpoint=self.checkpoint,
                            limits=ReadOnlyLimits(max_depth=1))
        with self.assertRaises(WorkspaceError):
            deep.list_files({"path": ".", "recursive": True, "max_entries": 10})
        bounded = ReadOnlyTools(self.workspace, access_guard=self.guard, checkpoint=self.checkpoint,
                               limits=ReadOnlyLimits(max_total_read_bytes=2))
        with self.assertRaises(WorkspaceError):
            bounded.search_text({"path": "a/b/file.txt", "query": "hit",
                                 "case_sensitive": True, "max_matches": 10})


if __name__ == "__main__":
    unittest.main()
