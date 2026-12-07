from dataclasses import replace
import hashlib
import math
import os
from pathlib import Path
import tempfile
from time import monotonic
import unittest

from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import (
    IndexCoverage, IndexQueryTools, IndexWorkspace, ParseDiagnostic, SemanticHit,
    SemanticPage, SemanticProfile, SymbolLocation, SymbolPage, SymbolProfile,
)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


class _SemanticFixture:
    """A port fixture, not a vector engine or index-delivery assertion."""
    def __init__(self, response):
        self.response = response
        self.requests = []

    async def query(self, request, control):
        self.requests.append(request)
        return self.response(request)


class _SymbolFixture:
    """A port fixture, not a Tree-sitter engine or parsing assertion."""
    def __init__(self, response):
        self.response = response
        self.requests = []

    async def parse(self, request, control):
        self.requests.append(request)
        return self.response(request)


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace read verification")
class IndexQueryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = WindowsWorkspace(self.root)
        self.identity = IndexWorkspace("workspace_test", "a" * 64, self.workspace.root_identity)
        self.semantic_profile = SemanticProfile("b" * 64, "c" * 64, "d" * 64)
        self.symbol_profile = SymbolProfile("e" * 64, "f" * 64, "1" * 64)
        self.control = ExecutionControl(monotonic() + 30, lambda: False)
        self.semantic_args = {"query": "how are records persisted?", "scope": ".", "top_k": 10}
        self.symbol_args = {"path": "code.py", "language": "python", "symbol_kinds": ["class", "function", "method"], "max_symbols": 10}
        self.raw = b"class Storage:\r\n    def save(self):\r\n        pass\r\n"
        (self.root / "code.py").write_bytes(self.raw)
        self.reads = []
        actual = self.workspace
        observed = self.reads
        class Watched:
            def inspect_file(self, path):
                observed.append(path)
                return actual.inspect_file(path)
        self.watched = Watched()

    def tools(self, *, semantic=None, symbols=None, guard=None, **limits):
        return IndexQueryTools(self.watched, self.identity, access_guard=guard or (lambda path, operation: True),
            semantic_profile=self.semantic_profile, semantic_index=semantic,
            symbol_profile=self.symbol_profile, symbol_index=symbols, **limits)

    def page(self, request, hits=None):
        return SemanticPage(request.workspace, request.profile, request.query_sha256, "revision_1",
                            IndexCoverage(request.scope, "2" * 64, 1, 0, 0, True),
                            tuple(hits if hits is not None else [SemanticHit("code.py", _sha(self.raw), 2, 3, .9)]))

    def parsed(self, request):
        return SymbolPage(request.workspace, request.profile, request.path, request.sha256,
            (SymbolLocation("Storage", "class", (), 1, 3),
             SymbolLocation("save", "method", ("Storage",), 2, 3)), (), True)

    async def assert_code(self, code, operation, arguments, tools):
        with self.assertRaises((WorkspaceError, ContractError)) as caught:
            await getattr(tools, operation)(arguments, self.control)
        self.assertEqual(caught.exception.code, code)

    async def test_unready_ports_do_not_fallback_or_build(self):
        tools = self.tools()
        await self.assert_code("INDEX_NOT_READY", "semantic_search", self.semantic_args, tools)
        await self.assert_code("INDEX_NOT_READY", "get_symbols", self.symbol_args, tools)
        self.assertEqual(self.reads, [])
        empty = _SemanticFixture(lambda request: None)
        await self.assert_code("INDEX_NOT_READY", "semantic_search", self.semantic_args, self.tools(semantic=empty))
        self.assertEqual(len(empty.requests), 1)
        self.assertEqual(self.reads, [])

    async def test_semantic_locators_produce_current_authorized_original_text(self):
        provider = _SemanticFixture(self.page)
        result = await self.tools(semantic=provider).semantic_search(self.semantic_args, self.control)
        self.assertEqual(result.data["matches"], [{"path": "code.py", "sha256": _sha(self.raw),
            "start_line": 2, "end_line": 3, "score": .9, "text": "    def save(self):\n        pass"}])
        self.assertEqual(result.data["index_revision"], "revision_1")
        self.assertTrue(result.data["coverage"]["complete"])
        self.assertFalse(result.truncated)
        self.assertEqual(result.evidence["bytes_read"], len(self.raw))
        self.assertEqual(result.evidence["file_observations"][0]["sha256"], _sha(self.raw))
        self.assertEqual(provider.requests[0].workspace, self.identity)
        self.assertEqual(provider.requests[0].profile, self.semantic_profile)
        self.assertFalse(hasattr(provider.requests[0], "build"))

    async def test_stale_deleted_and_denied_hits_are_filtered_without_source_leak(self):
        (self.root / "code.py").write_bytes(b"user changed\n")
        hits = [SemanticHit("code.py", _sha(self.raw), 1, 1, .9),
                SemanticHit("deleted.py", "3" * 64, 1, 1, .8),
                SemanticHit("secret.py", "4" * 64, 1, 1, .7)]
        provider = _SemanticFixture(lambda request: self.page(request, hits))
        result = await self.tools(semantic=provider, guard=lambda path, operation: path != "secret.py").semantic_search(self.semantic_args, self.control)
        self.assertEqual(result.data["matches"], [])
        self.assertEqual(result.data["coverage"]["stale_hits"], 2)
        self.assertEqual(result.data["coverage"]["denied_hits"], 1)
        self.assertEqual(result.evidence["file_observations"], [])
        self.assertNotIn("secret.py", self.reads)
        self.assertTrue(result.truncated)
        self.assertFalse(result.data["coverage"]["complete"])

    async def test_fixed_workspace_profile_query_and_revision_cannot_be_rebound(self):
        mutations = [lambda page: replace(page, workspace=replace(self.identity, workspace_id="foreign")),
                     lambda page: replace(page, profile=replace(self.semantic_profile, index_sha256="0" * 64)),
                     lambda page: replace(page, query_sha256="0" * 64)]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                provider = _SemanticFixture(lambda request: mutate(self.page(request)))
                await self.assert_code("INDEX_BINDING_MISMATCH", "semantic_search", self.semantic_args, self.tools(semantic=provider))
        provider = _SemanticFixture(self.page)
        await self.assert_code("INDEX_REVISION_MISMATCH", "semantic_search", {**self.semantic_args, "index_revision": "revision_2"}, self.tools(semantic=provider))
        self.assertEqual(self.reads, [])

    async def test_outside_duplicate_nonfinite_and_invalid_ranges_are_not_results(self):
        invalid = [[SemanticHit("outside/file.py", _sha(self.raw), 1, 1, .8)],
                   [SemanticHit("code.py", _sha(self.raw), 0, 1, .8)],
                   [SemanticHit("code.py", _sha(self.raw), 1, 1, math.nan)],
                   [SemanticHit("code.py", _sha(self.raw), 1, 1, 1.1)],
                   [SemanticHit("code.py", _sha(self.raw), 1, 1, .8)] * 2,
                   [SemanticHit("code.py", _sha(self.raw), 1, 1, .5), SemanticHit("code.py", _sha(self.raw), 2, 2, .9)],
                   [SemanticHit("code.py", _sha(self.raw), 1, 1000, .8)]]
        for hits in invalid:
            with self.subTest(hits=hits):
                args = {**self.semantic_args, "scope": "code.py"}
                provider = _SemanticFixture(lambda request: self.page(request, hits))
                await self.assert_code("INDEX_RESULT_INVALID", "semantic_search", args, self.tools(semantic=provider))

    async def test_coverage_and_candidate_limits_are_enforced(self):
        mutations = [lambda page: replace(page, coverage=replace(page.coverage, scope="foreign")),
                     lambda page: replace(page, coverage=replace(page.coverage, failed_files=1)),
                     lambda page: replace(page, coverage=replace(page.coverage, indexed_files=-1)),
                     lambda page: replace(page, hits=page.hits * 11)]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                provider = _SemanticFixture(lambda request: mutate(self.page(request)))
                await self.assert_code("INDEX_RESULT_INVALID", "semantic_search", self.semantic_args, self.tools(semantic=provider))

    async def test_unreadable_long_and_aggregate_read_limits_are_explicit(self):
        raw = b"x" * 16385
        (self.root / "code.py").write_bytes(raw)
        provider = _SemanticFixture(lambda request: self.page(request, [SemanticHit("code.py", _sha(raw), 1, 1, .8)]))
        result = await self.tools(semantic=provider).semantic_search(self.semantic_args, self.control)
        self.assertEqual(result.data["coverage"]["limited_hits"], 1)
        self.assertEqual(result.data["matches"], [])
        self.assertTrue(result.truncated)
        from unittest.mock import patch
        with patch.object(self.workspace, "inspect_file", side_effect=AssertionError("Read budget must be reserved before I/O")):
            await self.assert_code("TOOL_SCAN_LIMIT", "semantic_search", self.semantic_args,
                                   self.tools(semantic=provider, max_total_read_bytes=10))
        (self.root / "code.py").write_bytes(b"\x80unsupported")
        result = await self.tools(semantic=provider).semantic_search(self.semantic_args, self.control)
        self.assertEqual(result.data["coverage"]["unreadable_hits"], 1)

    async def test_provider_partial_coverage_cannot_be_complete_empty_success(self):
        provider = _SemanticFixture(lambda request: replace(self.page(request, []),
            coverage=IndexCoverage(request.scope, "2" * 64, 0, 1, 1, False)))
        result = await self.tools(semantic=provider).semantic_search(self.semantic_args, self.control)
        self.assertEqual(result.data["matches"], [])
        self.assertFalse(result.data["coverage"]["complete"])
        self.assertTrue(result.truncated)

    async def test_failed_source_reads_consume_the_original_aggregate_budget(self):
        invalid = b"\x80invalid"
        for name in ("one.py", "two.py", "three.py"):
            (self.root / name).write_bytes(invalid)
        hits = [SemanticHit(name, _sha(invalid), 1, 1, score) for name, score in
                (("one.py", .9), ("two.py", .8), ("three.py", .7))]
        provider = _SemanticFixture(lambda request: self.page(request, hits))
        await self.assert_code("TOOL_SCAN_LIMIT", "semantic_search", self.semantic_args,
            self.tools(semantic=provider, max_file_bytes=len(invalid), max_total_read_bytes=2 * len(invalid)))
        self.assertEqual(self.reads, ["one.py", "two.py"])

    async def test_verified_small_reads_release_unused_reserved_bytes(self):
        (self.root / "other.py").write_bytes(self.raw)
        hits = [SemanticHit("code.py", _sha(self.raw), 1, 1, .9),
                SemanticHit("other.py", _sha(self.raw), 1, 1, .8)]
        provider = _SemanticFixture(lambda request: self.page(request, hits))
        result = await self.tools(semantic=provider, max_file_bytes=2 * len(self.raw),
            max_total_read_bytes=3 * len(self.raw)).semantic_search(self.semantic_args, self.control)
        self.assertEqual(len(result.data["matches"]), 2)
        self.assertEqual(result.evidence["bytes_read"], 2 * len(self.raw))

    async def test_scope_and_post_query_revocation_are_enforced(self):
        provider = _SemanticFixture(self.page)
        await self.assert_code("FILE_ACCESS_DENIED", "semantic_search", self.semantic_args,
                               self.tools(semantic=provider, guard=lambda path, operation: False))
        self.assertEqual(provider.requests, [])
        allowed = True
        def revoke(request):
            nonlocal allowed
            allowed = False
            return self.page(request)
        provider = _SemanticFixture(revoke)
        result = await self.tools(semantic=provider, guard=lambda path, operation: operation == "list" or allowed).semantic_search(self.semantic_args, self.control)
        self.assertEqual(result.data["coverage"]["denied_hits"], 1)
        self.assertEqual(result.evidence["file_observations"], [])
        self.assertEqual(self.reads, [])

    async def test_original_byte_hash_and_root_identity_are_required(self):
        actual = self.workspace.inspect_file("code.py")
        for observation, code in ((replace(actual, content=b"foreign"), "FILE_OBSERVATION_INVALID"),
            (replace(actual, snapshot=replace(actual.snapshot, root_identity=replace(self.identity.root_identity, file_id=0))), "WORKSPACE_IDENTITY_CHANGED")):
            class Broken:
                def inspect_file(self, path):
                    return observation
            tools = IndexQueryTools(Broken(), self.identity, access_guard=lambda path, operation: True,
                                    semantic_profile=self.semantic_profile, semantic_index=_SemanticFixture(self.page))
            with self.subTest(code=code):
                await self.assert_code(code, "semantic_search", self.semantic_args, tools)

    async def test_symbols_bind_original_bytes_profiles_hierarchy_and_line_ranges(self):
        parser = _SymbolFixture(self.parsed)
        result = await self.tools(symbols=parser).get_symbols(self.symbol_args, self.control)
        self.assertEqual(parser.requests[0].content, self.raw)
        self.assertEqual(parser.requests[0].sha256, _sha(self.raw))
        self.assertEqual(result.data["symbols"][1], {"name": "save", "kind": "method",
            "parents": ["Storage"], "start_line": 2, "end_line": 3})
        self.assertEqual(result.data["profile"]["grammar_sha256"], self.symbol_profile.grammar_sha256)
        self.assertEqual(result.evidence["file"]["sha256"], _sha(self.raw))
        self.assertTrue(result.data["complete"])
        self.assertFalse(result.truncated)
        self.assertEqual(self.reads, ["code.py", "code.py"])

    async def test_symbols_expose_syntax_diagnostics_as_partial(self):
        (self.root / "code.py").write_bytes(b"def broken(\n")
        def parse(request):
            return SymbolPage(request.workspace, request.profile, request.path, request.sha256, (),
                              (ParseDiagnostic("syntax_error", 1, 1),), False)
        result = await self.tools(symbols=_SymbolFixture(parse)).get_symbols(self.symbol_args, self.control)
        self.assertEqual(result.data["symbols"], [])
        self.assertEqual(result.data["diagnostics"], [{"code": "syntax_error", "start_line": 1, "end_line": 1}])
        self.assertFalse(result.data["complete"])
        self.assertTrue(result.truncated)

    async def test_unsupported_language_is_not_an_empty_symbol_table(self):
        parser = _SymbolFixture(self.parsed)
        await self.assert_code("LANGUAGE_UNSUPPORTED", "get_symbols", {**self.symbol_args, "language": "ruby"}, self.tools(symbols=parser))
        self.assertEqual(parser.requests, [])
        self.assertEqual(self.reads, [])

    async def test_symbols_reject_source_changes_during_parse(self):
        def change(request):
            (self.root / "code.py").write_bytes(b"user changed\n")
            return self.parsed(request)
        await self.assert_code("INDEX_STALE", "get_symbols", self.symbol_args, self.tools(symbols=_SymbolFixture(change)))
        self.assertEqual((self.root / "code.py").read_bytes(), b"user changed\n")

    async def test_symbols_reject_profile_hash_limits_diagnostics_and_ranges(self):
        mutations = [lambda page: replace(page, sha256="0" * 64),
                     lambda page: replace(page, profile=replace(page.profile, grammar_sha256="0" * 64))]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                await self.assert_code("INDEX_BINDING_MISMATCH", "get_symbols", self.symbol_args,
                    self.tools(symbols=_SymbolFixture(lambda request: mutate(self.parsed(request)))))
        mutations = [lambda page: replace(page, diagnostics=(ParseDiagnostic("syntax_error", 1, 1),)),
                     lambda page: replace(page, symbols=page.symbols * 10),
                     lambda page: replace(page, symbols=(SymbolLocation("broken", "function", (), 1, 100),)),
                     lambda page: replace(page, diagnostics=(ParseDiagnostic("worker_limit", 1, 100),), complete=False)]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                await self.assert_code("INDEX_RESULT_INVALID", "get_symbols", self.symbol_args,
                    self.tools(symbols=_SymbolFixture(lambda request: mutate(self.parsed(request)))))

    async def test_symbol_permission_is_rechecked_after_parse(self):
        allowed = True
        def revoke(request):
            nonlocal allowed
            allowed = False
            return self.parsed(request)
        parser = _SymbolFixture(revoke)
        await self.assert_code("FILE_ACCESS_DENIED", "get_symbols", self.symbol_args,
                               self.tools(symbols=parser, guard=lambda path, operation: allowed))
        self.assertEqual(len(parser.requests), 1)
        self.assertEqual(self.reads, ["code.py"])

    async def test_cancelled_control_never_queries_either_engine(self):
        provider, parser = _SemanticFixture(self.page), _SymbolFixture(self.parsed)
        self.control = ExecutionControl(monotonic() + 30, lambda: True)
        tools = self.tools(semantic=provider, symbols=parser)
        await self.assert_code("TOOL_CANCELLED", "semantic_search", self.semantic_args, tools)
        await self.assert_code("TOOL_CANCELLED", "get_symbols", self.symbol_args, tools)
        self.assertEqual(provider.requests, [])
        self.assertEqual(parser.requests, [])

    async def test_closed_and_strict_arguments_do_not_query_engines(self):
        provider, parser = _SemanticFixture(self.page), _SymbolFixture(self.parsed)
        tools = self.tools(semantic=provider, symbols=parser)
        for values in ({"top_k": True}, {"top_k": 1.0}, {"top_k": 101}, {"build": True}, {"query": "\ud800"}):
            with self.subTest(values=values), self.assertRaises(ContractError):
                await tools.semantic_search({**self.semantic_args, **values}, self.control)
        for values in ({"max_symbols": True}, {"max_symbols": 1.0}, {"symbol_kinds": ["class", "class"]}, {"permission": "allow"}):
            with self.subTest(values=values), self.assertRaises(ContractError):
                await tools.get_symbols({**self.symbol_args, **values}, self.control)
        self.assertEqual(provider.requests, [])
        self.assertEqual(parser.requests, [])


if __name__ == "__main__":
    unittest.main()
