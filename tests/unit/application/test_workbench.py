"""Workbench cursor and admission checks without starting the desktop runtime."""

import unittest
from unittest.mock import create_autospec

from devflow.application.common.errors import QueryError
from devflow.application.workbench.queries import WorkbenchStore
from devflow.application.workbench.service import WorkbenchQueries


class WorkbenchPageTests(unittest.TestCase):
    def setUp(self):
        self.store = create_autospec(WorkbenchStore, instance=True, spec_set=True)
        self.queries = WorkbenchQueries(self.store)

    def test_invalid_requests_do_not_open_storage(self):
        for limit in (True, 0, 101):
            with self.subTest(limit=limit), self.assertRaises(QueryError) as error:
                self.queries.sessions(limit=limit)
            self.assertEqual(error.exception.code, "INVALID_PAGE_LIMIT")
        with self.assertRaises(QueryError) as error:
            self.queries.workspaces(cursor="invalid")
        self.assertEqual(error.exception.code, "INVALID_WORKBENCH_CURSOR")
        self.store.page.assert_not_called()

    def test_page_requests_one_extra_row_and_resumes_inside_original_ceiling(self):
        rows = [
            {"ordinal": n, "id": f"workspace_{n}", "name": "Workspace",
             "canonical_root": f"D:/work/{n}", "created_at": "2026-12-01T00:00:00Z"}
            for n in (3, 8)
        ]
        self.store.page.return_value = (8, rows)
        first = self.queries.workspaces(limit=1)
        self.store.page.assert_called_once_with("workspaces", None, 2)
        self.assertEqual([item["id"] for item in first["items"]], ["workspace_3"])
        self.store.page.return_value = (8, rows[1:])
        last = self.queries.workspaces(cursor=first["next_cursor"], limit=1)
        self.store.page.assert_called_with("workspaces", (3, 8), 2)
        self.assertIsNone(last["next_cursor"])
