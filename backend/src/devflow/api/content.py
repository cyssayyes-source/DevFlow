"""Authenticated, bounded UTF-8 pages from immutable display projections."""

from __future__ import annotations

import hashlib
from typing import Any, Protocol

from contracts.desktop_v1 import validate_desktop
from devflow.application.common.artifacts import (
    ArtifactAccessDenied, ArtifactIntegrityError, ArtifactLimitExceeded,
    ArtifactRegistry, ProjectionReader,
)


class ContentAuthorization(Protocol):
    def authenticate(self, authorization: str | None) -> None: ...

    def require_run_access(self, run_id: str) -> None:
        """Check the authenticated desktop principal's current Run ownership."""
        ...


class ProjectionContentService:
    def __init__(
        self, authorization: ContentAuthorization, registry: ArtifactRegistry,
        reader: ProjectionReader, *, maximum_artifact_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        if type(maximum_artifact_bytes) is not int or not 1 <= maximum_artifact_bytes <= 64 * 1024 * 1024:
            raise ValueError("Projection byte limit must be between 1 byte and 64 MiB")
        self._authorization, self._registry, self._reader = authorization, registry, reader
        self._maximum = maximum_artifact_bytes

    def read(self, authorization: str | None, request: dict[str, Any]) -> dict[str, Any]:
        self._authorization.authenticate(authorization)
        validate_desktop("ProjectionReadRequest", request)
        run_id, artifact_id = request["run_id"], request["artifact_id"]
        self._authorization.require_run_access(run_id)
        record = self._registry.get_artifact(artifact_id)
        if (record is None or record.run_id != run_id or record.reference.artifact_id != artifact_id
                or record.reference.classification != "redacted_projection"
                or record.reference.sha256 != request["sha256"]):
            raise ArtifactAccessDenied("No matching display projection is available")
        if record.reference.size_bytes > self._maximum:
            raise ArtifactLimitExceeded("Projection exceeds the configured read limit")
        content = self._reader.read_projection(artifact_id, run_id=run_id)
        if (type(content) is not bytes or len(content) != record.reference.size_bytes
                or hashlib.sha256(content).hexdigest() != record.reference.sha256):
            raise ArtifactIntegrityError("Projection bytes differ from their registration")
        try:
            text = content.decode("utf-8", errors="strict")
        except UnicodeError:
            raise ArtifactIntegrityError("Display projection is not UTF-8 text") from None
        offset = request["offset"]
        if offset > len(text):
            raise ValueError("Projection offset is outside the immutable content")
        page = text[offset:offset + request["limit"]]
        end = offset + len(page)
        result = {
            "protocol_version": 1, "run_id": run_id, "artifact_id": artifact_id,
            "sha256": record.reference.sha256, "classification": "redacted_projection",
            "size_bytes": len(content), "offset": offset, "next_offset": end if end < len(text) else None,
            "total_code_points": len(text), "text": page, "truncated": end < len(text),
            "projection_rule_version": record.projection_rule_version,
        }
        self._authorization.authenticate(authorization)
        self._authorization.require_run_access(run_id)
        validate_desktop("ProjectionPage", result)
        return result
