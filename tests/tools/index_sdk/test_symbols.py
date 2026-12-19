import asyncio
from dataclasses import replace
import hashlib
from multiprocessing import active_children
import os
from pathlib import Path
import tempfile
from time import monotonic
import unittest

from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexQueryTools, IndexWorkspace, SymbolQuery
from devflow.tools.symbol_index import TreeSitterSymbols


@unittest.skipUnless(os.name == "nt", "Uses Windows workspace handles")
class ActualSymbolsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = WindowsWorkspace(self.root)
        self.identity = IndexWorkspace("workspace", "a" * 64, self.workspace.root_identity)
        self.parser = TreeSitterSymbols()
        self.tools = IndexQueryTools(self.workspace, self.identity, access_guard=lambda path, operation: True,
                                    symbol_profile=self.parser.profile, symbol_index=self.parser)
        self.arguments = {"path": "code.py", "language": "python", "symbol_kinds": ["class", "function", "method"],
                          "max_symbols": 100}
        self.control = ExecutionControl(monotonic() + 30, lambda: False)

    async def test_real_grammar_handles_decorated_async_nested_and_unicode_definitions(self):
        raw = ("@decorate\nclass Storage:\n    @staticmethod\n    async def save():\n"
               "        def nested():\n            pass\n        return nested\n"
               "def \u4fdd\u5b58():\n    pass\n").encode("utf-8")
        (self.root / "code.py").write_bytes(raw)
        result = await self.tools.get_symbols(self.arguments, self.control)
        self.assertEqual([(item["name"], item["kind"], item["parents"], item["start_line"], item["end_line"])
            for item in result.data["symbols"]], [("Storage", "class", [], 1, 7),
            ("save", "method", ["Storage"], 3, 7), ("nested", "function", ["Storage", "save"], 5, 6),
            ("\u4fdd\u5b58", "function", [], 8, 9)])
        self.assertTrue(result.data["complete"])
        self.assertEqual(result.data["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(active_children(), [])

    async def test_real_syntax_diagnostics_and_item_limits_are_partial(self):
        for raw, limit, code in ((b"def okay():\n    pass\ndef broken(\n", 100, "syntax_error"),
                                 (b"def one(): pass\ndef two(): pass\n", 1, "worker_limit")):
            (self.root / "code.py").write_bytes(raw)
            result = await self.tools.get_symbols({**self.arguments, "max_symbols": limit}, self.control)
            self.assertFalse(result.data["complete"])
            self.assertTrue(result.truncated)
            self.assertIn(code, [item["code"] for item in result.data["diagnostics"]])
        self.assertEqual(active_children(), [])

    async def test_bom_utf16_uses_original_hash_and_same_line_locations(self):
        raw = b"\xff\xfe" + "class Example:\r\n    def run(self): pass\r\n".encode("utf-16-le")
        (self.root / "code.py").write_bytes(raw)
        result = await self.tools.get_symbols(self.arguments, self.control)
        self.assertEqual(result.data["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(result.data["symbols"][1]["start_line"], 2)

    async def test_cancelled_and_expired_worker_never_survive_the_call(self):
        raw = b"def run(): pass\n"
        request = SymbolQuery(self.identity, self.parser.profile, "code.py", raw, hashlib.sha256(raw).hexdigest(),
                              ("function",), 100)
        task = asyncio.create_task(self.parser.parse(request, self.control))
        await asyncio.sleep(.03)
        task.cancel()
        with self.assertRaises((ContractError, asyncio.CancelledError)):
            await task
        self.assertEqual(active_children(), [])
        with self.assertRaises(ContractError):
            await self.parser.parse(request, ExecutionControl(monotonic() + .01, lambda: False))
        self.assertEqual(active_children(), [])

    async def test_profile_and_source_hash_changes_are_refused(self):
        raw = b"def run(): pass\n"
        request = SymbolQuery(self.identity, self.parser.profile, "code.py", raw, "0" * 64, ("function",), 100)
        with self.assertRaises(ContractError):
            await self.parser.parse(request, self.control)
        with self.assertRaises(ContractError):
            await self.parser.parse(replace(request, profile=replace(self.parser.profile, grammar_sha256="0" * 64)), self.control)
        self.assertEqual(active_children(), [])


if __name__ == "__main__":
    unittest.main()
