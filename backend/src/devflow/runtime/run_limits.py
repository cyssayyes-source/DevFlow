"""Explicit Run limits; per-operation timeouts and accounting remain separate."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import sqlite3
from typing import Any, Literal, Protocol

from contracts.validation import loads, validate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError


_MAX_INTEGER = 9_007_199_254_740_991
_MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
_CORRUPT = "RUN_LIMITS_CORRUPT"


class LimitsReader(Protocol):
    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor: ...


def _positive(value: Any) -> bool:
    return type(value) is int and 0 < value <= _MAX_INTEGER


def _aware(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Time must include a timezone")


def _deadline(value: str) -> datetime:
    validate("common.schema.json", value, "Timestamp", version=2)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    _aware(parsed)
    return parsed


@dataclass(frozen=True, slots=True)
class CumulativeBudget:
    max_model_attempts: int
    max_attempts_per_step: int
    max_total_tokens: int
    max_output_tokens_per_attempt: int
    max_active_seconds: int
    deadline_seconds: int
    max_graph_steps: int

    def __post_init__(self) -> None:
        value = asdict(self)
        if not all(_positive(item) for item in value.values()):
            raise ValueError("Invalid cumulative budget")
        validate("api.schema.json", value, "BudgetLimits", version=2)


@dataclass(frozen=True, slots=True)
class RunLimits:
    """An immutable policy value, never an admission or execution capability."""

    mode: Literal["budget.v1", "loop_only.v1"]
    budget: CumulativeBudget | None
    max_loops: int | None
    deadline_at: str | None

    def __post_init__(self) -> None:
        if self.mode == "budget.v1":
            if type(self.budget) is not CumulativeBudget or self.max_loops is not None or type(self.deadline_at) is not str:
                raise ValueError("Budget mode requires its original budget and deadline")
            _deadline(self.deadline_at)
        elif self.mode == "loop_only.v1":
            if self.budget is not None or self.deadline_at is not None or not _positive(self.max_loops):
                raise ValueError("Loop-only mode requires only max_loops")
        else:
            raise ValueError("Unsupported Run limit mode")

    @property
    def deadline(self) -> datetime | None:
        return None if self.deadline_at is None else _deadline(self.deadline_at)

    def deadline_exceeded(self, now: datetime) -> bool:
        _aware(now)
        deadline = self.deadline
        return deadline is not None and now >= deadline

    def require_time(self, now: datetime) -> None:
        if self.deadline_exceeded(now):
            raise AdmissionDenied("RUN_DEADLINE_EXCEEDED")

    def invocation_deadline(self, *, now: datetime, timeout_ms: int) -> str:
        """Preserve old invocation bytes; new calls get their own technical bound."""
        _aware(now)
        if type(timeout_ms) is not int or not 0 < timeout_ms <= 3_600_000:
            raise ValueError("Invocation timeout must be in 1..3600000 milliseconds")
        self.require_time(now)
        if self.deadline_at is not None:
            return self.deadline_at
        try:
            deadline = now + timedelta(milliseconds=timeout_ms)
            return deadline.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        except OverflowError:
            raise ValueError("Invocation timeout is not representable") from None


def limits_from_configuration(configuration: Mapping[str, Any]) -> RunLimits:
    """Decode an original configuration already held by its trusted owner.

    Database callers use read_run_limits so the original hash and SQL projection
    are checked too. Missing fields never select an unlimited policy.
    """
    try:
        version = configuration["schema_version"]
        if type(version) is not int:
            raise ValueError(_CORRUPT)
        if version == 1:
            if "execution_limits" in configuration or type(configuration["budget"]) is not dict:
                raise ValueError(_CORRUPT)
            return RunLimits("budget.v1", CumulativeBudget(**configuration["budget"]),
                             None, configuration["deadline_at"])
        if version == 2:
            limits = configuration["execution_limits"]
            if ("budget" in configuration or type(limits) is not dict
                    or set(limits) != {"mode", "max_loops"} or limits["mode"] != "loop_only.v1"):
                raise ValueError(_CORRUPT)
            return RunLimits("loop_only.v1", None, limits["max_loops"], configuration["deadline_at"])
        raise ValueError(_CORRUPT)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
        raise StorageError(_CORRUPT) from error


def read_run_limits(reader: LimitsReader, run_id: str) -> RunLimits:
    """Read the frozen policy and verify its stored duplicate fields together."""
    row = reader.execute("SELECT config_snapshot,config_hash,budget_limits,deadline_at "
                         "FROM run_configurations WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        raise AdmissionDenied("RUN_CONFIGURATION_UNAVAILABLE")
    try:
        content = row["config_snapshot"]
        if type(content) is not str:
            raise ValueError(_CORRUPT)
        encoded = content.encode("utf-8")
        if not 0 < len(encoded) <= _MAX_DOCUMENT_BYTES or sha256(encoded).hexdigest() != row["config_hash"]:
            raise ValueError(_CORRUPT)
        configuration = loads(content)
        if type(configuration) is not dict or configuration.get("run_id") != run_id:
            raise ValueError(_CORRUPT)
        limits = limits_from_configuration(configuration)
        if limits.deadline_at != row["deadline_at"]:
            raise ValueError(_CORRUPT)
        if limits.budget is None:
            if row["budget_limits"] is not None:
                raise ValueError(_CORRUPT)
        else:
            original = loads(row["budget_limits"])
            if type(original) is not dict or CumulativeBudget(**original) != limits.budget:
                raise ValueError(_CORRUPT)
        return limits
    except StorageError:
        raise
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError) as error:
        raise StorageError(_CORRUPT) from error
