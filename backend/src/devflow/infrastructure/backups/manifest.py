"""Closed, bounded internal package format. It is not a public backup API."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import json
import re
from typing import Any

from contracts.validation import ContractError, loads

MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_DATABASE_BYTES = 256 * 1024 * 1024
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_PACKAGE_BYTES = 1024 * 1024 * 1024
MAX_RUNS = 1024
MAX_ARTIFACTS = 8192
MAX_POSITIONS = 16384
MAX_CHECKPOINTS = 100000
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_HASH = re.compile(r"[a-f0-9]{64}")


class BackupVerificationError(ValueError):
    def __init__(self, code: str = "BACKUP_INVALID") -> None:
        self.code = code
        super().__init__(code)


def require(condition: bool, code: str = "BACKUP_INVALID") -> None:
    if not condition:
        raise BackupVerificationError(code)


def _object(value: Any, keys: str) -> dict[str, Any]:
    require(type(value) is dict and set(value) == set(keys.split()))
    return dict(value)


def _text(value: Any, maximum: int = 256, *, empty: bool = False) -> str:
    require(type(value) is str and (empty or bool(value)) and len(value) <= maximum and "\0" not in value)
    return str(value)


def _id(value: Any) -> str:
    result = _text(value, 128)
    require(_ID.fullmatch(result) is not None)
    return result


def _hash(value: Any) -> str:
    result = _text(value, 64)
    require(_HASH.fullmatch(result) is not None)
    return result


def _integer(value: Any, maximum: int = 9007199254740991, *, minimum: int = 0) -> int:
    require(type(value) is int and minimum <= value <= maximum)
    return int(value)


def _list(value: Any, maximum: int) -> list[Any]:
    require(type(value) is list and len(value) <= maximum)
    return list(value)


@dataclass(frozen=True, slots=True)
class PackageFile:
    path: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sha256: str


@dataclass(frozen=True, slots=True)
class CheckpointReference:
    checkpoint_namespace: str
    checkpoint_id: str


@dataclass(frozen=True, slots=True)
class PositionReference:
    segment_id: str
    position_sha256: str
    checkpoints: tuple[CheckpointReference, ...]


@dataclass(frozen=True, slots=True)
class RunBoundary:
    run_id: str
    status: str
    version: int
    last_event_seq: int
    graph_thread_id: str
    graph_version: str | None
    state_schema_version: int | None
    positions: tuple[PositionReference, ...]


@dataclass(frozen=True, slots=True)
class ArtifactEntry:
    artifact_id: str
    path: str
    owner_kind: str
    owner_id: str
    classification: str
    size_bytes: int
    sha256: str
    source_artifact_id: str | None
    projection_rule_version: int | None


@dataclass(frozen=True, slots=True)
class BackupManifest:
    format_version: int
    backup_id: str
    created_at: str
    business: PackageFile
    checkpoints: PackageFile
    migrations: tuple[Migration, ...]
    saver_name: str
    saver_version: str
    checkpoint_layout: str
    runs: tuple[RunBoundary, ...]
    artifacts: tuple[ArtifactEntry, ...]


def _file(value: Any, path: str) -> PackageFile:
    item = _object(value, "path size_bytes sha256")
    require(item["path"] == path)
    return PackageFile(path, _integer(item["size_bytes"], MAX_DATABASE_BYTES, minimum=512), _hash(item["sha256"]))


def _position(value: Any) -> PositionReference:
    item = _object(value, "segment_id position_sha256 checkpoints")
    checkpoints = []
    for raw in _list(item["checkpoints"], 256):
        entry = _object(raw, "checkpoint_namespace checkpoint_id")
        checkpoints.append(CheckpointReference(_text(entry["checkpoint_namespace"], 4096, empty=True),
                                               _text(entry["checkpoint_id"])))
    require(bool(checkpoints) and len(set(checkpoints)) == len(checkpoints))
    require(sum(entry.checkpoint_namespace == "" for entry in checkpoints) == 1)
    return PositionReference(_id(item["segment_id"]), _hash(item["position_sha256"]), tuple(checkpoints))


def _run(value: Any) -> RunBoundary:
    item = _object(value, "run_id status version last_event_seq graph_thread_id graph_version state_schema_version positions")
    require(item["status"] in ("queued", "running", "waiting_input", "waiting_approval", "recovering",
                               "recovery_required", "cancelling", "succeeded", "failed", "cancelled"))
    graph_version = None if item["graph_version"] is None else _text(item["graph_version"])
    state_version = None if item["state_schema_version"] is None else _integer(item["state_schema_version"], minimum=1)
    require((graph_version is None) == (state_version is None))
    positions = tuple(_position(raw) for raw in _list(item["positions"], MAX_POSITIONS))
    require(len({entry.segment_id for entry in positions}) == len(positions))
    return RunBoundary(_id(item["run_id"]), _text(item["status"]), _integer(item["version"], minimum=1),
                       _integer(item["last_event_seq"]), _text(item["graph_thread_id"]), graph_version,
                       state_version, positions)


def _artifact(value: Any) -> ArtifactEntry:
    item = _object(value, "artifact_id path owner_kind owner_id classification size_bytes sha256 source_artifact_id projection_rule_version")
    artifact_id = _id(item["artifact_id"])
    require(item["path"] == f"artifacts/{artifact_id}.blob")
    require(item["owner_kind"] in ("run", "catalog"))
    require(item["classification"] in ("restricted_raw", "redacted_projection"))
    source = None if item["source_artifact_id"] is None else _id(item["source_artifact_id"])
    rule = None if item["projection_rule_version"] is None else _integer(item["projection_rule_version"], minimum=1)
    if item["classification"] == "restricted_raw":
        require(source is None and rule is None)
    else:
        require(item["owner_kind"] == "run" and source is not None and source != artifact_id and rule is not None)
    maximum = 1048576 if item["owner_kind"] == "catalog" else MAX_ARTIFACT_BYTES
    return ArtifactEntry(artifact_id, item["path"], item["owner_kind"], _id(item["owner_id"]),
                         item["classification"], _integer(item["size_bytes"], maximum), _hash(item["sha256"]), source, rule)


def decode_manifest(content: bytes) -> BackupManifest:
    require(type(content) is bytes and 0 < len(content) <= MAX_MANIFEST_BYTES, "BACKUP_MANIFEST_LIMIT")
    try:
        value = _object(loads(content), "format_version backup_id created_at business checkpoints migrations saver_name saver_version checkpoint_layout runs artifacts")
        require(_integer(value["format_version"]) == 1, "BACKUP_VERSION_UNSUPPORTED")
        created_at = _text(value["created_at"], 64)
        require(datetime.fromisoformat(created_at.replace("Z", "+00:00")).utcoffset() is not None)
        require((value["saver_name"], value["saver_version"], value["checkpoint_layout"]) ==
                ("langgraph-checkpoint-sqlite", "3.1.3", "devflow.checkpoints.sqlite.v1"), "BACKUP_CHECKPOINT_UNSUPPORTED")
        migrations = []
        for raw in _list(value["migrations"], 1024):
            item = _object(raw, "version name sha256")
            version = _integer(item["version"], 9999, minimum=1)
            name = _text(item["name"], 256)
            require(re.fullmatch(r"[0-9]{4}_[a-z0-9_]+\.sql", name) is not None and int(name[:4]) == version)
            migrations.append(Migration(version, name, _hash(item["sha256"])))
        require(bool(migrations) and [item.version for item in migrations] == list(range(1, len(migrations) + 1)))
        runs = tuple(_run(raw) for raw in _list(value["runs"], MAX_RUNS))
        artifacts = tuple(_artifact(raw) for raw in _list(value["artifacts"], MAX_ARTIFACTS))
        require(len({item.run_id for item in runs}) == len(runs))
        require(len({item.graph_thread_id for item in runs}) == len(runs))
        require(sum(len(item.positions) for item in runs) <= MAX_POSITIONS)
        require(len({item.artifact_id for item in artifacts}) == len(artifacts))
        require(len({item.path.casefold() for item in artifacts}) == len(artifacts))
        by_id = {item.artifact_id: item for item in artifacts}
        run_ids = {item.run_id for item in runs}
        for artifact in artifacts:
            require(artifact.owner_kind != "run" or artifact.owner_id in run_ids)
            if artifact.source_artifact_id is not None:
                source = by_id.get(artifact.source_artifact_id)
                require(source is not None and source.owner_kind == "run" and source.owner_id == artifact.owner_id
                        and source.classification == "restricted_raw", "BACKUP_ARTIFACT_REFERENCE")
        business, checkpoints = _file(value["business"], "business.sqlite3"), _file(value["checkpoints"], "checkpoints.sqlite3")
        require(business.size_bytes + checkpoints.size_bytes + sum(item.size_bytes for item in artifacts) <= MAX_PACKAGE_BYTES,
                "BACKUP_PACKAGE_LIMIT")
        return BackupManifest(1, _id(value["backup_id"]), created_at, business, checkpoints, tuple(migrations),
                              value["saver_name"], value["saver_version"], value["checkpoint_layout"], runs, artifacts)
    except (ContractError, TypeError, KeyError, OverflowError, RecursionError, UnicodeError):
        raise BackupVerificationError() from None
    except ValueError as error:
        if isinstance(error, BackupVerificationError):
            raise
        raise BackupVerificationError() from None


def encode_manifest(manifest: BackupManifest) -> bytes:
    require(type(manifest) is BackupManifest)
    content = json.dumps(asdict(manifest), sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    decode_manifest(content)
    return content
