"""Local LanceDB vector retrieval with a pinned offline embedding model."""

from __future__ import annotations

import base64
from bisect import bisect_right
from dataclasses import asdict, dataclass
import hashlib
from importlib import import_module
from importlib.metadata import version
import io
import math
from pathlib import Path
import stat
import struct
import tempfile
import threading
from typing import Any
import zipfile

from contracts.validation import ContractError, loads
from devflow.infrastructure.workspace.windows import decode_text
from devflow.workspaces.policy import validate_relative_path
from devflow.runtime.ports.workspace import WorkspaceError
from .executor import ExecutionControl
from .index_queries import IndexCoverage, IndexWorkspace, SemanticHit, SemanticPage, SemanticProfile, SemanticQuery
from .local_embeddings import LocalEmbeddings, locked_model
from .local_worker import run_local
from .native_types import FileAccessGuard
from .validation import canonical_bytes, digest


_CHUNKS: dict[str, Any] = {"strategy": "tokenizer_offsets.v1", "tokens": 96, "overlap": 16,
           "max_files": 128, "max_source_bytes": 8388608, "max_chunks": 4096}
_MAX_SNAPSHOT = 12 * 1048576
_FORMAT = "devflow.lancedb.snapshot.v1"
_LIBRARIES = {"lancedb": "0.42.1", "pyarrow": "26.0.1"}


@dataclass(frozen=True)
class IndexSource:
    path: str
    content: bytes
    sha256: str


def _profile(model: LocalEmbeddings) -> SemanticProfile:
    if any(version(name) != expected for name, expected in _LIBRARIES.items()):
        raise ContractError("Unverified vector library", "INDEX_PROFILE_MISMATCH")
    return SemanticProfile(digest({"engine": "lancedb", "libraries": _LIBRARIES,
        "dimensions": model.manifest["dimensions"], "metric": "exact_cosine", "bypass_vector_index": True}),
        model.profile_sha256, digest({"chunks": _CHUNKS, "tokenizer": model.manifest["files"]["tokenizer.json"]}))


def _schema(dimensions: int) -> Any:
    arrow = import_module("pyarrow")
    return arrow.schema([arrow.field("ordinal", arrow.int64()), arrow.field("path", arrow.string()),
        arrow.field("sha256", arrow.string()), arrow.field("start_line", arrow.int64()),
        arrow.field("end_line", arrow.int64()), arrow.field("vector", arrow.list_(arrow.float32(), dimensions))])


def _sha(value: Any) -> bool:
    return type(value) is str and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _revision(metadata: dict[str, Any]) -> str:
    return digest({key: value for key, value in metadata.items() if key != "revision"})


def _pack(directory: Path, metadata: dict[str, Any]) -> bytes:
    payloads: list[tuple[str, bytes]] = []
    total = 0
    for path in sorted(directory.rglob("*")):
        info = path.stat(follow_symlinks=False)
        if getattr(info, "st_file_attributes", 0) & 0x400 or stat.S_ISLNK(info.st_mode):
            raise ContractError("Index links are unsupported", "INDEX_RESULT_INVALID")
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_SNAPSHOT:
            raise ContractError("Invalid index file", "INDEX_RESULT_INVALID")
        name = path.relative_to(directory).as_posix()
        validate_relative_path(name)
        if not name.startswith("chunks.lance/"):
            raise ContractError("Unexpected LanceDB file", "INDEX_RESULT_INVALID")
        total += info.st_size
        if total > _MAX_SNAPSHOT or len(payloads) >= 128:
            raise ContractError("Index cache exceeds bounds", "TOOL_SCAN_LIMIT")
        payloads.append((name, path.read_bytes()))
    metadata["files"] = [[name, len(raw), hashlib.sha256(raw).hexdigest()] for name, raw in payloads]
    metadata["revision"] = _revision(metadata)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("metadata.json", canonical_bytes(metadata, 262144))
        for name, raw in payloads:
            archive.writestr(name, raw)
    snapshot = output.getvalue()
    if len(snapshot) > _MAX_SNAPSHOT:
        raise ContractError("Index cache exceeds bounds", "TOOL_SCAN_LIMIT")
    return snapshot


