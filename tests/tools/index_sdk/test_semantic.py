import asyncio
from dataclasses import replace
import hashlib
from multiprocessing import active_children
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
from time import monotonic
import unittest

from contracts.validation import ContractError, loads
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexQueryTools, IndexWorkspace, SemanticQuery
from devflow.tools.local_embeddings import LocalEmbeddings, SemanticSearchSettings, locked_model, offline_model_options
from devflow.tools.semantic_index import IndexSource, LocalSemanticIndex
from devflow.tools.validation import canonical_bytes, digest


class ActualSemanticTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        model_path = os.environ.get("DEVFLOW_TEST_MODEL_PATH")
        if not model_path:
            raise RuntimeError("Set DEVFLOW_TEST_MODEL_PATH to the verified offline model; this suite never downloads")
        cls.model = LocalEmbeddings(model_path)
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.workspace = WindowsWorkspace(cls.root)
        cls.identity = IndexWorkspace("workspace", "a" * 64, cls.workspace.root_identity)
        cls.raw = {
            "database.py": b'def save_record(connection, record):\n    """Store a customer record in the SQL database and commit the transaction."""\n    connection.execute("INSERT INTO customers VALUES (?)", record)\n    connection.commit()\n',
            "crypto.py": b'def encrypt_message(cipher, message):\n    """Encrypt private messages with an AES secret key."""\n    return cipher.encrypt(message)\n',
            "geometry.py": b'def triangle_area(base, height):\n    """Calculate the area of a triangle from base and height."""\n    return base * height / 2\n',
        }
        for path, content in cls.raw.items():
            (cls.root / path).write_bytes(content)
        cls.sources = tuple(IndexSource(path, content, hashlib.sha256(content).hexdigest())
                            for path, content in cls.raw.items())
        cls.index = asyncio.run(LocalSemanticIndex.build(cls.identity, cls.sources, cls.model,
            ExecutionControl(monotonic() + 60, lambda: False), access_guard=lambda path, operation: True))
        cls.snapshot = cls.index.snapshot()

    @classmethod
    def tearDownClass(cls):
        cls.index.close()
        cls.temporary.cleanup()

    def setUp(self):
        self.control = ExecutionControl(monotonic() + 60, lambda: False)

    def tools(self, index=None, guard=None):
        return IndexQueryTools(self.workspace, self.identity, access_guard=guard or (lambda path, operation: True),
            semantic_profile=self.index.profile, semantic_index=index or self.index)

    def request(self, query, **changes):
        args = {"query": query, "scope": ".", "top_k": 3}
        return replace(SemanticQuery(self.identity, self.index.profile, query, ".", 3, None, digest(args)), **changes)

    async def test_real_multilingual_ranking_and_current_source_text(self):
        for query, expected in (("save and commit a customer record to persistent storage", "database.py"),
                                ("\u8ba1\u7b97\u4e09\u89d2\u5f62\u9762\u79ef", "geometry.py"),
                                ("encrypt a private message using a secret key", "crypto.py")):
            result = await self.tools().semantic_search({"query": query, "scope": ".", "top_k": 3}, self.control)
            self.assertEqual(result.data["matches"][0]["path"], expected)
            self.assertTrue(result.data["coverage"]["complete"])
            self.assertIn("def ", result.data["matches"][0]["text"])
            self.assertEqual(result.data["matches"][0]["sha256"], hashlib.sha256(self.raw[expected]).hexdigest())
        self.assertEqual(active_children(), [])

    async def test_sqlite_ranking_matches_independent_exact_cosine(self):
        query = "SQL database customer transaction"
        vector, = await self.model.embed((query,), self.control)
        values = struct.unpack("<384f", vector)
        db = sqlite3.connect(":memory:")
        try:
            db.deserialize(self.snapshot)
            exact = []
            for path, packed in db.execute("SELECT path,vector FROM chunks"):
                candidate = struct.unpack("<384f", packed)
                cosine = sum(a * b for a, b in zip(values, candidate)) / (
                    sum(a * a for a in values) * sum(b * b for b in candidate)) ** .5
                exact.append((path, cosine))
        finally:
            db.close()
        page = await self.index.query(self.request(query), self.control)
        exact.sort(key=lambda item: (-item[1], item[0]))
        self.assertEqual([hit.path for hit in page.hits], [path for path, score in exact])
        for hit, (path, score) in zip(page.hits, exact):
            self.assertAlmostEqual(hit.score, score, places=5)

    async def test_restore_filters_permissions_before_ranking_and_consumer_refuses_stale_text(self):
        denied = {"database.py"}
        guard = lambda path, operation: path not in denied
        restored = LocalSemanticIndex.restore(self.snapshot, hashlib.sha256(self.snapshot).hexdigest(),
            self.identity, self.model, access_guard=guard)
        self.addCleanup(restored.close)
        page = await restored.query(self.request("save customer database records"), self.control)
        self.assertNotIn("database.py", [hit.path for hit in page.hits])
        self.assertEqual(page.coverage.excluded_files, 1)
        self.assertFalse(page.coverage.complete)
        denied.clear()
        (self.root / "database.py").write_bytes(b"# changed after indexing\n")
        try:
            result = await self.tools(restored, guard).semantic_search(
                {"query": "save customer database records", "scope": ".", "top_k": 3}, self.control)
            self.assertNotIn("database.py", [hit["path"] for hit in result.data["matches"]])
            self.assertGreater(result.data["coverage"]["stale_hits"], 0)
        finally:
            (self.root / "database.py").write_bytes(self.raw["database.py"])
        self.assertEqual(active_children(), [])

    async def test_cache_hash_profile_and_revision_binding_cannot_be_forged(self):
        with self.assertRaises(ContractError):
            LocalSemanticIndex.restore(self.snapshot, "0" * 64, self.identity, self.model, access_guard=lambda *args: True)
        for field in ("workspace", "profile", "revision", "coverage"):
            db = sqlite3.connect(":memory:")
            try:
                db.deserialize(self.snapshot)
                metadata = loads(db.execute("SELECT document FROM metadata").fetchone()[0])
                if field == "workspace":
                    metadata[field]["workspace_id"] = "foreign"
                elif field == "profile":
                    metadata[field]["embedding_sha256"] = "0" * 64
                elif field == "coverage":
                    metadata[field]["indexed_files"] = -1
                else:
                    metadata[field] = "0" * 64
                db.execute("UPDATE metadata SET document=?", (canonical_bytes(metadata),))
                db.commit()
                changed = db.serialize()
            finally:
                db.close()
            with self.subTest(field=field), self.assertRaises(ContractError):
                LocalSemanticIndex.restore(changed, hashlib.sha256(changed).hexdigest(), self.identity,
                    self.model, access_guard=lambda *args: True)
        with self.assertRaises(ContractError):
            await self.index.query(self.request("query", index_revision="foreign"), self.control)

    async def test_cancellation_and_deadline_reap_original_embedding_process(self):
        task = asyncio.create_task(self.model.embed(("database persistence",), self.control))
        await asyncio.sleep(.05)
        task.cancel()
        with self.assertRaises((ContractError, asyncio.CancelledError)):
            await task
        self.assertEqual(active_children(), [])
        with self.assertRaises(ContractError):
            await self.model.embed(("database persistence",), ExecutionControl(monotonic() + .03, lambda: False))
        self.assertEqual(active_children(), [])

    async def test_build_cancel_and_expiry_reap_tokenizer_and_inference_worker(self):
        task = asyncio.create_task(LocalSemanticIndex.build(self.identity, self.sources, self.model, self.control,
            access_guard=lambda *args: True))
        await asyncio.sleep(.05)
        task.cancel()
        task.cancel()
        with self.assertRaises((ContractError, asyncio.CancelledError)):
            await task
        self.assertEqual(active_children(), [])
        with self.assertRaises(ContractError):
            await LocalSemanticIndex.build(self.identity, self.sources, self.model,
                ExecutionControl(monotonic() + .03, lambda: False), access_guard=lambda *args: True)
        self.assertEqual(active_children(), [])

    async def test_explicit_build_and_context_limits_do_not_silently_truncate(self):
        with self.assertRaises(ContractError):
            await LocalSemanticIndex.build(self.identity, self.sources, self.model, self.control,
                access_guard=lambda path, operation: path != "crypto.py")
        with self.assertRaises(ContractError):
            await LocalSemanticIndex.build(self.identity, (replace(self.sources[0], sha256="0" * 64),),
                self.model, self.control, access_guard=lambda *args: True)
        with self.assertRaises(ContractError) as caught:
            await self.model.embed(("database " * 200,), self.control)
        self.assertEqual(caught.exception.code, "INDEX_EMBEDDING_LIMIT")
        self.assertEqual(active_children(), [])


