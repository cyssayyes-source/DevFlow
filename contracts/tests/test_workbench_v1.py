import copy
import unittest

from contracts.validation import ContractError, validate
from contracts.workbench_v1 import MAX_DOCUMENT_BYTES, validate_workbench, workbench_from_json, workbench_to_json


def workspace():
    return {"id": "workspace_one", "name": "\u5de5\u4f5c\u533a",
            "canonical_root": "D:\\projects\\\u5de5\u4f5c\u533a",
            "created_at": "2026-12-07T00:00:00Z"}


class WorkbenchV1Tests(unittest.TestCase):
    def test_roundtrip_uses_frozen_workspace_and_preserves_unicode(self):
        value = workspace()
        validate("api.schema.json", value, "Workspace", version=2)
        page = {"items": [value], "next_cursor": "opaque_cursor"}
        encoded = workbench_to_json("WorkspacePage", page)
        self.assertIn(value["name"].encode("utf-8"), encoded)
        self.assertEqual(workbench_from_json("WorkspacePage", encoded), page)
        self.assertEqual(workbench_to_json("WorkspacePage", dict(reversed(list(page.items())))), encoded)
        self.assertEqual(workbench_from_json("WorkspacePage", b'{"items":[],"next_cursor":null}'),
                         {"items": [], "next_cursor": None})

    def test_query_defaults_and_exact_integer_boundaries(self):
        for value in ({}, {"limit": 1}, {"limit": 100}, {"cursor": "x"},
                      {"cursor": "x" * 2048, "limit": 50}):
            with self.subTest(value=value):
                self.assertEqual(workbench_from_json("ListWorkspacesQuery", workbench_to_json("ListWorkspacesQuery", value)), value)
        for limit in (0, 101, True, False, 1.0, "1", None):
            with self.subTest(limit=limit), self.assertRaises(ContractError):
                validate_workbench("ListWorkspacesQuery", {"limit": limit})
        for encoded in (b'{"limit":1.0}', b'{"limit":1e0}'):
            with self.subTest(encoded=encoded), self.assertRaises(ContractError):
                workbench_from_json("ListWorkspacesQuery", encoded)

    def test_query_is_closed_and_cursor_is_optional_nonempty_string(self):
        for value in ({"cursor": None}, {"cursor": ""}, {"cursor": "x" * 2049},
                      {"cursor": 1}, {"workspace_id": "workspace_one"}, {"limit": 1, "offset": 0}, []):
            with self.subTest(value=value), self.assertRaises(ContractError):
                validate_workbench("ListWorkspacesQuery", value)

    def test_page_count_and_cursor_bounds(self):
        page = {"items": [workspace() for _ in range(100)], "next_cursor": "x" * 2048}
        workbench_to_json("WorkspacePage", page)
        for changed in ({"items": page["items"] + [workspace()], "next_cursor": None},
                        {"items": [], "next_cursor": ""}, {"items": [], "next_cursor": "x" * 2049},
                        {"items": []}, {"items": [], "next_cursor": None, "total": 0}):
            with self.subTest(keys=list(changed)), self.assertRaises(ContractError):
                validate_workbench("WorkspacePage", changed)

    def test_invalid_workspace_cannot_enter_a_page(self):
        for key, replacement in (("created_at", "not-a-time"), ("id", ""),
                                 ("canonical_root", "x" * 4097), ("name", ""), ("root_identity", "1:2")):
            changed = copy.deepcopy(workspace())
            changed[key] = replacement
            with self.subTest(key=key), self.assertRaises(ContractError):
                workbench_to_json("WorkspacePage", {"items": [changed], "next_cursor": None})

    def test_json_utf8_duplicate_members_unknown_kind_and_surrogates(self):
        for document in (b'{"limit":1,"limit":2}', b'{"limit":NaN}', b'{"limit":Infinity}',
                         b'{"cursor":"\\ud800"}', b'\xff', b'{} trailing', b'\xff\xfe{\x00}\x00',
                         '{}', bytearray(b'{}')):
            with self.subTest(document=document), self.assertRaises(ContractError):
                workbench_from_json("ListWorkspacesQuery", document)
        for operation in (validate_workbench, workbench_to_json):
            with self.assertRaises(ContractError):
                operation("CreateWorkspace", {})
        with self.assertRaises(ContractError):
            workbench_from_json("CreateWorkspace", b'{}')
        with self.assertRaises(ContractError):
            workbench_to_json("ListWorkspacesQuery", {"cursor": "\ud800"})

    def test_json_byte_limit_is_enforced_before_decode(self):
        document = b'{}' + b' ' * (MAX_DOCUMENT_BYTES - 2)
        self.assertEqual(workbench_from_json("ListWorkspacesQuery", document), {})
        with self.assertRaises(ContractError):
            workbench_from_json("ListWorkspacesQuery", document + b' ')


if __name__ == "__main__":
    unittest.main()
