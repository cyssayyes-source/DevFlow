"""Internal checkpoint facts valid only while their originating hold is active."""

from dataclasses import dataclass
from contextlib import AbstractAsyncContextManager
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class CheckpointAbsence:
    store_instance_id: str
    graph_thread_id: str
    inspection_id: str
    checkpoint_rows: Literal[0] = 0
    write_rows: Literal[0] = 0


class CheckpointAbsencePort(Protocol):
    @property
    def store_instance_id(self) -> str: ...

    @property
    def store_path(self) -> str: ...

    def hold_absent_thread(self, thread_id: str) -> AbstractAsyncContextManager[CheckpointAbsence]: ...
