"""Release immutability and upgrade preflight; never executes a migration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .validation import ContractError, ROOT, read_json


def fingerprint(document: Any) -> str:
    payload = json.dumps(document, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def check_baseline(baseline: dict[str, Any], root: Path = ROOT) -> None:
    """Published files stay immutable. Add a new version and retain old readers."""
    if baseline.get("format_version") != 1 or not baseline.get("files"):
        raise ContractError("Unsupported or empty release baseline")
    for name, expected_hash in baseline["files"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ContractError(f"Published contract missing: {name}", "CONTRACT_MIGRATION_REQUIRED")
        if fingerprint(read_json(path)) != expected_hash:
            raise ContractError(f"Published contract changed: {name}", "CONTRACT_MIGRATION_REQUIRED")


def plan_storage_upgrade(stored_version: int, target_version: int, migrations: list[dict]) -> list[dict]:
    """Require a complete, unambiguous sequence; schema upgrades do not resume a graph."""
    def validate_version(value: Any) -> bool:
        return type(value) is int and 0 <= value <= 9007199254740991
    if not validate_version(stored_version) or not validate_version(target_version):
        raise ContractError("Storage versions must be nonnegative integers")
    if stored_version > target_version:
        raise ContractError("Newer storage cannot be opened by this version", "STORAGE_DOWNGRADE_REFUSED")
    by_source: dict[int, dict] = {}
    for migration in migrations:
        if set(migration) != {"from_version", "to_version", "migration_id", "sha256"}:
            raise ContractError("Migration descriptor has unexpected fields")
        source, target = migration["from_version"], migration["to_version"]
        if not validate_version(source) or not validate_version(target) or target != source + 1:
            raise ContractError("Storage migrations must advance one version")
        if source in by_source:
            raise ContractError("Ambiguous storage migration")
        if not isinstance(migration["migration_id"], str) or not migration["migration_id"]:
            raise ContractError("Migration ID is required")
        digest = migration["sha256"]
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ContractError("Migration checksum is required")
        by_source[source] = migration
    plan = []
    version = stored_version
    while version < target_version:
        if version not in by_source:
            raise ContractError("Storage migration chain is incomplete", "STORAGE_MIGRATION_REQUIRED")
        plan.append(by_source[version].copy())
        version += 1
    return plan


def checkpoint_disposition(stored: dict, supported: list[dict], *, terminal: bool) -> str:
    """Compatibility must match graph, state schema and every tool definition version."""
    if type(terminal) is not bool:
        raise ContractError("Terminal flag must be boolean")

    def validate_descriptor(descriptor: dict) -> None:
        if not isinstance(descriptor, dict) or set(descriptor) != {"graph_version", "state_schema_version", "tool_versions"}:
            raise ContractError("Checkpoint compatibility descriptor is incomplete")
        if not isinstance(descriptor["graph_version"], str) or not descriptor["graph_version"]:
            raise ContractError("Graph version is required")
        if type(descriptor["state_schema_version"]) is not int or descriptor["state_schema_version"] < 1:
            raise ContractError("State schema version must be positive")
        versions = descriptor["tool_versions"]
        if not isinstance(versions, dict) or any(
            not isinstance(k, str) or not k or type(v) is not int or v < 1
            for k, v in versions.items()
        ):
            raise ContractError("Tool versions must be explicit")

    validate_descriptor(stored)
    for descriptor in supported:
        validate_descriptor(descriptor)
    if terminal:
        return "read_only"
    return "compatible" if stored in supported else "recovery_required"
