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
