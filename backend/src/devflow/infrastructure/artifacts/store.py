"""Synchronous, bounded file storage; offload calls from an async event loop."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
import secrets
import tempfile
from typing import cast
from uuid import uuid4

from devflow.infrastructure.write_barrier import storage_write_barrier
from devflow.application.common.errors import ArtifactError

from devflow.application.common.artifacts import (
    ArtifactAccessDenied, ArtifactClassification, ArtifactIntegrityError,
    ArtifactLimitExceeded, ArtifactRecord, ArtifactRef, ArtifactRegistry, ArtifactRegistryStore,
    CatalogArtifactPublication, CatalogArtifactRecord, CatalogArtifactRegistry,
    validate_artifact_id,
)


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


@dataclass(frozen=True, slots=True)
class _CatalogPublication:
    record: CatalogArtifactRecord
    issuer: object = field(repr=False, compare=False)
    proof: bytes = field(repr=False)


class LocalArtifactStore:
    """Use only in a trusted, app-owned directory outside target workspaces.

    This adapter does not establish Windows ACLs or isolate hostile same-user
    processes. Published records must be registered by the runtime's UoW before
    they become readable; a failed registration can leave an unreferenced blob.
    """

    def __init__(
        self, root: Path, registry: ArtifactRegistry, *, max_bytes: int = 64 * 1024 * 1024,
        catalog_registry: CatalogArtifactRegistry | None = None,
    ) -> None:
        if type(max_bytes) is not int or not 0 < max_bytes <= 64 * 1024 * 1024:
            raise ValueError("Artifact limit must be between 1 byte and 64 MiB")
        self._root = Path(os.path.abspath(root))
        self._registry = registry
        self._catalog_registry = catalog_registry
        self._catalog_issuer = object()
        self._catalog_key = secrets.token_bytes(32)
        self._max_bytes = max_bytes
        self._root_identity = self._check_root()
        self.write_barrier = storage_write_barrier(self._root)

    def _check_root(self) -> tuple[int, int]:
        try:
            for component in (*reversed(self._root.parents), self._root):
                info = component.lstat()
                if _is_link(info) or not stat.S_ISDIR(info.st_mode):
                    raise ArtifactIntegrityError("Artifact root contains an unsafe directory")
            identity = _identity(info)
            if hasattr(self, "_root_identity") and identity != self._root_identity:
                raise ArtifactIntegrityError("Artifact root identity changed")
            return identity
        except OSError as error:
            raise ArtifactIntegrityError("Artifact root is unavailable") from error

    @property
    def registry(self) -> ArtifactRegistryStore:
        """Committed registration capability used for composition checks."""
        return cast(ArtifactRegistryStore, self._registry)

    @property
    def root(self) -> Path:
        """Application-owned artifact directory identity."""
        return self._root

    def check_root(self) -> tuple[int, int]:
        """Validate and return the application-owned directory identity."""
        return self._check_root()

    @property
    def catalog_registry(self) -> CatalogArtifactRegistry | None:
        """Committed catalog ownership capability used by composition checks."""
        return self._catalog_registry

    def _path(self, artifact_id: str) -> Path:
        validate_artifact_id(artifact_id)
        return self._root / (artifact_id + ".blob")

    def _registered(self, artifact_id: str, run_id: str) -> ArtifactRecord:
        validate_artifact_id(artifact_id)
        validate_artifact_id(run_id)
        record = self._registry.get_artifact(artifact_id)
        if self._catalog_registry is not None and self._catalog_registry.get_catalog_artifact(artifact_id) is not None:
            raise ArtifactAccessDenied("Catalog material cannot be read as Run evidence")
        if (
            record is None or record.run_id != run_id
            or record.reference.artifact_id != artifact_id
        ):
            raise ArtifactAccessDenied("Artifact is not registered for this Run")
        return record

    def publish_raw(self, run_id: str, content: bytes) -> ArtifactRecord:
        return self._publish(run_id, content, "restricted_raw", None, None)

    def publish_projection(
        self, run_id: str, content: bytes, *, projection_rule_version: int,
        source_artifact_id: str,
    ) -> ArtifactRecord:
        source = self._registered(source_artifact_id, run_id)
        if source.reference.classification != "restricted_raw":
            raise ArtifactAccessDenied("Projection source must be registered raw evidence")
        self._read_verified(source.reference)
        return self._publish(
            run_id, content, "redacted_projection", source_artifact_id,
            projection_rule_version,
        )

    def _publish(
        self, run_id: str, content: bytes, classification: ArtifactClassification,
        source_artifact_id: str | None, projection_rule_version: int | None,
    ) -> ArtifactRecord:
        if not isinstance(content, bytes):
            raise TypeError("Artifact content must be immutable bytes")
        if len(content) > self._max_bytes:
            raise ArtifactLimitExceeded("Artifact exceeds the configured byte limit")
        reference = ArtifactRef(
            "artifact_" + uuid4().hex, hashlib.sha256(content).hexdigest(),
            len(content), classification,
        )
        record = ArtifactRecord(run_id, reference, source_artifact_id, projection_rule_version)
        if self._catalog_registry is not None and self._catalog_registry.get_catalog_artifact(reference.artifact_id) is not None:
            raise ArtifactAccessDenied("Artifact identity already belongs to a catalog")
        self._publish_bytes(reference, content)
        return record

    def _publish_bytes(self, reference: ArtifactRef, content: bytes) -> None:
        with self.write_barrier.writer():
            self._write_bytes(reference, content)

    def _write_bytes(self, reference: ArtifactRef, content: bytes) -> None:
        self._check_root()
        temporary: Path | None = None
        try:
            descriptor, name = tempfile.mkstemp(prefix=".pending-", dir=self._root)
            temporary = Path(name)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            self._check_root()
            # Linking publishes complete bytes without replacing an existing ID.
            os.link(temporary, self._path(reference.artifact_id), follow_symlinks=False)
            temporary.unlink()
            temporary = None
            self._sync_directory()
            self._read_verified(reference)
        except OSError as error:
            raise ArtifactError("Artifact publication failed") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _sync_directory(self) -> None:
        # Windows has no portable directory fsync; ACL/durability is deployment-owned.
        if os.name != "nt":
            descriptor = os.open(self._root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)

    def _read_verified(self, reference: ArtifactRef) -> bytes:
        if reference.size_bytes > self._max_bytes:
            raise ArtifactLimitExceeded("Registered artifact exceeds the byte limit")
        self._check_root()
        path = self._path(reference.artifact_id)
        try:
            before = path.lstat()
            if _is_link(before) or not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise ArtifactIntegrityError("Artifact content is not a private regular file")
            if before.st_size != reference.size_bytes:
                raise ArtifactIntegrityError("Artifact size differs from its registration")
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
            with os.fdopen(descriptor, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if _identity(opened) != _identity(before) or not stat.S_ISREG(opened.st_mode):
                    raise ArtifactIntegrityError("Artifact identity changed during open")
                content = stream.read(reference.size_bytes + 1)
                after = os.fstat(stream.fileno())
            current = path.lstat()
            self._check_root()
            if (
                _is_link(current) or _identity(current) != _identity(before)
                or after.st_nlink != 1 or after.st_size != reference.size_bytes
                or len(content) != reference.size_bytes
                or hashlib.sha256(content).hexdigest() != reference.sha256
            ):
                raise ArtifactIntegrityError("Artifact bytes or identity failed verification")
            return content
        except OSError as error:
            raise ArtifactIntegrityError("Artifact content is missing or unavailable") from error

    def read_internal(self, reference: ArtifactRef, *, run_id: str) -> bytes:
        record = self._registered(reference.artifact_id, run_id)
        if record.reference != reference:
            raise ArtifactAccessDenied("Artifact reference differs from its registration")
        return self._read_verified(record.reference)

    def read_projection(self, artifact_id: str, *, run_id: str) -> bytes:
        record = self._registered(artifact_id, run_id)
        if record.reference.classification != "redacted_projection":
            raise ArtifactAccessDenied("Raw evidence cannot be read through display access")
        return self._read_verified(record.reference)

    def publish_catalog_raw(self, owner_id: str, content: bytes) -> CatalogArtifactPublication:
        """Publish definition bytes; only the returned proof permits precommit verification."""
        if self._catalog_registry is None:
            raise ArtifactAccessDenied("Catalog storage is not configured")
        validate_artifact_id(owner_id)
        if not isinstance(content, bytes):
            raise TypeError("Artifact content must be immutable bytes")
        if len(content) > min(self._max_bytes, 1048576):
            raise ArtifactLimitExceeded("Catalog material exceeds the configured byte limit")
        reference = ArtifactRef(
            "catalog_artifact_" + uuid4().hex, hashlib.sha256(content).hexdigest(),
            len(content), "restricted_raw",
        )
        record = CatalogArtifactRecord(owner_id, reference)
        if (self._registry.get_artifact(reference.artifact_id) is not None
                or self._catalog_registry.get_catalog_artifact(reference.artifact_id) is not None):
            raise ArtifactAccessDenied("Artifact identity is already registered")
        self._publish_bytes(reference, content)
        return _CatalogPublication(record, self._catalog_issuer, self._catalog_proof(record))

    def _catalog_proof(self, record: CatalogArtifactRecord) -> bytes:
        ref = record.reference
        document = "\0".join((record.owner_id, ref.artifact_id, ref.sha256, str(ref.size_bytes), ref.classification))
        return hmac.digest(self._catalog_key, document.encode("ascii"), "sha256")

    def verify_catalog_publication(self, publication: CatalogArtifactPublication) -> bytes:
        """Management-only precommit check, never an ordinary catalog reader."""
        if (self._catalog_registry is None or not isinstance(publication, _CatalogPublication)
                or publication.issuer is not self._catalog_issuer):
            raise ArtifactAccessDenied("Catalog publication was not issued by this store")
        record = publication.record
        if not hmac.compare_digest(publication.proof, self._catalog_proof(record)):
            raise ArtifactAccessDenied("Catalog publication metadata changed")
        if self._registry.get_artifact(record.reference.artifact_id) is not None:
            raise ArtifactAccessDenied("Catalog identity is registered as Run evidence")
        registered = self._catalog_registry.get_catalog_artifact(record.reference.artifact_id)
        if registered is not None and registered != record:
            raise ArtifactAccessDenied("Catalog publication differs from registered ownership")
        return self._read_verified(record.reference)

    def read_catalog(self, reference: ArtifactRef, *, owner_id: str) -> bytes:
        validate_artifact_id(owner_id)
        if self._catalog_registry is None:
            raise ArtifactAccessDenied("Catalog storage is not configured")
        record = self._catalog_registry.get_catalog_artifact(reference.artifact_id)
        if (record is None or record.owner_id != owner_id or record.reference != reference
                or self._registry.get_artifact(reference.artifact_id) is not None):
            raise ArtifactAccessDenied("Catalog artifact is not registered for this owner")
        content = self._read_verified(record.reference)
        if self._catalog_registry.get_catalog_artifact(reference.artifact_id) != record:
            raise ArtifactAccessDenied("Catalog artifact registration changed while reading")
        return content
