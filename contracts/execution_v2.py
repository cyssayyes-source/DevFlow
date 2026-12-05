"""Offline execution/workspace facts, lossless wire mapping and binding checks."""

from __future__ import annotations

import base64
import binascii
from dataclasses import asdict, is_dataclass
import hashlib
import json
from pathlib import PurePosixPath, PureWindowsPath
import re
from typing import Any, cast

from .validation import ContractError, loads, validate


SCHEMA_URI = "https://schemas.devflow.invalid/tools/v2/execution.schema.json"
_FACTS = frozenset({"ExecutionCapabilities", "ExecutionWorkspace", "ExecutionSpec", "ExecutionReservation",
                   "ProcessIdentity", "ProcessObservation", "ExecutionOutput", "FileIdentity", "FileSnapshot",
                   "FileObservation", "FileWritePlan", "FileWriteResult"})
_UINT64_FIELDS = frozenset({"volume", "file_id", "creation_time_100ns"})
_INTEGER_FIELDS = frozenset({"run_epoch", "max_output_bytes", "pid", "exit_code", "active_processes", "size", "after_size"})
_BYTE_FIELDS = frozenset({"stdout", "stderr", "content"})
_TUPLE_FIELDS = frozenset({"supported", "unsupported", "argv"})
_RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])(?:\.|$)", re.I)
_MAX_BYTES = 64 * 1024 * 1024


def _relative(path: str, *, allow_root: bool = False) -> None:
    if path == "." and allow_root:
        return
    if any(not part or part in {".", ".."} or part[-1:] in {".", " "} or _RESERVED.match(part)
           for part in path.split("/")):
        raise ContractError("Noncanonical execution path", "EXECUTION_PATH_INVALID")


def _uint64(value: str) -> int:
    number = int(value)
    if number > 18446744073709551615:
        raise ContractError("Platform identity exceeds uint64", "EXECUTION_IDENTITY_INVALID")
    return number


def _decode_bytes(value: str) -> bytes:
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ContractError("Invalid byte encoding", "EXECUTION_BYTES_INVALID") from exc
    if len(data) > _MAX_BYTES or base64.b64encode(data).decode("ascii") != value:
        raise ContractError("Noncanonical or oversized byte encoding", "EXECUTION_BYTES_INVALID")
    return data


