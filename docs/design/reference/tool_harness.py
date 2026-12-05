"""Proposed tool harness ports and values, not a runtime or wire contract.

Artifacts contain bounded, validated JSON documents. Concrete adapters and
services are injected outside graph state; no tool code is executed here.
"""

from __future__ import annotations

from typing import Literal, Protocol, TypedDict

from .graph_state import ArtifactRef, ToolCatalogSnapshot, ToolIdentity, ToolRef


class SchemaRef(TypedDict):
    schema_id: str
    sha256: str
    document_ref: ArtifactRef


class ToolLimits(TypedDict):
    timeout_ms: int
    max_argument_bytes: int
    max_result_bytes: int
    max_artifact_bytes: int
    max_items: int


class NativeOrigin(TypedDict):
    kind: Literal["native"]
    handler_key: str
    implementation_digest: str


class McpOrigin(TypedDict):
    kind: Literal["mcp"]
    server_id: str
    remote_tool_name: str
    server_profile_digest: str


ToolOrigin = NativeOrigin | McpOrigin


class ToolCatalogManifest(TypedDict):
    catalog_id: str
    version: int
    tools: list[ToolRef]


class ToolDefinition(ToolIdentity):
    origin: ToolOrigin
    description_ref: ArtifactRef
    input_schema: SchemaRef
    output_schema: SchemaRef
    required_capabilities: list[str]
    effect_profile_ref: ArtifactRef
    permission_profile_ref: ArtifactRef
    recovery_class: Literal["read_only", "verifiable_write", "non_replayable"]
    verifier_profile_ref: ArtifactRef | None
    execution_modes: list[Literal["controlled_local", "isolated_container"]]
    cancellation: Literal["cooperative", "process_tree", "remote_best_effort", "unsupported"]
    limits: ToolLimits


class ToolExposure(TypedDict):
    provider_name: str
    tool: ToolRef
    provider_schema_ref: ArtifactRef


class ModelToolExposure(TypedDict):
    catalog: ToolCatalogSnapshot
    role: Literal["planner", "actor", "evaluator", "reporter", "compactor"]
    profile_digest: str
    entries: list[ToolExposure]


class ToolAvailability(TypedDict):
    tool: ToolRef
    status: Literal["enabled", "disabled", "revoked", "unavailable"]
    revision: int
    evidence_ref: ArtifactRef


class ReservedInvocation(TypedDict):
    run_id: str
    workspace_id: str
    execution_epoch: int
    call_id: str
    tool: ToolRef
    arguments_ref: ArtifactRef
    arguments_hash: str
    execution_policy_digest: str
    execution_workspace_ref: ArtifactRef
    reservation_ref: ArtifactRef
    deadline_at: str
    limits: ToolLimits


class ManagedProcessRef(TypedDict):
    resource_id: str
    run_id: str
    workspace_id: str
    execution_epoch: int
    launch_call_id: str
    backend_id: str
    identity_ref: ArtifactRef


class ResultIdentity(TypedDict):
    call_id: str
    tool: ToolRef
    evidence_ref: ArtifactRef


class CompletedResult(ResultIdentity):
    kind: Literal["completed"]
    outcome: Literal["succeeded", "failed", "cancelled"]
    data_ref: ArtifactRef
    error_code: str | None
    truncated: bool


class ProcessStartedResult(ResultIdentity):
    kind: Literal["process_started"]
    process: ManagedProcessRef
    output_cursor_ref: ArtifactRef


class UnknownResult(ResultIdentity):
    kind: Literal["unknown"]
    reason_code: str


AdapterResult = CompletedResult | ProcessStartedResult | UnknownResult


class HookView(TypedDict):
    run_id: str
    call_id: str
    tool: ToolRef
    arguments_projection_ref: ArtifactRef
    execution_policy_digest: str


class HookContinue(TypedDict):
    kind: Literal["continue"]


class HookVeto(TypedDict):
    kind: Literal["veto"]
    reason_code: str
    evidence_ref: ArtifactRef


HookDecision = HookContinue | HookVeto


class ToolTrace(TypedDict):
    event_id: str
    trace_id: str
    span_id: str
    run_id: str
    call_id: str
    tool: ToolRef
    catalog_digest: str
    stage: Literal["validated", "denied", "waiting", "reserved", "started", "finished", "unknown"]
    occurred_at: str
    duration_ms: int | None
    projection_ref: ArtifactRef


class ToolRegistryPort(Protocol):
    def register(self, definition: ToolDefinition) -> ToolRef: ...

    def set_enabled(
        self, tool: ToolRef, enabled: bool, expected_revision: int, command_ref: ArtifactRef,
    ) -> ToolAvailability: ...

    def snapshot(self, tools: list[ToolRef]) -> ToolCatalogSnapshot: ...

    def resolve(self, catalog: ToolCatalogSnapshot, tool: ToolRef) -> ToolDefinition: ...

    def availability(self, tool: ToolRef) -> ToolAvailability: ...


class ToolExecutorPort(Protocol):
    async def execute(self, invocation: ReservedInvocation) -> AdapterResult: ...


class ToolHookPort(Protocol):
    async def before_call(self, view: HookView) -> HookDecision: ...

    async def after_call(self, view: HookView, result_projection_ref: ArtifactRef) -> None: ...


class ToolTraceSinkPort(Protocol):
    def offer(self, event: ToolTrace) -> bool: ...
