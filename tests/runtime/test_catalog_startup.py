"""Startup catalog verification uses bounded connections without caching facts."""

import time
import sqlite3
import unittest
from unittest.mock import patch

from devflow.runtime.desktop_agent import prepare_desktop_agent
from devflow.runtime.desktop_readonly import prepare_desktop_readonly
from tests.runtime.support import RuntimeFixture


class CatalogStartupTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()

    def verify_connections(self, prepare, expected_tools):
        connections = []
        connect = self.db._connect

        def tracked(*, readonly=False):
            connection = connect(readonly=readonly)
            if readonly:
                connections.append(connection)
            return connection

        with patch.object(self.db, "_connect", tracked):
            started = time.perf_counter()
            _, registry = prepare(self.db, self.health, self.lease, self.store)
            elapsed = time.perf_counter() - started
        self.assertEqual(set(registry.catalog.tools), expected_tools)
        self.assertLessEqual(len(connections), 8)
        for connection in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        print(f"{prepare.__name__}: {elapsed:.3f}s, {len(connections)} readonly connections", flush=True)

    def test_combined_catalog_has_bounded_read_connections(self):
        self.verify_connections(prepare_desktop_agent, {
            "list_files", "read_file", "search_text", "apply_patch", "execute_process",
            "list_directory", "write_file", "edit_file", "search_skills", "read_skill",
        })

    def test_readonly_catalog_has_bounded_read_connections(self):
        self.verify_connections(prepare_desktop_readonly, {"list_files", "read_file", "search_text"})


if __name__ == "__main__":
    unittest.main()
