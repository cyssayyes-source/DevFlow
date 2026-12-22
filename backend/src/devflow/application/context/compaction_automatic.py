"""Frozen automatic selection bounds for complete formal-history groups."""

from dataclasses import dataclass, field
from typing import Any


COMPACTION_POLICY_ID = "formal-history-auto.v1"


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    trigger_percent: int = 80
    retain_recent_groups: int = 4
    policy_id: str = field(default=COMPACTION_POLICY_ID, init=False)

    def __post_init__(self) -> None:
        if (
            type(self.trigger_percent) is not int
            or not 1 <= self.trigger_percent <= 100
            or type(self.retain_recent_groups) is not int
            or not 0 <= self.retain_recent_groups <= 128
        ):
            raise ValueError("COMPACTION_POLICY_INVALID")

    def document(self) -> dict[str, str | int]:
        return {
            "policy_id": COMPACTION_POLICY_ID,
            "trigger_percent": self.trigger_percent,
            "retain_recent_groups": self.retain_recent_groups,
        }

    @classmethod
    def from_document(cls, value: object) -> "CompactionPolicy":
        if (
            type(value) is not dict
            or set(value) != {"policy_id", "trigger_percent", "retain_recent_groups"}
            or value["policy_id"] != COMPACTION_POLICY_ID
        ):
            raise ValueError("COMPACTION_POLICY_INVALID")
        return cls(trigger_percent=value["trigger_percent"], retain_recent_groups=value["retain_recent_groups"])


def select_formal_units(manifest: dict[str, Any], sizes: dict[str, int], policy: CompactionPolicy) -> tuple[str, ...]:
    """A deterministic heuristic; publication still verifies every whole source."""
    capacity = manifest["capacity"]
    available = min(
        capacity["input_limit_tokens"],
        capacity["context_tokens"] - capacity["max_output_tokens"] - capacity["margin_tokens"],
    )
    if manifest["measurement"]["input_tokens"] * 100 < available * policy.trigger_percent:
        return ()
    units = manifest["units"]
    eligible = [unit["unit_id"] for unit in units if unit["unit_id"] in sizes]
    allowed = set(
        eligible[: len(eligible) - policy.retain_recent_groups] if len(eligible) > policy.retain_recent_groups else ()
    )
    selected: list[str] = []
    total = 0
    for unit in units:
        identifier = unit["unit_id"]
        if identifier not in allowed:
            if selected:
                break
            continue
        size = sizes[identifier]
        if len(selected) == 128 or size <= 0 or total + size > 512 * 1024:
            break
        selected.append(identifier)
        total += size
    return tuple(selected)


@dataclass(frozen=True, slots=True)
class TurnWindow:
    groups: tuple[tuple[str, ...], ...]
    pressure_tokens: int
    target_tokens: int


def turn_windows(manifest: dict[str, Any], policy: CompactionPolicy, tokens_per_byte: int) -> tuple[TurnWindow, ...]:
    """Consider pressure before capacity trimming, but only replace authorized complete turns."""
    units = manifest["units"]
    actual = {unit["source_ids"][0]: unit for unit in units
              if unit["selected"] and not unit["mandatory"] and len(unit["source_ids"]) == 1}
    groups = manifest["selection"]
    pressure = manifest["measurement"]["input_tokens"]
    sent = {sid for unit in units if unit["selected"] for sid in unit["source_ids"]}
    pressure += sum(group["size_bytes"] * tokens_per_byte for group in groups
                    if group["reason"] != "duplicate_read" and sent.isdisjoint(group["source_ids"]))
    budget = manifest["input_budget_tokens"]
    if pressure * 100 < budget * policy.trigger_percent:
        return ()
    history = [group for group in groups if group["kind"] == "history"]
    eligible = history[:max(0, len(history) - policy.retain_recent_groups)]
    windows: list[TurnWindow] = []
    span: list[tuple[str, ...]] = []
    previous = -1
    last_source = -1
    total = 0
    target = budget * 60 // 100
    for group in eligible:
        ids = group["source_ids"]
        if len(ids) < 2 or group["size_bytes"] <= 0 or any(sid not in actual for sid in ids):
            continue
        rows = [actual[sid] for sid in ids]
        start = rows[0]["ordinal"]
        if [row["ordinal"] for row in rows] != list(range(start, start + len(ids))):
            continue
        # Optional groups omitted before acquisition have no unit in the
        # assembly. Also check frozen source ordinals to avoid bridging a gap.
        source_start = group["ordinal"] - len(ids) + 1
        if span and (previous + 1 != start or last_source + 1 != source_start
                     or total + group["size_bytes"] > 512 * 1024):
            windows.append(TurnWindow(tuple(span), pressure, target))
            span, total = [], 0
        if group["size_bytes"] > 512 * 1024:
            continue
        span.append(tuple(row["unit_id"] for row in rows))
        total += group["size_bytes"]
        previous = rows[-1]["ordinal"]
        last_source = group["ordinal"]
        if pressure - total * tokens_per_byte <= target:
            windows.append(TurnWindow(tuple(span), pressure, target))
            span, total = [], 0
    if span:
        windows.append(TurnWindow(tuple(span), pressure, target))
    return tuple(windows)


def generation_reason(*, saved: int, input_tokens: int, output_limit: int,
                      reuse_count: int, continuity_at_risk: bool) -> str | None:
    """Conservative token equivalents, with a retry reserve. No forecast means no cost claim."""
    if saved <= 0:
        return None
    if reuse_count > 0 and saved * reuse_count * 4 >= 5 * (input_tokens + output_limit * 4):
        return "projected_savings"
    return "continuity" if continuity_at_risk else None
