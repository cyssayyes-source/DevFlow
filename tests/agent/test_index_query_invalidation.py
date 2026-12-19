"""Opt-in real vector results crossing current workspace/permission changes."""

import asyncio
import hashlib
from multiprocessing import active_children
import os
from pathlib import Path
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.models import WorkspaceError
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexQueryTools, IndexWorkspace
from devflow.tools.local_embeddings import LocalEmbeddings
from devflow.tools import semantic_index


@unittest.skipUnless(os.name == "nt", "Requires rooted Windows file observations")
class IndexQueryInvalidationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = LocalEmbeddings(os.environ["DEVFLOW_TEST_MODEL_PATH"])
        cls.temporary = tempfile.TemporaryDirectory(prefix="devflow-b-index-invalidation-")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.content = b'def save_invoice(connection, invoice):\n    """Save an invoice in the database."""\n    connection.execute("INSERT INTO invoices VALUES (?)", invoice)\n'
        (cls.root / "invoice.py").write_bytes(cls.content)
        cls.workspace = WindowsWorkspace(cls.root)
        cls.identity = IndexWorkspace("query-invalidation", "a" * 64, cls.workspace.root_identity)
        index = asyncio.run(semantic_index.LocalSemanticIndex.build(cls.identity,
            (semantic_index.IndexSource("invoice.py", cls.content, hashlib.sha256(cls.content).hexdigest()),),
            cls.model, ExecutionControl(monotonic() + 60, lambda: False),
            access_guard=lambda path, operation: True))
        try:
            cls.snapshot = index.snapshot()
        finally:
            index.close()

    async def asyncSetUp(self):
        self.denied = set()
        self.guard = lambda path, operation: (path, operation) not in self.denied
        self.index = semantic_index.LocalSemanticIndex.restore(self.snapshot,
            hashlib.sha256(self.snapshot).hexdigest(), self.identity, self.model, access_guard=self.guard)
        self.addCleanup(self.index.close)
        self.tools = IndexQueryTools(self.workspace, self.identity, access_guard=self.guard,
            semantic_profile=self.index.profile, semantic_index=self.index)

    async def query_across(self, change):
        ranked, release = asyncio.Event(), asyncio.Event()
        original = semantic_index.run_local
        calls = []

        async def hold_ranked(operation, request, control, **options):
            result = await original(operation, request, control, **options)
            self.assertEqual(operation, "semantic")
            self.assertTrue(result)
            self.assertTrue(all(hit["path"] == "invoice.py" for hit in result))
            self.assertEqual(active_children(), [])
            calls.append(operation)
            ranked.set()
            await release.wait()
            return result

        with patch.object(semantic_index, "run_local", side_effect=hold_ranked):
            task = asyncio.create_task(self.tools.semantic_search({"query": "save invoice database",
                "scope": ".", "top_k": 5, "index_revision": self.index.revision},
                ExecutionControl(monotonic() + 60, lambda: False)))
            try:
                await asyncio.wait_for(ranked.wait(), 60)
                self.assertFalse(task.done())
                change()
            finally:
                release.set()
                result, = await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(calls, ["semantic"])
        self.assertEqual(active_children(), [])
        self.assertEqual(self.index.snapshot(), self.snapshot)
        return result

    async def test_changed_file_after_ranking_cannot_publish_original_excerpt(self):
        changed = b"# replaced while the original semantic query was pending\n"
        try:
            result = await self.query_across(lambda: (self.root / "invoice.py").write_bytes(changed))
            self.assertNotIsInstance(result, BaseException)
            self.assertEqual(result.data["matches"], [])
            self.assertGreater(result.data["coverage"]["stale_hits"], 0)
            self.assertFalse(result.data["coverage"]["complete"])
            self.assertTrue(result.truncated)
            self.assertEqual(result.evidence["file_observations"], [])
            self.assertEqual((self.root / "invoice.py").read_bytes(), changed)
        finally:
            (self.root / "invoice.py").write_bytes(self.content)

    async def test_revoked_file_after_ranking_is_removed_before_workspace_read(self):
        observed = []
        original = self.workspace.inspect_file

        def read(path):
            observed.append(path)
            return original(path)

        with patch.object(self.workspace, "inspect_file", side_effect=read):
            result = await self.query_across(lambda: self.denied.add(("invoice.py", "read")))
        self.assertNotIsInstance(result, BaseException)
        self.assertEqual(observed, [])
        self.assertEqual(result.data["matches"], [])
        self.assertGreater(result.data["coverage"]["excluded_files"], 0)
        self.assertFalse(result.data["coverage"]["complete"])
        self.assertTrue(result.truncated)
        self.assertEqual(result.evidence["file_observations"], [])
        self.assertEqual(result.evidence["bytes_read"], 0)

    async def test_revoked_listing_after_ranking_refuses_entire_result(self):
        result = await self.query_across(lambda: self.denied.add((".", "list")))
        self.assertIsInstance(result, (WorkspaceError, ContractError))
        self.assertEqual(result.code, "FILE_ACCESS_DENIED")


def actual_suite():
    return unittest.defaultTestLoader.loadTestsFromTestCase(IndexQueryInvalidationTests)


def load_tests(loader, tests, pattern):
    # Explicit local model provisioning is required; never download during discovery.
    return unittest.TestSuite()


if __name__ == "__main__":
    raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(actual_suite()).wasSuccessful())
