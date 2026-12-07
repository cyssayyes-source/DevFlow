"""Local exact vector retrieval using sqlite-vec and a pinned offline embedding model."""

from __future__ import annotations

import base64
from bisect import bisect_right
from dataclasses import asdict, dataclass
import hashlib
from importlib import import_module
from importlib.metadata import version
import math
from pathlib import Path
import sqlite3
import struct
import threading
from typing import Any

from contracts.validation import ContractError, loads
from devflow.infrastructure.workspace.windows import decode_text, validate_relative_path
from .executor import ExecutionControl
from .index_queries import IndexCoverage, IndexWorkspace, SemanticHit, SemanticPage, SemanticProfile, SemanticQuery
from .local_embeddings import LocalEmbeddings, locked_model
from .local_worker import run_local
from .native_types import FileAccessGuard
from .validation import canonical_bytes, digest


_CHUNKS: dict[str, Any] = {"strategy": "tokenizer_offsets.v1", "tokens": 96, "overlap": 16,
           "max_files": 128, "max_source_bytes": 8388608, "max_chunks": 4096}
_MAX_SNAPSHOT = 12 * 1048576


@dataclass(frozen=True)
class IndexSource:
    path: str
    content: bytes
    sha256: str


def _database() -> sqlite3.Connection:
    sqlite_vec = import_module("sqlite_vec")
    if version("sqlite-vec") != "0.1.9":
        raise ContractError("Unverified vector library", "INDEX_PROFILE_MISMATCH")
    connection = sqlite3.connect(":memory:", check_same_thread=False)
    try:
        connection.enable_load_extension(True)
        try:
            sqlite_vec.load(connection)
        finally:
            connection.enable_load_extension(False)
        connection.execute("PRAGMA trusted_schema=OFF")
        return connection
    except BaseException:
        connection.close()
        raise


def _profile(model: LocalEmbeddings) -> SemanticProfile:
    return SemanticProfile(digest({"engine": "sqlite-vec", "version": "0.1.9",
        "dimensions": model.manifest["dimensions"], "metric": "exact_cosine"}), model.profile_sha256,
        digest({"chunks": _CHUNKS, "tokenizer": model.manifest["files"]["tokenizer.json"]}))


def build_snapshot(request: dict[str, Any]) -> str:
    """Tokenize, infer and construct a cache inside the memory/time limited worker."""
    with locked_model(Path(request["directory"])):
        return _build_snapshot(request)


def _build_snapshot(request: dict[str, Any]) -> str:
    from tokenizers import Tokenizer
    from .local_embeddings import embed_documents
    model = LocalEmbeddings(request["directory"])
    tokenizer = Tokenizer.from_file(str(model.directory / "tokenizer.json"))
    tokenizer.no_truncation()
    records: list[tuple[str, str, int, int]] = []
    texts: list[str] = []
    manifest: list[tuple[str, str]] = []
    for source in request["sources"]:
        raw = base64.b64decode(source["content"], validate=True)
        if hashlib.sha256(raw).hexdigest() != source["sha256"]:
            raise ContractError("Index source differs", "INDEX_BINDING_MISMATCH")
        text, _ = decode_text(raw)
        if "\r" in text.replace("\r\n", ""):
            raise ContractError("Index requires LF or CRLF", "ENCODING_UNSUPPORTED")
        offsets = tokenizer.encode(text, add_special_tokens=False).offsets
        newlines = [index for index, character in enumerate(text) if character == "\n"]
        for start in range(0, len(offsets), _CHUNKS["tokens"] - _CHUNKS["overlap"]):
            group = offsets[start:start + _CHUNKS["tokens"]]
            begin, end = group[0][0], group[-1][1]
            if end <= begin:
                continue
            if len(records) == _CHUNKS["max_chunks"]:
                raise ContractError("Index chunk limit exceeded", "TOOL_SCAN_LIMIT")
            records.append((source["path"], source["sha256"], bisect_right(newlines, begin) + 1,
                            bisect_right(newlines, end - 1) + 1))
            texts.append(text[begin:end])
        manifest.append((source["path"], source["sha256"]))
    vectors: list[bytes] = []
    for offset in range(0, len(texts), 512):
        vectors.extend(base64.b64decode(item, validate=True) for item in
            embed_documents({"directory": str(model.directory), "texts": texts[offset:offset + 512]}))
    profile = _profile(model)
    manifest_sha = digest([list(item) for item in manifest])
    revision_hash = hashlib.sha256(canonical_bytes({"profile": asdict(profile), "manifest": manifest_sha}))
    database = _database()
    try:
        database.execute("CREATE TABLE chunks(path TEXT,sha256 TEXT,start_line INTEGER,end_line INTEGER,vector BLOB)")
        for record, vector in zip(records, vectors, strict=True):
            revision_hash.update(canonical_bytes(list(record)))
            revision_hash.update(vector)
            database.execute("INSERT INTO chunks VALUES(?,?,?,?,?)", (*record, vector))
        coverage = IndexCoverage(request["scope"], manifest_sha, len(manifest), request["excluded_files"], 0,
                                 not request["excluded_files"])
        metadata = canonical_bytes({"workspace": request["workspace"], "profile": asdict(profile),
            "revision": revision_hash.hexdigest(), "manifest": [list(item) for item in manifest], "coverage": asdict(coverage)})
        database.execute("CREATE TABLE metadata(document BLOB)")
        database.execute("INSERT INTO metadata VALUES(?)", (metadata,))
        database.commit()
        snapshot = database.serialize()
        if len(snapshot) > _MAX_SNAPSHOT:
            raise ContractError("Index cache exceeds bounds", "TOOL_SCAN_LIMIT")
        return base64.b64encode(snapshot).decode("ascii")
    finally:
        database.close()