class SemanticSettingsTests(unittest.TestCase):
    def test_default_off_never_touches_missing_weights_and_enabled_requires_explicit_path(self):
        self.assertIsNone(SemanticSearchSettings(model_path="Z:/absent/model").create_embeddings())
        with self.assertRaises(ContractError) as caught:
            SemanticSearchSettings(enabled=True).create_embeddings()
        self.assertEqual(caught.exception.code, "INDEX_MODEL_NOT_READY")
        options = offline_model_options()
        self.assertFalse(options["enabled_by_default"])
        self.assertFalse(options["runtime_network"])
        self.assertEqual(options["download_size_bytes"], 252139978)
        self.assertEqual(options["accepted_paths"], ["model_directory", "weight_file"])

    def test_user_selected_weight_path_uses_required_pinned_companions(self):
        model = LocalEmbeddings(str(Path(os.environ["DEVFLOW_TEST_MODEL_PATH"]) / "MODEL_OPTIMIZED.ONNX"))
        self.assertEqual(model.directory, Path(os.environ["DEVFLOW_TEST_MODEL_PATH"]))

    def test_locked_weights_deny_mutation_and_bad_manual_packages_are_rejected(self):
        directory = Path(os.environ["DEVFLOW_TEST_MODEL_PATH"])
        with locked_model(directory):
            with self.assertRaises(OSError):
                with (directory / "model_optimized.onnx").open("r+b"):
                    self.fail("A model writer was permitted during inference")
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(ContractError) as caught:
                LocalEmbeddings(temporary)
            self.assertEqual(caught.exception.code, "INDEX_MODEL_NOT_READY")
        with self.assertRaises(ContractError):
            LocalEmbeddings("relative/model_optimized.onnx")
        with self.assertRaises(ContractError):
            LocalEmbeddings(r"\\unreachable-model-server\models\model_optimized.onnx")


if __name__ == "__main__":
    unittest.main()
