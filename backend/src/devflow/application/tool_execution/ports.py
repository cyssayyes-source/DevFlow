"""C-owned execution boundary; G0 candidate, not a published wire contract."""

from dataclasses import dataclass
from typing import Any, Callable, Literal, Protocol

from devflow.agent.ports import WaitRequest
from devflow.application.runs.graph import GraphIdentity
from devflow.application.common.artifacts import ArtifactRecord
from devflow.application.tool_execution.prepare import PreparedToolCall
from devflow.application.tool_execution.settle import ToolCallResult
from devflow.tools.types import ToolRef


@dataclass(frozen=True)
class ExecutionCapabilities:
    backend_id: str
    execution_mode: str
    supported: tuple[str, ...]
    unsupported: tuple[str, ...]
    environment_digest: str


@dataclass(frozen=True)
class ExecutionWorkspace:
    execution_workspace_ref: str
    run_id: str
    workspace_id: str
    run_epoch: int
    root: str
    root_identity: tuple[int, int]
    execution_policy_digest: str
    environment_digest: str


@dataclass(frozen=True)
class ExecutionSpec:
    run_id: str
    workspace_id: str
    run_epoch: int
    call_id: str
    reservation_id: str
    execution_workspace_ref: str
    execution_policy_digest: str
    argv: tuple[str, ...]
    cwd: str = "."
    timeout_seconds: float = 30
    max_output_bytes: int = 1048576
    environment_profile_ref: str = "minimal.v1"


@dataclass(frozen=True)
class ExecutionReservation:
    run_id: str
    workspace_id: str
    run_epoch: int
    call_id: str
    reservation_id: str
    execution_policy_digest: str
    spec_digest: str


@dataclass(frozen=True)
class ProcessIdentity:
    backend_id: str
    execution_workspace_ref: str
    run_id: str
    workspace_id: str
    run_epoch: int
    call_id: str
    reservation_id: str
    pid: int
    creation_time_100ns: int
    job_id: str


@dataclass(frozen=True)
class ProcessObservation:
    identity: ProcessIdentity
    state: Literal["running", "stopped", "unknown"]
    tree_stopped: bool
    writers_drained: bool
    exit_code: int | None
    stop_reason: str | None
    active_processes: int | None


@dataclass(frozen=True)
class ExecutionOutput:
    observation: ProcessObservation
    stdout: bytes
    stderr: bytes
    truncated: bool


@dataclass(frozen=True)
class GitCommand:
    argv: tuple[str, ...]
    cwd: str
    environment_profile: str
    max_output_bytes: int
    timeout_seconds: int


@dataclass(frozen=True)
class GitCommandResult:
    stdout: bytes
    stderr: bytes
    exit_code: int | None
    tree_stopped: bool
    writers_drained: bool
    truncated: bool = False


@dataclass(frozen=True)
class GitObservation:
    observation: str
    profile_version: int
    git_version: str
    output: str
    head: str | None
    truncated: bool
    index_before_sha256: str | None
    index_after_sha256: str | None


class GitObserverPort(Protocol):
    """Read-only Git observation capability supplied by infrastructure."""

    workspace: Any

    def observe(
        self, observation: str, paths: tuple[str, ...] = (), *,
        max_output_bytes: int = 1048576,
    ) -> GitObservation: ...


class ExecutionError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


ReservationVerifier = Callable[[ExecutionReservation], bool]


class ExecutionBackend(Protocol):
    def capabilities(self) -> ExecutionCapabilities: ...

    def prepare(
        self, *, run_id: str, workspace_id: str, run_epoch: int, root: str,
        execution_policy_digest: str, required_capabilities: tuple[str, ...] = (),
        execution_mode: str = "controlled_local",
    ) -> ExecutionWorkspace: ...

    def start(self, spec: ExecutionSpec, reservation: ExecutionReservation) -> ProcessIdentity: ...

    def stop_reservation(self, reservation_id: str) -> ProcessObservation | None: ...

    def stop(self, identity: ProcessIdentity) -> ProcessObservation: ...

    def inspect(self, identity: ProcessIdentity) -> ProcessObservation: ...

    def collect(self, identity: ProcessIdentity) -> ExecutionOutput: ...

    def dispose(self, execution_workspace_ref: str) -> None: ...

    def close(self) -> None: ...


ExecutionBackendFactory = Callable[[ReservationVerifier], ExecutionBackend]


class ToolExecutionGateway(Protocol):
    def verifies_calls_with(self, verifier: Callable[..., Any]) -> bool: ...
    def result(self, identity: GraphIdentity, call_id: str) -> ToolCallResult | None: ...
    def prepare(self, identity: GraphIdentity, call_id: str, tool: ToolRef, arguments: dict[str, Any], *,
               source_ref: Any, based_input_seq: int, context_revision: int) -> PreparedToolCall: ...
    def plan(self, prepared: PreparedToolCall) -> ArtifactRecord: ...
    def document(self, prepared: PreparedToolCall) -> dict[str, Any]: ...
    async def execute(self, prepared: PreparedToolCall) -> ToolCallResult: ...
    def release_unstarted_process(self, identity: GraphIdentity, call_id: str) -> None: ...
    def observation_binding(self, tool: ToolRef) -> Any: ...
    def stage_process_approval(
        self, human: Any, display: Any, identity: GraphIdentity, call_id: str, *, request_id: str,
    ) -> WaitRequest: ...
