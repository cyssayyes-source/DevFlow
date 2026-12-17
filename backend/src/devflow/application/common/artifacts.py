"""Immutable artifact references and trusted storage capabilities.

References describe content, not permission. The runtime owns registrations and
decides which narrowly scoped reader may be injected into each consumer.
"""
from devflow.application.common.errors import ArtifactError

from dataclasses import dataclass
import re
from typing import Any, Literal, Protocol, runtime_checkable



ArtifactClassification = Literal["restricted_raw", "redacted_projection"]
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_SHA256 = re.compile(r"[a-f0-9]{64}")


class ArtifactAccessDenied(ArtifactError):
    """No matching trusted registration permits this read."""


class ArtifactIntegrityError(ArtifactError):
    """Registered content is absent, unsafe, or fails integrity verification."""


class ArtifactLimitExceeded(ArtifactError):
    """Artifact content exceeds the configured storage limit."""


def validate_artifact_id(value: str) -> None:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError("Invalid artifact or Run identity")


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    artifact_id: str
    sha256: str
    size_bytes: int
    classification: ArtifactClassification

    def __post_init__(self) -> None:
        validate_artifact_id(self.artifact_id)
        if not isinstance(self.sha256, str) or _SHA256.fullmatch(self.sha256) is None:
            raise ValueError("Invalid artifact SHA256")
        if type(self.size_bytes) is not int or not 0 <= self.size_bytes <= 9007199254740991:
            raise ValueError("Invalid artifact size")
        if self.classification not in ("restricted_raw", "redacted_projection"):
            raise ValueError("Invalid artifact classification")


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    run_id: str
    reference: ArtifactRef
    source_artifact_id: str | None = None
    projection_rule_version: int | None = None

    def __post_init__(self) -> None:
        validate_artifact_id(self.run_id)
        if not isinstance(self.reference, ArtifactRef):
            raise ValueError("Artifact reference is required")
        if self.reference.classification == "restricted_raw":
            if self.source_artifact_id is not None or self.projection_rule_version is not None:
                raise ValueError("Raw evidence cannot be a projection")
        else:
            rule = self.projection_rule_version
            if type(rule) is not int or not 1 <= rule <= 9007199254740991:
                raise ValueError("Projection rule version is required")
            if self.source_artifact_id is None:
                raise ValueError("Projection source is required")
            validate_artifact_id(self.source_artifact_id)
            if self.source_artifact_id == self.reference.artifact_id:
                raise ValueError("Projection and source must have distinct identities")


class ArtifactRegistry(Protocol):
    @property
    def database(self) -> object: ...

    def get_artifact(self, artifact_id: str) -> ArtifactRecord | None:
        """Read committed metadata from the trusted runtime registration store."""
        ...


class ArtifactRegistrar(Protocol):
    """Capability for staging an already published artifact registration."""

    def register(
        self, transaction: Any, record: ArtifactRecord, *, kind: str, created_at: str,
    ) -> ArtifactRecord: ...


@runtime_checkable
class ArtifactRegistryStore(ArtifactRegistry, ArtifactRegistrar, Protocol):
    """Combined read and transaction-scoped registration capability."""


@dataclass(frozen=True, slots=True)
class CatalogArtifactRecord:
    """Application-owned definition material, never attributed to a Run."""

    owner_id: str
    reference: ArtifactRef

    def __post_init__(self) -> None:
        validate_artifact_id(self.owner_id)
        if not isinstance(self.reference, ArtifactRef) or self.reference.classification != "restricted_raw":
            raise ValueError("Catalog material must be a restricted raw artifact")
        if self.reference.size_bytes > 1048576:
            raise ArtifactLimitExceeded("Catalog material exceeds 1 MiB")


class CatalogArtifactPublication(Protocol):
    """Opaque trusted publication capability; do not expose it to consumers."""

    @property
    def record(self) -> CatalogArtifactRecord: ...


class CatalogArtifactRegistry(Protocol):
    @property
    def database(self) -> object: ...

    def get_catalog_artifact(self, artifact_id: str) -> CatalogArtifactRecord | None: ...


class CatalogArtifactWriter(Protocol):
    def publish_catalog_raw(self, owner_id: str, content: bytes) -> CatalogArtifactPublication: ...


class CatalogArtifactReader(Protocol):
    def read_catalog(self, reference: ArtifactRef, *, owner_id: str) -> bytes: ...


class ArtifactWriter(Protocol):
    def publish_raw(self, run_id: str, content: bytes) -> ArtifactRecord: ...

    def publish_projection(
        self, run_id: str, content: bytes, *, projection_rule_version: int,
        source_artifact_id: str,
    ) -> ArtifactRecord: ...


class InternalArtifactReader(Protocol):
    def read_internal(self, reference: ArtifactRef, *, run_id: str) -> bytes:
        """Trusted capability; runtime authorization must precede injection/use."""
        ...


class ProjectionReader(Protocol):
    def read_projection(self, artifact_id: str, *, run_id: str) -> bytes:
        """Read only a registered display projection within the authorized Run."""
        ...
