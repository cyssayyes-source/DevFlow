"""Canonical representation of immutable Run facts and receipt inputs."""

import hashlib
from typing import Any

from devflow.application.common.errors import RunCreationError
from devflow.application.common.serialization import canonical_json


_MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024


def encode_snapshot(value: Any) -> str:
    result = canonical_json(value)
    if len(result.encode("utf-8")) > _MAX_SNAPSHOT_BYTES:
        raise RunCreationError("RUN_SNAPSHOT_TOO_LARGE")
    return result


def snapshot_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
