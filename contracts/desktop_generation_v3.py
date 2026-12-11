"""Automatic-history preparation. The resulting reference uses the v2 receipt exchange."""

from __future__ import annotations

from typing import Any

from .desktop_generation_v2 import _generation_from_json, _generation_to_json
from .validation import ContractError


CONTRACT_VERSION = "desktop-generation.v3"
SCHEMA_URI = "https://schemas.devflow.invalid/desktop-generation/v3/generation.schema.json"
LOGICAL_RUN_VERSION = "logical-run.v2"
_KINDS = frozenset({"PrepareRequest", "PreparedGeneration"})


def _require_prepare_kind(kind: str) -> None:
    if type(kind) is not str or kind not in _KINDS:
        raise ContractError("Invalid automatic-history preparation document", "LOGICAL_GENERATION_DOCUMENT_INVALID")


def generation_to_json(kind: str, value: Any) -> bytes:
    _require_prepare_kind(kind)
    return _generation_to_json(kind, value, schema_uri=SCHEMA_URI, automatic_history=True)


def generation_from_json(kind: str, document: bytes) -> Any:
    _require_prepare_kind(kind)
    return _generation_from_json(kind, document, schema_uri=SCHEMA_URI, automatic_history=True)
