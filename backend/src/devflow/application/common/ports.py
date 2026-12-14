"""Small application-facing capability ports."""

from __future__ import annotations

from typing import Any, Protocol


class ArtifactRegistry(Protocol):
    def get_artifact(self, artifact_id: str) -> Any | None: ...


class InternalArtifactReader(Protocol):
    def read_internal(self, reference: Any, *, run_id: str) -> bytes: ...
