"""Semantic progress for a committed build, independent of cache object IDs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.graph import GraphIdentity


def build_progress(identity: GraphIdentity, call_id: str, data: dict[str, Any],
                   evidence: dict[str, Any], *,
                   read: Callable[[dict[str, Any]], dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate the original manifest before dropping receipt/cache identities."""
    try:
        record = data["data"]["index"]
        if (set(data) != {"data", "error_code"} or set(data["data"]) != {"index"}
                or set(record) != {"identity", "call_id", "snapshot_ref", "manifest_ref", "revision", "scope",
                                   "indexed_files", "configuration_revision"}
                or record["identity"] != asdict(identity) or record["call_id"] != call_id
                or evidence != {"identity": asdict(identity), "call_id": call_id,
                                "coverage": "explicit-paths", "atomic_snapshot": False}):
            raise ValueError("Original index result differs")
        manifest = read(record["manifest_ref"])
        if (set(manifest) != {"version", "identity", "call_id", "workspace", "scope", "revision",
                "configuration_revision", "profile", "snapshot_ref", "sources", "coverage", "atomic_snapshot"}
                or manifest["version"] != "local-index.v1" or manifest["identity"] != asdict(identity)
                or manifest["call_id"] != call_id or manifest["scope"] != record["scope"]
                or manifest["revision"] != record["revision"] or manifest["snapshot_ref"] != record["snapshot_ref"]
                or manifest["configuration_revision"] != record["configuration_revision"]
                or len(manifest["sources"]) != record["indexed_files"]
                or manifest["coverage"] != "explicit-paths" or manifest["atomic_snapshot"] is not False):
            raise ValueError("Original index manifest differs")
        # LanceDB snapshot filenames and ZIP metadata can vary for identical
        # sources. Only the original source/profile facts represent progress.
        semantic = {key: manifest[key] for key in (
            "workspace", "scope", "profile", "sources", "coverage", "atomic_snapshot")}
        return {"data": semantic, "error_code": data["error_code"]}, semantic
    except (KeyError, TypeError, ValueError) as error:
        raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT") from error
