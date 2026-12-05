"""Complete display tree codec; no conversion back to executable arguments."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
import math
from typing import Any

from .validation import ContractError, loads, validate


SCHEMA_URI = "https://schemas.devflow.invalid/approval-display/v1/display.schema.json"
MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
MAX_NODES = 65536


def validate_approval_display(value: Any) -> None:
    validate(SCHEMA_URI, value, "ApprovalDisplay")
    nodes: dict[str, dict[str, Any]] = {}
    containers = {item["path"]: item for item in value["containers"]}
    for item in value["containers"] + value["fields"]:
        path = item["path"]
        if path in nodes or path.count("/") > 64 or path and not path.startswith("/"):
            raise ContractError("Approval display paths must be unique and bounded")
        if "size" in item and type(item["size"]) is not int:
            raise ContractError("Approval display sizes must be exact integers")
        nodes[path] = item
    if not 1 <= len(nodes) <= MAX_NODES or "" not in nodes:
        raise ContractError("Approval display requires a bounded complete root")
    root = nodes[""]
    if root.get("type") != "object" and root.get("value", {}).get("type") != "redacted":
        raise ContractError("Approval arguments require an object root")
    children: dict[str, set[str]] = {path: set() for path in containers}
    for path in nodes:
        if not path:
            continue
        parent, _, name = path.rpartition("/")
        if parent not in containers:
            raise ContractError("Approval display contains an orphan or concealed child")
        children[parent].add(name)
    for path, container in containers.items():
        names = children[path]
        if len(names) != container["size"]:
            raise ContractError("Approval display container is incomplete")
        if container["type"] == "array" and names != {str(index) for index in range(len(names))}:
            raise ContractError("Approval display array indices are incomplete")


def approval_display_to_json(value: Any) -> bytes:
    validate_approval_display(value)
    content = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(content) > MAX_DOCUMENT_BYTES:
        raise ContractError("Approval display exceeds its byte limit")
    return content


def approval_display_from_json(content: bytes) -> dict[str, Any]:
    if type(content) is not bytes or len(content) > MAX_DOCUMENT_BYTES:
        raise ContractError("Approval display exceeds its byte limit")
    try:
        text = content.decode("utf-8", errors="strict")
        # Preserve numeric spelling long enough to reject precision loss before
        # the common decoder validates duplicate members and the JSON data model.
        json.loads(text, parse_float=_safe_float)
        value = loads(text)
    except UnicodeError:
        raise ContractError("Approval display must be UTF-8") from None
    except (ValueError, RecursionError):
        raise ContractError("Invalid approval display JSON") from None
    validate_approval_display(value)
    if not isinstance(value, dict):
        raise ContractError("Approval display must be an object")
    return value


def _safe_float(spelling: str) -> float:
    parsed = float(spelling)
    try:
        if not math.isfinite(parsed) or Decimal(spelling) != Decimal(str(parsed)):
            raise ContractError("Approval display number loses decimal precision")
    except InvalidOperation:
        raise ContractError("Invalid approval display number") from None
    return parsed