def search_snapshot(request: dict[str, Any]) -> list[dict[str, Any]]:
    from .local_embeddings import embed_documents
    vector, = embed_documents({"directory": request["directory"], "texts": [request["query"]]})
    snapshot = base64.b64decode(request["snapshot"], validate=True)
    if len(snapshot) > _MAX_SNAPSHOT or hashlib.sha256(snapshot).hexdigest() != request["snapshot_sha256"]:
        raise ContractError("Index snapshot differs", "INDEX_BINDING_MISMATCH")
    database = _database()
    try:
        database.deserialize(snapshot)
        database.execute("PRAGMA query_only=ON")
        allowed = request["allowed"]
        if not allowed:
            return []
        sql = ("SELECT path,sha256,start_line,end_line,vec_distance_cosine(vector,?) AS distance "
               "FROM chunks WHERE path IN (" + ",".join("?" for _ in allowed) + ") "
               "ORDER BY distance,path,start_line,end_line")
        hits = []
        seen = set()
        for path, sha, start, end, distance in database.execute(sql, (base64.b64decode(vector, validate=True), *allowed)):
            if (path, start, end) in seen:
                continue
            seen.add((path, start, end))
            hits.append({"path": path, "sha256": sha, "start_line": start, "end_line": end,
                         "score": min(1., max(-1., 1. - distance))})
            if len(hits) == request["top_k"]:
                break
        return hits
    finally:
        database.close()


