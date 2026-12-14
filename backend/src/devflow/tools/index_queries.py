"""Candidate index ports and bounded consumers; no index or parser engine lives here."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import math
from typing import Any, Literal, Protocol

from jsonschema import Draft202012Validator
from referencing import Registry

from contracts.validation import ContractError, loads
from devflow.infrastructure.workspace.windows import decode_text
from devflow.workspaces.policy import validate_relative_path
from devflow.runtime.ports.workspace import FileIdentity, FileObservation, WorkspaceError, WorkspacePort

from .executor import ExecutionControl
from .native_types import FileAccessGuard, NativeObservation
from .validation import canonical_bytes, digest


@dataclass(frozen=True)
class IndexWorkspace:
    workspace_id: str
    execution_workspace_sha256: str
    root_identity: FileIdentity


@dataclass(frozen=True)
class IndexCoverage:
    scope: str
    manifest_sha256: str
    indexed_files: int
    excluded_files: int
    failed_files: int
    complete: bool


@dataclass(frozen=True)
class SemanticProfile:
    index_sha256: str
    embedding_sha256: str
    chunk_sha256: str
    metric: Literal["cosine_similarity"] = "cosine_similarity"


@dataclass(frozen=True)
class SemanticQuery:
    workspace: IndexWorkspace
    profile: SemanticProfile
    query: str
    scope: str
    top_k: int
    index_revision: str | None
    query_sha256: str


@dataclass(frozen=True)
class SemanticHit:
    path: str
    sha256: str
    start_line: int
    end_line: int
    score: float


@dataclass(frozen=True)
class SemanticPage:
    workspace: IndexWorkspace
    profile: SemanticProfile
    query_sha256: str
    index_revision: str
    coverage: IndexCoverage
    hits: tuple[SemanticHit, ...]


class SemanticIndexPort(Protocol):
    async def query(self, request: SemanticQuery, control: ExecutionControl) -> SemanticPage | None:
        """Query an existing index only; None means INDEX_NOT_READY.

        No build/update, remote embedding or unbudgeted network I/O is allowed.
        Enforce current sensitive/ignore rules in stored and retrieved entries.
        Bound work and drain owned workers on cancellation before returning.
        """
        ...


@dataclass(frozen=True)
class SymbolProfile:
    parser_sha256: str
    grammar_sha256: str
    query_sha256: str
    language: Literal["python"] = "python"


SymbolKind = Literal["class", "function", "method"]


@dataclass(frozen=True)
class SymbolQuery:
    workspace: IndexWorkspace
    profile: SymbolProfile
    path: str
    content: bytes
    sha256: str
    symbol_kinds: tuple[SymbolKind, ...]
    max_symbols: int


@dataclass(frozen=True)
class SymbolLocation:
    name: str
    kind: SymbolKind
    parents: tuple[str, ...]
    start_line: int
    end_line: int


@dataclass(frozen=True)
class ParseDiagnostic:
    code: Literal["syntax_error", "unsupported_construct", "worker_limit"]
    start_line: int
    end_line: int


@dataclass(frozen=True)
class SymbolPage:
    workspace: IndexWorkspace
    profile: SymbolProfile
    path: str
    sha256: str
    symbols: tuple[SymbolLocation, ...]
    diagnostics: tuple[ParseDiagnostic, ...]
    complete: bool


class SymbolIndexPort(Protocol):
    async def parse(self, request: SymbolQuery, control: ExecutionControl) -> SymbolPage | None:
        """Parse these exact bytes with pinned Tree-sitter in a bounded worker.

        None means parser not ready. Unsupported languages raise an explicit
        error. Syntax/worker-limit diagnostics must mark the result incomplete.
        No detached workers may survive cancellation or timeout.
        """
        ...


def _object(properties: dict[str, Any], *, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "additionalProperties": False,
            "required": [name for name in properties if name not in optional]}


def index_query_schema(operation: Literal["semantic_search", "get_symbols"]) -> dict[str, Any]:
    path = {"type": "string", "minLength": 1, "maxLength": 1024}
    if operation == "semantic_search":
        schema = _object({"query": {"type": "string", "minLength": 1, "maxLength": 4096},
            "scope": path, "top_k": {"type": "integer", "minimum": 1, "maximum": 100},
            "index_revision": {"type": "string", "minLength": 1, "maxLength": 128}}, optional=("index_revision",))
    elif operation == "get_symbols":
        schema = _object({"path": path, "language": {"type": "string", "maxLength": 64},
            "symbol_kinds": {"type": "array", "minItems": 1, "maxItems": 3,
                             "items": {"type": "string", "maxLength": 8, "enum": ["class", "function", "method"]}},
            "max_symbols": {"type": "integer", "minimum": 1, "maximum": 1000}})
    else:
        raise ContractError("Unknown index operation", "UNKNOWN_TOOL")
    schema["$id"] = f"https://schemas.devflow.invalid/index-query/v1/{operation}/input"
    return deepcopy(schema)


def _arguments(operation: Literal["semantic_search", "get_symbols"], arguments: dict[str, Any]) -> dict[str, Any]:
    value: dict[str, Any] = loads(canonical_bytes(arguments, 32768))
    validator = Draft202012Validator(index_query_schema(operation), registry=Registry())
    if next(validator.iter_errors(value), None) is not None:
        raise ContractError("Invalid index-query arguments", "TOOL_SCHEMA_VALIDATION_FAILED")
    count = value["top_k" if operation == "semantic_search" else "max_symbols"]
    if type(count) is not int:
        raise ContractError("Query limit must be an integer", "TOOL_SCHEMA_VALIDATION_FAILED")
    if operation == "get_symbols" and len(set(value["symbol_kinds"])) != len(value["symbol_kinds"]):
        raise ContractError("Symbol kinds must be unique", "TOOL_SCHEMA_VALIDATION_FAILED")
    return value


def _sha(value: Any) -> bool:
    return type(value) is str and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _text(value: Any, maximum: int) -> bool:
    return type(value) is str and 1 <= len(value) <= maximum and not any(ord(char) < 32 for char in value)


def _range(start: Any, end: Any, total: int) -> bool:
    return type(start) is int and type(end) is int and 1 <= start <= end <= total


def _lines(text: str) -> list[str]:
    if "\r" in text.replace("\r\n", ""):
        raise WorkspaceError("ENCODING_UNSUPPORTED", "Index queries require LF or CRLF text.")
    if not text:
        return []
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


class IndexQueryTools:
    """Invocation-scoped components for reserved Gateway handlers, never engines.

    Trusted composition supplies workspace/profile facts and a read guard. DTOs
    do not grant permission. The caller publishes facts through the existing
    Executor/Gateway, and must not expose these components as direct endpoints.
    """

    def __init__(self, workspace: WorkspacePort, identity: IndexWorkspace, *, access_guard: FileAccessGuard,
                 semantic_profile: SemanticProfile | None = None, semantic_index: SemanticIndexPort | None = None,
                 symbol_profile: SymbolProfile | None = None, symbol_index: SymbolIndexPort | None = None,
                 max_file_bytes: int = 8388608, max_total_read_bytes: int = 16777216,
                 max_result_bytes: int = 220000) -> None:
        if not callable(access_guard):
            raise TypeError("Index queries require an invocation-scoped read guard.")
        if (not _text(identity.workspace_id, 128) or not _sha(identity.execution_workspace_sha256)
                or type(identity.root_identity.volume) is not int or not 0 <= identity.root_identity.volume < 2 ** 64
                or type(identity.root_identity.file_id) is not int or not 0 <= identity.root_identity.file_id < 2 ** 64):
            raise ValueError("Invalid trusted index workspace identity.")
        for value, maximum in ((max_file_bytes, 8388608), (max_total_read_bytes, 67108864), (max_result_bytes, 1048576)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("Index query limits must be bounded integers.")
        if max_result_bytes < 4096:
            raise ValueError("Index query result limit cannot hold its evidence envelope.")
        if semantic_profile is not None and (semantic_profile.metric != "cosine_similarity"
                or not all(_sha(value) for value in (semantic_profile.index_sha256, semantic_profile.embedding_sha256, semantic_profile.chunk_sha256))):
            raise ValueError("Invalid trusted semantic profile.")
        if symbol_profile is not None and (symbol_profile.language != "python"
                or not all(_sha(value) for value in (symbol_profile.parser_sha256, symbol_profile.grammar_sha256, symbol_profile.query_sha256))):
            raise ValueError("Invalid trusted parser profile.")
        self._workspace, self._identity, self._guard = workspace, identity, access_guard
        self._semantic, self._semantic_profile = semantic_index, semantic_profile
        self._symbols, self._symbol_profile = symbol_index, symbol_profile
        self._max_file, self._max_read, self._max_result = max_file_bytes, max_total_read_bytes, max_result_bytes

    def _read(self, path: str, control: ExecutionControl) -> tuple[FileObservation, list[str]]:
        control.check()
        validate_relative_path(path)
        if self._guard(path, "read") is not True:
            raise WorkspaceError("FILE_ACCESS_DENIED", "Index result is outside the current read scope.")
        observation = self._workspace.inspect_file(path)
        control.check()
        snapshot, raw = observation.snapshot, observation.content
        if snapshot.root_identity != self._identity.root_identity:
            raise WorkspaceError("WORKSPACE_IDENTITY_CHANGED", "Index workspace identity differs from the live file.")
        if raw is None and not snapshot.exists:
            raise WorkspaceError("INDEX_FILE_MISSING", "Indexed file no longer exists.")
        if (type(raw) is not bytes or not snapshot.exists or snapshot.path != path or snapshot.identity is None
                or snapshot.size != len(raw) or snapshot.sha256 != hashlib.sha256(raw).hexdigest()):
            raise WorkspaceError("FILE_OBSERVATION_INVALID", "Index file observation is inconsistent.")
        if len(raw) > self._max_file:
            raise WorkspaceError("FILE_TOO_LARGE", "Index result file exceeds the read limit.")
        text, _ = decode_text(raw)
        if self._guard(path, "read") is not True:
            raise WorkspaceError("FILE_ACCESS_DENIED", "Read scope changed during index verification.")
        return observation, _lines(text)

    def _result(self, data: dict[str, Any], evidence: dict[str, Any], control: ExecutionControl,
                truncated: bool) -> NativeObservation:
        control.check()
        canonical_bytes({"data": data, "evidence": evidence}, self._max_result)
        return NativeObservation(data, evidence, truncated)

    async def semantic_search(self, arguments: dict[str, Any], control: ExecutionControl) -> NativeObservation:
        args = _arguments("semantic_search", arguments)
        validate_relative_path(args["scope"], directory=True)
        control.check()
        if self._guard(args["scope"], "list") is not True:
            raise WorkspaceError("FILE_ACCESS_DENIED", "Semantic query scope is not authorized.")
        if self._semantic is None or self._semantic_profile is None:
            raise WorkspaceError("INDEX_NOT_READY", "A verified existing vector index is required.")
        request = SemanticQuery(self._identity, self._semantic_profile, args["query"], args["scope"],
                                args["top_k"], args.get("index_revision"), digest(args, 32768))
        page = await self._semantic.query(request, control)
        control.check()
        if page is None:
            raise WorkspaceError("INDEX_NOT_READY", "The selected vector index is not ready.")
        if (page.workspace != self._identity or page.profile != self._semantic_profile
                or page.query_sha256 != request.query_sha256 or not _text(page.index_revision, 128)):
            raise WorkspaceError("INDEX_BINDING_MISMATCH", "Semantic result does not match its fixed query/profile.")
        if request.index_revision is not None and page.index_revision != request.index_revision:
            raise WorkspaceError("INDEX_REVISION_MISMATCH", "The requested index revision is unavailable.")
        coverage = page.coverage
        if (coverage.scope != request.scope or not _sha(coverage.manifest_sha256) or type(coverage.complete) is not bool
                or any(type(count) is not int or not 0 <= count <= 10000000 for count in (
                    coverage.indexed_files, coverage.excluded_files, coverage.failed_files))
                or (coverage.complete and coverage.failed_files != 0)
                or type(page.hits) is not tuple or len(page.hits) > request.top_k):
            raise WorkspaceError("INDEX_RESULT_INVALID", "Semantic coverage or candidate limits are invalid.")
        matches: list[dict[str, Any]] = []
        observations: list[dict[str, Any]] = []
        stale = denied = unreadable = limited = read_bytes = reserved_read_bytes = 0
        seen: set[tuple[str, int, int]] = set()
        previous_score = math.inf
        for hit in page.hits:
            control.check()
            validate_relative_path(hit.path)
            scope, path = request.scope.casefold(), hit.path.casefold()
            if (scope != "." and path != scope and not path.startswith(scope + "/")
                    or not _sha(hit.sha256) or not _range(hit.start_line, hit.end_line, 10000000)
                    or type(hit.score) not in (int, float) or not math.isfinite(hit.score)
                    or not -1 <= hit.score <= 1 or hit.score > previous_score
                    or (path, hit.start_line, hit.end_line) in seen):
                raise WorkspaceError("INDEX_RESULT_INVALID", "Semantic hit is outside its bounded query contract.")
            previous_score = hit.score
            seen.add((path, hit.start_line, hit.end_line))
            if self._guard(hit.path, "read") is not True:
                denied += 1
                continue
            if reserved_read_bytes + self._max_file > self._max_read:
                raise WorkspaceError("TOOL_SCAN_LIMIT", "Remaining read budget cannot hold a bounded file observation.")
            reserved_read_bytes += self._max_file
            try:
                observation, lines = self._read(hit.path, control)
            except WorkspaceError as error:
                if error.code in {"INDEX_FILE_MISSING", "FILE_PRECONDITION_CHANGED"}:
                    stale += 1
                elif error.code == "FILE_ACCESS_DENIED":
                    denied += 1
                elif error.code in {"ENCODING_UNSUPPORTED", "FILE_TOO_LARGE", "PATH_LINK_UNSUPPORTED", "FILE_TYPE_UNSUPPORTED", "FILE_ACCESS_CONFLICT"}:
                    unreadable += 1
                else:
                    raise
                continue
            reserved_read_bytes -= self._max_file - observation.snapshot.size
            read_bytes += observation.snapshot.size
            if read_bytes > self._max_read:
                raise WorkspaceError("TOOL_SCAN_LIMIT", "Semantic verification exceeds the aggregate read limit.")
            if observation.snapshot.sha256 != hit.sha256:
                stale += 1
                continue
            if not _range(hit.start_line, hit.end_line, len(lines)):
                raise WorkspaceError("INDEX_RESULT_INVALID", "Semantic range exceeds the verified original bytes.")
            selected = lines[hit.start_line - 1:hit.end_line]
            if sum(len(line) + 1 for line in selected) > 16384:
                limited += 1
                continue
            match: dict[str, Any] = {"path": hit.path, "sha256": hit.sha256, "start_line": hit.start_line,
                                     "end_line": hit.end_line, "score": hit.score, "text": "\n".join(selected)}
            observation_fact = asdict(observation.snapshot)
            try:
                trial = canonical_bytes({"matches": matches + [match], "files": observations + [observation_fact]}, self._max_result)
                fits = len(trial) <= self._max_result - 4096
            except ContractError as error:
                if error.code != "TOOL_PAYLOAD_TOO_LARGE":
                    raise
                fits = False
            if not fits:
                limited += 1
                continue
            matches.append(match)
            observations.append(observation_fact)
        visible: list[dict[str, Any]] = []
        facts: list[dict[str, Any]] = []
        for match, observation_fact in zip(matches, observations):
            if self._guard(match["path"], "read") is True:
                visible.append(match)
                facts.append(observation_fact)
            else:
                denied += 1
        complete = coverage.complete and not (stale or denied or unreadable or limited)
        if self._guard(args["scope"], "list") is not True:
            raise WorkspaceError("FILE_ACCESS_DENIED", "Semantic query scope changed during verification.")
        output_coverage = {**asdict(coverage), "complete": complete, "candidates": len(page.hits),
                           "stale_hits": stale, "denied_hits": denied, "unreadable_hits": unreadable, "limited_hits": limited}
        return self._result({"matches": visible, "index_revision": page.index_revision,
            "profile": asdict(page.profile), "coverage": output_coverage},
            {"workspace": asdict(self._identity), "query_sha256": request.query_sha256,
             "file_observations": facts, "bytes_read": read_bytes, "atomic_snapshot": False}, control, not complete)

    async def get_symbols(self, arguments: dict[str, Any], control: ExecutionControl) -> NativeObservation:
        args = _arguments("get_symbols", arguments)
        validate_relative_path(args["path"])
        control.check()
        if args["language"] != "python":
            raise WorkspaceError("LANGUAGE_UNSUPPORTED", "This parser profile supports Python only.")
        if self._symbols is None or self._symbol_profile is None:
            raise WorkspaceError("INDEX_NOT_READY", "A verified bounded Tree-sitter parser is required.")
        before, lines = self._read(args["path"], control)
        assert before.content is not None and before.snapshot.sha256 is not None
        request = SymbolQuery(self._identity, self._symbol_profile, args["path"], before.content,
                              before.snapshot.sha256, tuple(args["symbol_kinds"]), args["max_symbols"])
        page = await self._symbols.parse(request, control)
        control.check()
        if page is None:
            raise WorkspaceError("INDEX_NOT_READY", "The selected Tree-sitter parser is not ready.")
        if (page.workspace != request.workspace or page.profile != request.profile
                or page.path != request.path or page.sha256 != request.sha256):
            raise WorkspaceError("INDEX_BINDING_MISMATCH", "Symbol result differs from the original bytes/profile.")
        if (type(page.complete) is not bool or type(page.symbols) is not tuple or len(page.symbols) > request.max_symbols
                or type(page.diagnostics) is not tuple or len(page.diagnostics) > 100
                or (page.diagnostics and page.complete)):
            raise WorkspaceError("INDEX_RESULT_INVALID", "Parser diagnostics or result limits are inconsistent.")
        for symbol in page.symbols:
            control.check()
            if (not _text(symbol.name, 1024) or symbol.kind not in request.symbol_kinds
                    or type(symbol.parents) is not tuple or len(symbol.parents) > 32
                    or any(not _text(name, 1024) for name in symbol.parents)
                    or not _range(symbol.start_line, symbol.end_line, len(lines))):
                raise WorkspaceError("INDEX_RESULT_INVALID", "Symbol ranges or hierarchy exceed the verified source.")
        for diagnostic in page.diagnostics:
            if (diagnostic.code not in {"syntax_error", "unsupported_construct", "worker_limit"}
                    or not _range(diagnostic.start_line, diagnostic.end_line, max(1, len(lines)))):
                raise WorkspaceError("INDEX_RESULT_INVALID", "Parser diagnostic is outside the verified source.")
        after, _ = self._read(args["path"], control)
        if after.snapshot != before.snapshot or after.content != before.content:
            raise WorkspaceError("INDEX_STALE", "Source changed while the parser was running.")
        return self._result({"path": request.path, "sha256": request.sha256,
            "profile": asdict(page.profile), "symbols": [{**asdict(symbol), "parents": list(symbol.parents)} for symbol in page.symbols],
            "diagnostics": [asdict(diagnostic) for diagnostic in page.diagnostics], "complete": page.complete},
            {"workspace": asdict(self._identity), "file": asdict(after.snapshot),
             "atomic_snapshot": False}, control, not page.complete)
