"""Local graph store identity, separate from frozen graph and retirement DTOs."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class CheckpointStoreBinding:
    store_path: str
    store_instance_id: str


@runtime_checkable
class CheckpointBoundGraph(Protocol):
    def checkpoint_store_binding(self) -> CheckpointStoreBinding:
        """Identify the original live saver; this does not prove it is idle."""
        ...
