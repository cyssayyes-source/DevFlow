"""Synchronous, bounded file storage; offload calls from an async event loop."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import tempfile
from uuid import uuid4

from devflow.runtime.ports.artifacts import (
    ArtifactAccessDenied, ArtifactClassification, ArtifactError, ArtifactIntegrityError,
    ArtifactLimitExceeded, ArtifactRecord, ArtifactRef, ArtifactRegistry,
    validate_artifact_id,
)


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


class LocalArtifactStore:
    """Use only in a trusted, app-owned directory outside target workspaces.

    This adapter does not establish Windows ACLs or isolate hostile same-user
    processes. Published records must be registered by the runtime's UoW before
    they become readable; a failed registration can leave an unreferenced blob.
    """

    def __init__(
        self, root: Path, registry: ArtifactRegistry, *, max_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        if type(max_bytes) is not int or not 0 < max_bytes <= 64 * 1024 * 1024:
            raise ValueError("Artifact limit must be between 1 byte and 64 MiB")
        self._root = Path(os.path.abspath(root))
        self._registry = registry
        self._max_bytes = max_bytes
        self._root_identity = self._check_root()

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

    def _path(self, artifact_id: str) -> Path:
        validate_artifact_id(artifact_id)
        return self._root / (artifact_id + ".blob")

    def _registered(self, artifact_id: str, run_id: str) -> ArtifactRecord:
        validate_artifact_id(artifact_id)
        validate_artifact_id(run_id)
        record = self._registry.get_artifact(artifact_id)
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
            return record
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
