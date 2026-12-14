"""Candidate graph port v1; business admission and termination belong to runtime.

These value objects contain no framework types. A must review and publish this
new boundary before bootstrap wires it into a production RunManager.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping
from typing import Literal, Protocol


@dataclass(frozen=True)
class GraphIdentity:
    run_id: str
    graph_thread_id: str
    execution_epoch: int
    graph_version: str
    state_schema_version: int

    def __post_init__(self) -> None:
        if any(not isinstance(value, str) or not value.strip() or len(value) > 256 for value in (self.run_id, self.graph_thread_id, self.graph_version)):
            raise ValueError("Graph identity is incomplete")
        if type(self.execution_epoch) is not int or self.execution_epoch < 1:
            raise ValueError("Invalid execution epoch")
        if type(self.state_schema_version) is not int or self.state_schema_version < 1:
            raise ValueError("Invalid graph state version")


@dataclass(frozen=True)
class WaitBinding:
    kind: Literal["approval", "question"]
    wait_id: str
    revision: int

    def __post_init__(self) -> None:
        if self.kind not in ("approval", "question") or not isinstance(self.wait_id, str) or not self.wait_id.strip() or len(self.wait_id) > 256:
            raise ValueError("Invalid wait binding")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("Invalid wait revision")


@dataclass(frozen=True)
class WaitPosition:
    binding: WaitBinding
    interrupt_id: str
    checkpoint_id: str
    checkpoint_namespace: str
    task_id: str


@dataclass(frozen=True)
class TaskPosition:
    task_id: str
    node: str
    checkpoint_namespace: str
    checkpoint_id: str


@dataclass(frozen=True)
class GraphPosition:
    identity: GraphIdentity
    checkpoint_id: str
    next_nodes: tuple[str, ...]
    tasks: tuple[TaskPosition, ...]
    waits: tuple[WaitPosition, ...]
    kind: Literal["boundary", "human_wait", "completion_candidate"]


@dataclass(frozen=True)
class ResumeIntent:
    intent_id: str
    target: WaitPosition
    kind: Literal["decision", "answer", "refresh", "withdraw"]
    payload_ref: str

    def __post_init__(self) -> None:
        allowed = {"decision", "refresh", "withdraw"} if self.target.binding.kind == "approval" else {"answer", "withdraw"}
        if not self.intent_id or not self.payload_ref or self.kind not in allowed:
            raise ValueError("Resume intent does not match wait kind")


@dataclass(frozen=True)
class InputBatch:
    batch_id: str
    execution_epoch: int
    expected_applied_input_seq: int
    from_seq: int
    to_seq: int
    previous_context_revision: int
    context_revision: int
    input_ids: tuple[str, ...]
    input_ids_hash: str
    inputs_ref: str


@dataclass(frozen=True)
class AppliedInputs:
    batch: InputBatch
    position: GraphPosition
    checkpoint_saved: bool = True


@dataclass(frozen=True)
class DrainEvidence:
    identity: GraphIdentity
    driver_stopped: bool
    writers_stopped: bool
    pending_writes: int
    write_failures: int
    checkpoint_id: str | None


@dataclass(frozen=True)
class WaitEvidence:
    binding: WaitBinding
    status: Literal["entered", "not_entered", "consumed", "unverified"]
    position: GraphPosition | None
    target: WaitPosition | None = None
    intent_id: str | None = None


class GraphPort(Protocol):
    async def start(self, initial: Mapping[str, object]) -> GraphPosition: ...

    async def inspect(self) -> GraphPosition: ...

    async def advance(self, expected: GraphPosition, *, continuation_id: str | None = None) -> GraphPosition: ...

    async def resume(self, expected: GraphPosition, intent: ResumeIntent) -> GraphPosition: ...

    async def apply_inputs(self, expected: GraphPosition, batch: InputBatch) -> AppliedInputs: ...

    async def inspect_wait(self, binding: WaitBinding) -> WaitEvidence: ...

    async def stop_and_drain(self, *, timeout: float) -> DrainEvidence: ...