class LocalSemanticIndex:
    """Immutable derived cache. Build is explicit; query cannot scan or download.

    Sources must be original authorized WorkspacePort observations. This class
    never loads workspace paths, repository modules, credentials or URLs.
    """

    def __init__(self, database: sqlite3.Connection, model: LocalEmbeddings,
                 workspace: IndexWorkspace, guard: FileAccessGuard,
                 profile: SemanticProfile, revision: str, manifest: tuple[tuple[str, str], ...],
                 coverage: IndexCoverage) -> None:
        self._database, self._model, self._workspace, self._guard = database, model, workspace, guard
        self.profile, self.revision, self._manifest, self._coverage = profile, revision, manifest, coverage
        self._lock = threading.Lock()
        self._closed = False

    @classmethod
    async def build(cls, workspace: IndexWorkspace, sources: tuple[IndexSource, ...], model: LocalEmbeddings,
                    control: ExecutionControl, *, access_guard: FileAccessGuard,
                    scope: str = ".", excluded_files: int = 0) -> LocalSemanticIndex:
        control.check()
        validate_relative_path(scope, directory=True)
        if (type(sources) is not tuple or len(sources) > _CHUNKS["max_files"]
                or type(excluded_files) is not int or not 0 <= excluded_files <= 100000
                or not callable(access_guard) or access_guard(scope, "list") is not True):
            raise ContractError("Invalid authorized index scope", "INDEX_SCOPE_INVALID")
        total_bytes = 0
        paths: set[str] = set()
        source_request = []
        for source in sources:
            control.check()
            validate_relative_path(source.path)
            path = source.path.casefold()
            prefix = scope.casefold()
            if (path in paths or (prefix != "." and path != prefix and not path.startswith(prefix + "/"))
                    or access_guard(source.path, "read") is not True):
                raise ContractError("Index source is outside the authorized scope", "INDEX_SCOPE_INVALID")
            paths.add(path)
            if type(source.content) is not bytes or hashlib.sha256(source.content).hexdigest() != source.sha256:
                raise ContractError("Index source hash differs", "INDEX_BINDING_MISMATCH")
            total_bytes += len(source.content)
            if total_bytes > _CHUNKS["max_source_bytes"]:
                raise ContractError("Index source byte limit exceeded", "TOOL_SCAN_LIMIT")
            source_request.append({"path": source.path, "sha256": source.sha256,
                                   "content": base64.b64encode(source.content).decode("ascii")})
        encoded = await run_local("build_semantic", {"directory": str(model.directory), "workspace": asdict(workspace),
            "sources": source_request, "scope": scope, "excluded_files": excluded_files}, control,
            memory_bytes=1536 * 1048576)
        control.check()
        if access_guard(scope, "list") is not True or any(access_guard(source.path, "read") is not True for source in sources):
            raise ContractError("Index scope changed during embedding", "FILE_ACCESS_DENIED")
        snapshot = base64.b64decode(encoded, validate=True)
        return cls.restore(snapshot, hashlib.sha256(snapshot).hexdigest(), workspace, model, access_guard=access_guard)

    def snapshot(self) -> bytes:
        with self._lock:
            if self._closed:
                raise ContractError("Index is closed", "INDEX_NOT_READY")
            return self._database.serialize()

    @classmethod
    def restore(cls, snapshot: bytes, expected_sha256: str, workspace: IndexWorkspace,
                model: LocalEmbeddings, *, access_guard: FileAccessGuard) -> LocalSemanticIndex:
        """Restore only a trusted hash-bound cache, never a repository database."""
        if (type(snapshot) is not bytes or len(snapshot) > _MAX_SNAPSHOT
                or hashlib.sha256(snapshot).hexdigest() != expected_sha256):
            raise ContractError("Index snapshot differs", "INDEX_BINDING_MISMATCH")
        database = _database()
        try:
            database.deserialize(snapshot)
            database.execute("PRAGMA query_only=ON")
            tables = database.execute("SELECT type,name FROM sqlite_master").fetchall()
            if set(tables) != {("table", "chunks"), ("table", "metadata")}:
                raise ContractError("Unexpected index schema", "INDEX_RESULT_INVALID")
            for table, expected in (("chunks", [("path", "TEXT"), ("sha256", "TEXT"), ("start_line", "INTEGER"),
                                               ("end_line", "INTEGER"), ("vector", "BLOB")]),
                                    ("metadata", [("document", "BLOB")])):
                columns = database.execute("PRAGMA table_info(" + table + ")").fetchall()
                if [(column[1], column[2]) for column in columns] != expected:
                    raise ContractError("Unexpected cached columns", "INDEX_RESULT_INVALID")
            metadata_rows = database.execute("SELECT document FROM metadata").fetchmany(2)
            if len(metadata_rows) != 1 or type(metadata_rows[0][0]) is not bytes or len(metadata_rows[0][0]) > 262144:
                raise ContractError("Invalid index metadata", "INDEX_RESULT_INVALID")
            metadata = loads(metadata_rows[0][0])
            expected_profile = _profile(model)
            if type(metadata) is not dict or set(metadata) != {"workspace", "profile", "revision", "manifest", "coverage"}:
                raise ContractError("Invalid index metadata fields", "INDEX_RESULT_INVALID")
            if metadata["workspace"] != asdict(workspace) or metadata["profile"] != asdict(expected_profile):
                raise ContractError("Index snapshot profile differs", "INDEX_BINDING_MISMATCH")
            items = metadata["manifest"]
            if (type(items) is not list or len(items) > _CHUNKS["max_files"]
                    or any(type(item) is not list or len(item) != 2 or any(type(value) is not str for value in item)
                           for item in items)):
                raise ContractError("Invalid index manifest", "INDEX_RESULT_INVALID")
            manifest: tuple[tuple[str, str], ...] = tuple((item[0], item[1]) for item in items)
            manifest_map = dict(manifest)
            if len({path.casefold() for path in manifest_map}) != len(manifest):
                raise ContractError("Duplicate index paths", "INDEX_RESULT_INVALID")
            if type(metadata["coverage"]) is not dict or set(metadata["coverage"]) != set(IndexCoverage.__dataclass_fields__):
                raise ContractError("Invalid index coverage fields", "INDEX_RESULT_INVALID")
            coverage = IndexCoverage(**metadata["coverage"])
            validate_relative_path(coverage.scope, directory=True)
            if (type(coverage.indexed_files) is not int or coverage.indexed_files != len(manifest)
                    or type(coverage.excluded_files) is not int or not 0 <= coverage.excluded_files <= 100000
                    or type(coverage.failed_files) is not int or coverage.failed_files != 0
                    or type(coverage.complete) is not bool or coverage.complete != (coverage.excluded_files == 0)):
                raise ContractError("Invalid index coverage counts", "INDEX_RESULT_INVALID")
            for path, sha in manifest:
                validate_relative_path(path)
                if (len(sha) != 64 or any(char not in "0123456789abcdef" for char in sha)
                        or coverage.scope != "." and path.casefold() != coverage.scope.casefold()
                        and not path.casefold().startswith(coverage.scope.casefold() + "/")):
                    raise ContractError("Invalid index source manifest", "INDEX_RESULT_INVALID")
            if coverage.manifest_sha256 != digest([list(item) for item in manifest]):
                raise ContractError("Index manifest differs", "INDEX_BINDING_MISMATCH")
            revision_hash = hashlib.sha256(canonical_bytes({"profile": asdict(expected_profile),
                                                           "manifest": coverage.manifest_sha256}))
            count = 0
            for path, sha, start, end, vector in database.execute("SELECT * FROM chunks ORDER BY rowid"):
                count += 1
                validate_relative_path(path)
                if (count > _CHUNKS["max_chunks"] or manifest_map.get(path) != sha
                        or type(start) is not int or type(end) is not int or not 1 <= start <= end <= 10000000
                        or type(vector) is not bytes or len(vector) != 4 * model.manifest["dimensions"]):
                    raise ContractError("Invalid cached vector", "INDEX_RESULT_INVALID")
                values = struct.unpack("<" + "f" * model.manifest["dimensions"], vector)
                if any(not math.isfinite(value) for value in values) or sum(value * value for value in values) < 1e-12:
                    raise ContractError("Invalid cached vector", "INDEX_RESULT_INVALID")
                revision_hash.update(canonical_bytes([path, sha, start, end]))
                revision_hash.update(vector)
            if revision_hash.hexdigest() != metadata["revision"]:
                raise ContractError("Cached vector revision differs", "INDEX_BINDING_MISMATCH")
            return cls(database, model, workspace, access_guard, expected_profile, metadata["revision"], manifest, coverage)
        except ContractError:
            database.close()
            raise
        except (sqlite3.Error, TypeError, KeyError, ValueError) as exc:
            database.close()
            raise ContractError("Invalid cached index", "INDEX_RESULT_INVALID") from exc
        except BaseException:
            database.close()
            raise

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._database.close()
                self._closed = True

    async def query(self, request: SemanticQuery, control: ExecutionControl) -> SemanticPage:
        control.check()
        validate_relative_path(request.scope, directory=True)
        if (type(request.top_k) is not int or not 1 <= request.top_k <= 100
                or type(request.query) is not str or not 1 <= len(request.query) <= 4096):
            raise ContractError("Invalid semantic query limits", "TOOL_SCHEMA_VALIDATION_FAILED")
        scope, indexed = request.scope.casefold(), self._coverage.scope.casefold()
        if (request.workspace != self._workspace or request.profile != self.profile
                or request.index_revision not in (None, self.revision)
                or indexed != "." and scope != indexed and not scope.startswith(indexed + "/")):
            raise ContractError("Index query binding differs", "INDEX_BINDING_MISMATCH")
        if self._guard(request.scope, "list") is not True:
            raise ContractError("Query scope is not authorized", "FILE_ACCESS_DENIED")
        allowed = []
        excluded = self._coverage.excluded_files
        for path, _ in self._manifest:
            control.check()
            key = path.casefold()
            if scope != "." and key != scope and not key.startswith(scope + "/"):
                continue
            if self._guard(path, "read") is True:
                allowed.append(path)
            else:
                excluded += 1
        snapshot = self.snapshot()
        results = []
        if allowed:
            results = await run_local("semantic", {"directory": str(self._model.directory), "query": request.query,
                "snapshot": base64.b64encode(snapshot).decode("ascii"),
                "snapshot_sha256": hashlib.sha256(snapshot).hexdigest(), "allowed": allowed, "top_k": request.top_k},
                control, memory_bytes=1536 * 1048576)
        hits = []
        for item in results:
            if self._guard(item["path"], "read") is True:
                hits.append(SemanticHit(**item))
            else:
                excluded += 1
        control.check()
        coverage = IndexCoverage(request.scope, self._coverage.manifest_sha256, len(allowed), excluded, 0, not excluded)
        return SemanticPage(self._workspace, self.profile, request.query_sha256, self.revision, coverage, tuple(hits))