def _inspect_snapshot(snapshot: bytes, expected_sha256: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    if (type(snapshot) is not bytes or len(snapshot) > _MAX_SNAPSHOT
            or hashlib.sha256(snapshot).hexdigest() != expected_sha256):
        raise ContractError("Index snapshot differs", "INDEX_BINDING_MISMATCH")
    try:
        with zipfile.ZipFile(io.BytesIO(snapshot)) as archive:
            entries = archive.infolist()
            if not 2 <= len(entries) <= 129 or len({entry.filename.casefold() for entry in entries}) != len(entries):
                raise ContractError("Invalid index file count", "INDEX_RESULT_INVALID")
            total = 0
            payloads = {}
            for entry in entries:
                validate_relative_path(entry.filename)
                total += entry.file_size
                if (entry.compress_type != zipfile.ZIP_STORED or entry.flag_bits & 1 or entry.is_dir()
                        or entry.file_size != entry.compress_size or total > _MAX_SNAPSHOT
                        or entry.filename != "metadata.json" and not entry.filename.startswith("chunks.lance/")):
                    raise ContractError("Invalid index archive entry", "INDEX_RESULT_INVALID")
                if entry.filename == "metadata.json" and entry.file_size > 262144:
                    raise ContractError("Index metadata exceeds bounds", "INDEX_RESULT_INVALID")
                payloads[entry.filename] = archive.read(entry)
        metadata = loads(payloads.pop("metadata.json"))
        fields = {"format", "workspace", "profile", "revision", "manifest", "coverage", "chunk_count", "records_sha256", "files"}
        if type(metadata) is not dict or set(metadata) != fields or metadata["format"] != _FORMAT:
            raise ContractError("Invalid index metadata", "INDEX_RESULT_INVALID")
        actual_files = [[name, len(raw), hashlib.sha256(raw).hexdigest()] for name, raw in sorted(payloads.items())]
        if metadata["files"] != actual_files or _revision(metadata) != metadata["revision"]:
            raise ContractError("Index file revision differs", "INDEX_BINDING_MISMATCH")
        return metadata, payloads
    except ContractError:
        raise
    except (zipfile.BadZipFile, KeyError, TypeError, ValueError, OSError, WorkspaceError) as exc:
        raise ContractError("Invalid cached index", "INDEX_RESULT_INVALID") from exc


def _records_hash(rows: list[dict[str, Any]], manifest: dict[str, str], dimensions: int) -> str:
    fingerprint = hashlib.sha256()
    for ordinal, row in enumerate(rows):
        if set(row) != {"ordinal", "path", "sha256", "start_line", "end_line", "vector"}:
            raise ContractError("Unexpected LanceDB columns", "INDEX_RESULT_INVALID")
        path, sha, start, end, values = (row[key] for key in ("path", "sha256", "start_line", "end_line", "vector"))
        validate_relative_path(path)
        if (type(row["ordinal"]) is not int or row["ordinal"] != ordinal or manifest.get(path) != sha
                or type(start) is not int or type(end) is not int or not 1 <= start <= end <= 10000000
                or type(values) is not list or len(values) != dimensions
                or any(type(value) is not float or not math.isfinite(value) for value in values)
                or sum(value * value for value in values) < 1e-12):
            raise ContractError("Invalid cached vector", "INDEX_RESULT_INVALID")
        fingerprint.update(canonical_bytes([path, sha, start, end]))
        fingerprint.update(struct.pack("<" + "f" * dimensions, *values))
    return fingerprint.hexdigest()


def build_snapshot(request: dict[str, Any]) -> str:
    """Tokenize, infer and persist LanceDB within the limited private worker."""
    with locked_model(Path(request["directory"])):
        return _build_snapshot(request)


def _build_snapshot(request: dict[str, Any]) -> str:
    from tokenizers import Tokenizer
    from .local_embeddings import embed_documents
    model = LocalEmbeddings(request["directory"])
    profile = _profile(model)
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
    directory = Path(request["index_directory"])
    # Initialize Windows asyncio's local socketpair before embedding denies connections.
    connection = import_module("lancedb").connect(str(directory))
    try:
        vectors: list[bytes] = []
        for offset in range(0, len(texts), 512):
            vectors.extend(base64.b64decode(item, validate=True) for item in
                embed_documents({"directory": str(model.directory), "texts": texts[offset:offset + 512]}))
        rows = [{"ordinal": ordinal, "path": path, "sha256": sha, "start_line": start, "end_line": end,
                 "vector": list(struct.unpack("<" + "f" * model.manifest["dimensions"], vector))}
            for ordinal, ((path, sha, start, end), vector) in enumerate(zip(records, vectors, strict=True))]
        connection.create_table("chunks", rows or None, schema=_schema(model.manifest["dimensions"]))
    finally:
        connection.close()
    manifest_sha = digest([list(item) for item in manifest])
    coverage = IndexCoverage(request["scope"], manifest_sha, len(manifest), request["excluded_files"], 0,
                             not request["excluded_files"])
    metadata = {"format": _FORMAT, "workspace": request["workspace"], "profile": asdict(profile),
        "manifest": [list(item) for item in manifest], "coverage": asdict(coverage), "chunk_count": len(rows),
        "records_sha256": _records_hash(rows, dict(manifest), model.manifest["dimensions"])}
    return base64.b64encode(_pack(directory, metadata)).decode("ascii")


def search_snapshot(request: dict[str, Any]) -> list[dict[str, Any]]:
    from .local_embeddings import embed_documents
    snapshot = base64.b64decode(request["snapshot"], validate=True)
    metadata, payloads = _inspect_snapshot(snapshot, request["snapshot_sha256"])
    directory = Path(request["index_directory"])
    for name, raw in payloads.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    connection = import_module("lancedb").connect(str(directory))
    try:
        vector, = embed_documents({"directory": request["directory"], "texts": [request["query"]]})
        if list(connection.table_names(limit=2)) != ["chunks"]:
            raise ContractError("Unexpected LanceDB tables", "INDEX_RESULT_INVALID")
        table = connection.open_table("chunks")
        dimensions = len(base64.b64decode(vector, validate=True)) // 4
        if table.schema != _schema(dimensions) or table.count_rows() != metadata["chunk_count"]:
            raise ContractError("LanceDB schema or count differs", "INDEX_RESULT_INVALID")
        rows = sorted(table.to_arrow().to_pylist(), key=lambda row: row["ordinal"])
        if _records_hash(rows, dict(metadata["manifest"]), dimensions) != metadata["records_sha256"]:
            raise ContractError("LanceDB vectors differ", "INDEX_BINDING_MISMATCH")
        allowed = set(request["allowed"])
        ordinals = [row["ordinal"] for row in rows if row["path"] in allowed]
        if not ordinals:
            return []
        # Only validated integer ordinals enter the filter, with prefiltering before ranking.
        condition = "ordinal IN (" + ",".join(str(ordinal) for ordinal in ordinals) + ")"
        values = list(struct.unpack("<" + "f" * dimensions, base64.b64decode(vector, validate=True)))
        ranked = (table.search(values, vector_column_name="vector", query_type="vector").metric("cosine")
                  .bypass_vector_index().where(condition, prefilter=True).limit(len(ordinals)).to_list())
        ranked.sort(key=lambda row: (row["_distance"], row["path"], row["start_line"], row["end_line"], row["ordinal"]))
        hits = []
        seen = set()
        for row in ranked:
            path, start, end, distance = (row[key] for key in ("path", "start_line", "end_line", "_distance"))
            if not math.isfinite(distance):
                raise ContractError("Invalid LanceDB distance", "INDEX_RESULT_INVALID")
            if (path, start, end) in seen:
                continue
            seen.add((path, start, end))
            hits.append({"path": path, "sha256": row["sha256"], "start_line": start, "end_line": end,
                         "score": min(1., max(-1., 1. - distance))})
            if len(hits) == request["top_k"]:
                break
        return hits
    finally:
        connection.close()


class LocalSemanticIndex:
    """Immutable derived LanceDB cache; queries open a sealed preexisting dataset.

    Sources must be original authorized WorkspacePort observations. This class
    never loads workspace paths, repository modules, credentials or URLs.
    """

    def __init__(self, snapshot: bytes, model: LocalEmbeddings, workspace: IndexWorkspace, guard: FileAccessGuard,
                 profile: SemanticProfile, revision: str, manifest: tuple[tuple[str, str], ...], coverage: IndexCoverage) -> None:
        self._snapshot, self._model, self._workspace, self._guard = snapshot, model, workspace, guard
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
        with tempfile.TemporaryDirectory(prefix="devflow-lance-") as temporary:
            encoded = await run_local("build_semantic", {"directory": str(model.directory), "workspace": asdict(workspace),
                "sources": source_request, "scope": scope, "excluded_files": excluded_files,
                "index_directory": temporary}, control, memory_bytes=1536 * 1048576)
        control.check()
        if access_guard(scope, "list") is not True or any(access_guard(source.path, "read") is not True for source in sources):
            raise ContractError("Index scope changed during embedding", "FILE_ACCESS_DENIED")
        snapshot = base64.b64decode(encoded, validate=True)
        return cls.restore(snapshot, hashlib.sha256(snapshot).hexdigest(), workspace, model, access_guard=access_guard)

    def snapshot(self) -> bytes:
        with self._lock:
            if self._closed:
                raise ContractError("Index is closed", "INDEX_NOT_READY")
            return self._snapshot

    @classmethod
    def restore(cls, snapshot: bytes, expected_sha256: str, workspace: IndexWorkspace,
                model: LocalEmbeddings, *, access_guard: FileAccessGuard) -> LocalSemanticIndex:
        """Restore only a trusted hash-bound local cache, never a repository database."""
        metadata, _ = _inspect_snapshot(snapshot, expected_sha256)
        expected_profile = _profile(model)
        if metadata["workspace"] != asdict(workspace) or metadata["profile"] != asdict(expected_profile):
            raise ContractError("Index snapshot profile differs", "INDEX_BINDING_MISMATCH")
        items = metadata["manifest"]
        if (type(items) is not list or len(items) > _CHUNKS["max_files"]
                or any(type(item) is not list or len(item) != 2 or any(type(value) is not str for value in item) for item in items)):
            raise ContractError("Invalid index manifest", "INDEX_RESULT_INVALID")
        manifest = tuple((item[0], item[1]) for item in items)
        if len({path.casefold() for path, _ in manifest}) != len(manifest):
            raise ContractError("Duplicate index paths", "INDEX_RESULT_INVALID")
        if type(metadata["coverage"]) is not dict or set(metadata["coverage"]) != set(IndexCoverage.__dataclass_fields__):
            raise ContractError("Invalid index coverage fields", "INDEX_RESULT_INVALID")
        coverage = IndexCoverage(**metadata["coverage"])
        validate_relative_path(coverage.scope, directory=True)
        if (type(coverage.indexed_files) is not int or coverage.indexed_files != len(manifest)
                or type(coverage.excluded_files) is not int or not 0 <= coverage.excluded_files <= 100000
                or type(coverage.failed_files) is not int or coverage.failed_files != 0
                or type(coverage.complete) is not bool or coverage.complete != (coverage.excluded_files == 0)
                or type(metadata["chunk_count"]) is not int or not 0 <= metadata["chunk_count"] <= _CHUNKS["max_chunks"]
                or not _sha(metadata["records_sha256"])):
            raise ContractError("Invalid index coverage or vector counts", "INDEX_RESULT_INVALID")
        for path, sha in manifest:
            validate_relative_path(path)
            if (not _sha(sha) or coverage.scope != "." and path.casefold() != coverage.scope.casefold()
                    and not path.casefold().startswith(coverage.scope.casefold() + "/")):
                raise ContractError("Invalid index source manifest", "INDEX_RESULT_INVALID")
        if coverage.manifest_sha256 != digest([list(item) for item in manifest]):
            raise ContractError("Index manifest differs", "INDEX_BINDING_MISMATCH")
        if not callable(access_guard):
            raise TypeError("Index queries require an access guard")
        return cls(snapshot, model, workspace, access_guard, expected_profile, metadata["revision"], manifest, coverage)

    def close(self) -> None:
        with self._lock:
            self._snapshot = b""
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
            with tempfile.TemporaryDirectory(prefix="devflow-lance-") as temporary:
                results = await run_local("semantic", {"directory": str(self._model.directory), "query": request.query,
                    "snapshot": base64.b64encode(snapshot).decode("ascii"),
                    "snapshot_sha256": hashlib.sha256(snapshot).hexdigest(), "allowed": allowed, "top_k": request.top_k,
                    "index_directory": temporary}, control, memory_bytes=1536 * 1048576)
        hits = []
        for item in results:
            if self._guard(item["path"], "read") is True:
                hits.append(SemanticHit(**item))
            else:
                excluded += 1
        control.check()
        coverage = IndexCoverage(request.scope, self._coverage.manifest_sha256, len(allowed), excluded, 0, not excluded)
        return SemanticPage(self._workspace, self.profile, request.query_sha256, self.revision, coverage, tuple(hits))
