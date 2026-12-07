"""Real Tree-sitter Python symbols behind the existing plain query port."""

from __future__ import annotations

import base64
from dataclasses import asdict
import hashlib
from importlib.metadata import version
from pathlib import Path
from typing import Any

from contracts.validation import ContractError
from devflow.infrastructure.workspace.windows import decode_text
from .executor import ExecutionControl
from .index_queries import ParseDiagnostic, SymbolLocation, SymbolPage, SymbolProfile, SymbolQuery
from .local_worker import run_local
from .validation import digest


_QUERY: dict[str, Any] = {"version": 1, "language": "python", "definitions": ["class_definition", "function_definition"],
          "methods": "functions directly within a class body", "decorators": "include decorated declaration",
          "max_source_bytes": 1048576, "max_nodes": 200000}


def symbol_profile() -> SymbolProfile:
    import tree_sitter
    import tree_sitter_python
    if version("tree-sitter") != "0.27.0" or version("tree-sitter-python") != "0.25.0":
        raise ContractError("Unverified Tree-sitter versions", "INDEX_PROFILE_MISMATCH")

    def package_hash(module: Any) -> str:
        root = Path(module.__file__).parent
        libraries = sorted(root.glob("*.pyd")) + sorted(root.glob("*.so"))
        if not libraries:
            raise ContractError("Tree-sitter binary missing", "INDEX_PROFILE_MISMATCH")
        return digest([{ "name": item.name, "sha256": hashlib.sha256(item.read_bytes()).hexdigest()} for item in libraries])

    return SymbolProfile(package_hash(tree_sitter), package_hash(tree_sitter_python), digest(_QUERY))


def parse_document(request: dict[str, Any]) -> dict[str, Any]:
    from tree_sitter import Language, Node, Parser
    import tree_sitter_python

    if request["profile"] != asdict(symbol_profile()):
        raise ContractError("Tree-sitter profile differs", "INDEX_PROFILE_MISMATCH")
    raw = base64.b64decode(request["content"], validate=True)
    if len(raw) > _QUERY["max_source_bytes"] or hashlib.sha256(raw).hexdigest() != request["sha256"]:
        raise ContractError("Parser source differs", "INDEX_BINDING_MISMATCH")
    text, _ = decode_text(raw)
    source = text.encode("utf-8")
    parser = Parser(Language(tree_sitter_python.language()))
    tree = parser.parse(source)
    if tree is None:
        raise ContractError("Parser did not finish", "INDEX_WORKER_FAILED")
    symbols: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    stack: list[tuple[Node, tuple[str, ...], bool]] = [(tree.root_node, (), False)]
    visited = 0
    complete = True
    while stack:
        node, parents, direct_class = stack.pop()
        visited += 1
        if visited > _QUERY["max_nodes"]:
            diagnostics.append({"code": "worker_limit", "start_line": 1, "end_line": 1})
            complete = False
            break
        if node.type == "ERROR" or node.is_missing:
            if len(diagnostics) < 99:
                diagnostics.append({"code": "syntax_error", "start_line": node.start_point.row + 1,
                    "end_line": max(node.start_point.row + 1, node.end_point.row + (node.end_point.column != 0))})
            complete = False
        if node.type in {"class_definition", "function_definition"}:
            name_node = node.child_by_field_name("name")
            if name_node is None:
                complete = False
                continue
            name = source[name_node.start_byte:name_node.end_byte].decode("utf-8")
            kind = "class" if node.type == "class_definition" else "method" if direct_class else "function"
            start = node.parent if node.parent is not None and node.parent.type == "decorated_definition" else node
            if kind in request["symbol_kinds"]:
                if len(symbols) == request["max_symbols"]:
                    diagnostics.append({"code": "worker_limit", "start_line": start.start_point.row + 1,
                        "end_line": max(start.start_point.row + 1, node.end_point.row + (node.end_point.column != 0))})
                    complete = False
                    break
                symbols.append({"name": name, "kind": kind, "parents": list(parents),
                    "start_line": start.start_point.row + 1,
                    "end_line": max(start.start_point.row + 1, node.end_point.row + (node.end_point.column != 0))})
            if len(parents) == 32:
                diagnostics.append({"code": "worker_limit", "start_line": node.start_point.row + 1,
                    "end_line": node.start_point.row + 1})
                complete = False
                continue
            body = node.child_by_field_name("body")
            if body is not None:
                stack.append((body, parents + (name,), node.type == "class_definition"))
            continue
        for child in reversed(node.named_children):
            stack.append((child, parents, direct_class if node.type in {"block", "decorated_definition"} else False))
    if tree.root_node.has_error and not diagnostics:
        diagnostics.append({"code": "syntax_error", "start_line": 1, "end_line": 1})
        complete = False
    return {"symbols": symbols, "diagnostics": diagnostics, "complete": complete}


class TreeSitterSymbols:
    def __init__(self) -> None:
        self.profile = symbol_profile()

    async def parse(self, request: SymbolQuery, control: ExecutionControl) -> SymbolPage:
        if request.profile != self.profile or request.profile.language != "python":
            raise ContractError("Tree-sitter profile differs", "INDEX_BINDING_MISMATCH")
        if len(request.content) > _QUERY["max_source_bytes"]:
            raise ContractError("Parser source limit exceeded", "FILE_TOO_LARGE")
        result = await run_local("symbols", {"profile": asdict(self.profile),
            "content": base64.b64encode(request.content).decode("ascii"), "sha256": request.sha256,
            "symbol_kinds": list(request.symbol_kinds), "max_symbols": request.max_symbols},
            control, memory_bytes=256 * 1048576)
        return SymbolPage(request.workspace, request.profile, request.path, request.sha256,
            tuple(SymbolLocation(item["name"], item["kind"], tuple(item["parents"]), item["start_line"], item["end_line"])
                  for item in result["symbols"]),
            tuple(ParseDiagnostic(**item) for item in result["diagnostics"]), result["complete"])