def _semantics(value: Any) -> None:
    if isinstance(value, list):
        for item in value:
            _semantics(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in _INTEGER_FIELDS and item is not None and type(item) is not int:
                raise ContractError("Execution integer fields require exact integers", "EXECUTION_INTEGER_INVALID")
            if key in _UINT64_FIELDS:
                _uint64(item)
            elif key == "root_identity" and isinstance(item, list):
                for number in item:
                    _uint64(number)
            elif key in _BYTE_FIELDS and item is not None:
                _decode_bytes(item)
            elif key == "path":
                _relative(item)
            elif key == "cwd":
                _relative(item, allow_root=True)
            _semantics(item)
        if "root" in value:
            root = value["root"]
            parsed = PureWindowsPath(root) if re.match(r"^[A-Za-z]:", root) else PurePosixPath(root)
            if not parsed.is_absolute() or ".." in parsed.parts:
                raise ContractError("Invalid absolute workspace root", "EXECUTION_PATH_INVALID")
        if "supported" in value and set(value["supported"]) & set(value["unsupported"]):
            raise ContractError("Conflicting capability declarations", "EXECUTION_CAPABILITY_CONFLICT")
        if "argv" in value:
            if not value["argv"][0] or sum(len(part) for part in value["argv"]) > 30000:
                raise ContractError("Invalid execution argument bound", "EXECUTION_COMMAND_INVALID")
        if "snapshot" in value and value["content"] is not None:
            content = _decode_bytes(value["content"])
            if len(content) != value["snapshot"]["size"] or hashlib.sha256(content).hexdigest() != value["snapshot"]["sha256"]:
                raise ContractError("File byte evidence mismatch", "EXECUTION_BYTES_INVALID")
        if "stdout" in value and len(_decode_bytes(value["stdout"])) + len(_decode_bytes(value["stderr"])) > 1048576:
            raise ContractError("Process output limit exceeded", "EXECUTION_OUTPUT_LIMIT")


def validate_execution_fact(kind: str, value: Any) -> None:
    if kind not in _FACTS:
        raise ContractError("Unknown execution fact", "UNKNOWN_EXECUTION_FACT")
    validate(SCHEMA_URI, value, kind)
    _semantics(value)


def _to_wire(value: Any, key: str = "") -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    if key in _UINT64_FIELDS:
        if type(value) is not int or not 0 <= value <= 18446744073709551615:
            raise ContractError("Invalid platform identity", "EXECUTION_IDENTITY_INVALID")
        return str(value)
    if key in _BYTE_FIELDS and value is not None:
        if type(value) is not bytes or len(value) > _MAX_BYTES:
            raise ContractError("Expected bounded raw bytes", "EXECUTION_BYTES_INVALID")
        return base64.b64encode(value).decode("ascii")
    if key == "root_identity" and isinstance(value, (tuple, list)):
        return [_to_wire(number, "file_id") for number in value]
    if isinstance(value, dict):
        return {name: _to_wire(item, name) for name, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_to_wire(item) for item in value]
    return value


def _from_wire(value: Any, key: str = "") -> Any:
    if key in _UINT64_FIELDS:
        return _uint64(value)
    if key in _BYTE_FIELDS and value is not None:
        return _decode_bytes(value)
    if key == "root_identity" and isinstance(value, list):
        return tuple(_uint64(number) for number in value)
    if isinstance(value, dict):
        return {name: _from_wire(item, name) for name, item in value.items()}
    if isinstance(value, list):
        items = [_from_wire(item) for item in value]
        return tuple(items) if key in _TUPLE_FIELDS else items
    return value


def execution_to_wire(kind: str, fact: Any) -> dict[str, Any]:
    if kind not in _FACTS:
        raise ContractError("Unknown execution fact", "UNKNOWN_EXECUTION_FACT")
    value = _to_wire(fact)
    validate_execution_fact(kind, value)
    return cast(dict[str, Any], value)


def execution_from_wire(kind: str, value: Any) -> dict[str, Any]:
    if kind not in _FACTS:
        raise ContractError("Unknown execution fact", "UNKNOWN_EXECUTION_FACT")
    validate_execution_fact(kind, value)
    return cast(dict[str, Any], _from_wire(value))


def execution_to_json(kind: str, fact: Any) -> bytes:
    return json.dumps(execution_to_wire(kind, fact), ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


def execution_from_json(kind: str, document: bytes | str) -> dict[str, Any]:
    if type(document) not in (bytes, str) or len(document) > 90 * 1024 * 1024:
        raise ContractError("Execution document limit exceeded", "EXECUTION_PAYLOAD_TOO_LARGE")
    return execution_from_wire(kind, loads(document))


def execution_spec_digest(spec: Any) -> str:
    """Matches the existing v1 backend digest; wire encoding does not change it."""
    value = execution_from_wire("ExecutionSpec", execution_to_wire("ExecutionSpec", spec))
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_execution_binding(workspace: Any, spec: Any, reservation: Any,
                               *, identity: Any | None = None, backend_id: str | None = None) -> None:
    for kind, value in (("ExecutionWorkspace", workspace), ("ExecutionSpec", spec),
                        ("ExecutionReservation", reservation)):
        validate_execution_fact(kind, value)
    shared = ("run_id", "workspace_id", "run_epoch", "execution_policy_digest")
    if (any(workspace[key] != spec[key] for key in shared)
            or workspace["execution_workspace_ref"] != spec["execution_workspace_ref"]
            or any(reservation[key] != spec[key] for key in (*shared, "call_id", "reservation_id"))
            or reservation["spec_digest"] != execution_spec_digest(execution_from_wire("ExecutionSpec", spec))):
        raise ContractError("Execution reservation binding mismatch", "EXECUTION_BINDING_MISMATCH")
    if identity is not None:
        validate_execution_fact("ProcessIdentity", identity)
        if (any(identity[key] != spec[key] for key in ("run_id", "workspace_id", "run_epoch", "call_id",
                                                      "reservation_id", "execution_workspace_ref"))
                or backend_id is not None and identity["backend_id"] != backend_id):
            raise ContractError("Process identity binding mismatch", "EXECUTION_BINDING_MISMATCH")


def validate_file_write_binding(plan: Any, result: Any) -> None:
    validate_execution_fact("FileWritePlan", plan)
    validate_execution_fact("FileWriteResult", result)
    observed = result["observation"]
    if observed is not None and observed["path"] != plan["expected"]["path"]:
        raise ContractError("File result scope mismatch", "EXECUTION_BINDING_MISMATCH")
    if result["status"] == "applied" and (observed["sha256"] != plan["after_sha256"]
            or observed["size"] != plan["after_size"] or observed["exists"] != (plan["after_sha256"] is not None)
            or any(observed[key] != plan["expected"][key] for key in ("root_identity", "parent_identity"))):
        raise ContractError("File after-image mismatch", "EXECUTION_BINDING_MISMATCH")
