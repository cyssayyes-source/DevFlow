"""Run execution identity and persistence shapes shared by application ports."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol


class RunRow(Protocol):
    def keys(self) -> Iterable[str]: ...

    def __getitem__(self, key: str) -> Any: ...


@dataclass(frozen=True)
class GraphIdentity:
    run_id: str
    graph_thread_id: str
    execution_epoch: int
    graph_version: str
    state_schema_version: int

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, str) or not value.strip() or len(value) > 256
            for value in (self.run_id, self.graph_thread_id, self.graph_version)
        ):
            raise ValueError("Graph identity is incomplete")
        if type(self.execution_epoch) is not int or self.execution_epoch < 1:
            raise ValueError("Invalid execution epoch")
        if type(self.state_schema_version) is not int or self.state_schema_version < 1:
            raise ValueError("Invalid graph state version")
