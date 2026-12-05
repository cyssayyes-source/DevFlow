"""Plain source facts for a formal result quoted by another Run.

Runtime supplies terminal status, formal result ownership and the current source
projection. Constructing this value does not establish any of those facts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .context import SourceVersion


@dataclass(frozen=True, slots=True)
class HistoricalRunResult:
    source_run_id: str
    source_run_status: Literal["succeeded", "failed", "cancelled"]
    formal_result_message_id: str
    message_id: str
    message_version: int
    message_sha256: str
    session_id: str
    workspace_id: str
    source: SourceVersion
    content: str
    message_status: Literal["final"] = "final"
    usage_class: Literal["run_result"] = "run_result"
