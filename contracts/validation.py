"""Offline JSON Schema validation shared by contract producers and consumers."""

from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parent
SCHEMA_ROOT = ROOT / "schemas"
SCHEMA_BASE = "https://schemas.devflow.invalid/v1/"
_SURROGATE = re.compile("[\ud800-\udfff]")


class ContractError(ValueError):
    """A rejected contract, with a stable code and no echoed payload values."""

    def __init__(self, message: str, code: str = "SCHEMA_VALIDATION_FAILED") -> None:
        super().__init__(message)
        self.code = code


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("Duplicate JSON object member")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ContractError("Non-finite numbers are not JSON")


def loads(text: str | bytes) -> Any:
    """Decode JSON without accepting duplicate members or NaN/Infinity."""
    try:
        value = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ContractError("Invalid JSON document") from exc
    _check_json(value)
    return value


def _check_json(value: Any, depth: int = 0) -> None:
    if depth > 64:
        raise ContractError("JSON nesting limit exceeded")
    if type(value) is str:
        if _SURROGATE.search(value) is not None:
            raise ContractError("Unpaired Unicode surrogate is not supported")
        return
    if value is None or type(value) in (bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) is list:
        for item in value:
            _check_json(item, depth + 1)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for key in value:
            _check_json(key, depth + 1)
        for item in value.values():
            _check_json(item, depth + 1)
        return
    raise ContractError("Value is outside the JSON data model")


def read_json(path: Path) -> Any:
    return loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def registry() -> Registry:
    resources: list[tuple[str, Resource]] = []
    seen: set[str] = set()
    for path in sorted(SCHEMA_ROOT.rglob("*.schema.json")):
        schema = read_json(path)
        Draft202012Validator.check_schema(schema)
        identifier = schema["$id"]
        if identifier in seen:
            raise ContractError("Duplicate schema identifier")
        seen.add(identifier)
        resource = Resource.from_contents(schema)
        resources.extend(((identifier, resource), (path.as_uri(), resource)))
    # Registry has no retrieve callback: unknown references fail without network IO.
    return Registry().with_resources(resources)


def contract_version(version: int) -> int:
    if type(version) is not int or version not in (1, 2):
        raise ContractError("Unsupported contract version", "UNSUPPORTED_CONTRACT_VERSION")
    return version


def schema_uri(reference: str, *, version: int = 1) -> str:
    base = f"https://schemas.devflow.invalid/v{contract_version(version)}/"
    return urljoin(base, reference.removeprefix("schemas/"))


@lru_cache(maxsize=256)
def validator(reference: str, *, version: int = 1) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": schema_uri(reference, version=version)}, registry=registry(), format_checker=FormatChecker()
    )


def validate(reference: str, instance: Any, definition: str | None = None, *, version: int = 1) -> None:
    contract_version(version)
    if definition is not None:
        reference = f"{reference}#/$defs/{definition}"
    _check_json(instance)
    error = next(validator(reference, version=version).iter_errors(instance), None)
    if error is not None:
        # jsonschema messages may contain secrets supplied in invalid values.
        raise ContractError(f"Contract rejected by {error.validator}")


def validate_run_invariants(run: dict[str, Any], *, version: int = 1) -> None:
    validate("common.schema.json#/$defs/Run", run, version=version)
    if run["applied_input_seq"] > run["received_input_seq"]:
        raise ContractError("Applied input watermark exceeds received watermark")
    if run["status"] == "succeeded":
        if run["applied_input_seq"] != run["received_input_seq"]:
            raise ContractError("Succeeded run has unapplied inputs")
        if run.get("cancel_requested_at") is not None:
            raise ContractError("Succeeded run has a cancellation intent")
