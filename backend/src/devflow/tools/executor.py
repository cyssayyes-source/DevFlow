"""Dispatch only a verified reservation; never infer approval from a DTO."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic
from typing import Any, Callable, Literal, Protocol

from contracts.validation import ContractError, loads
from devflow.runtime.ports.tools import AdapterResult, ArtifactRef, McpOrigin, ReservedInvocation, ToolCatalogSnapshot, ToolRef, UnknownResult

from .registry import ToolRegistry
from .validation import ArtifactReader, canonical_bytes, digest, read_artifact, validate_harness


class InvocationGate(Protocol):
    def claim(self, invocation: ReservedInvocation) -> bool:
        """Atomically verify/consume the durable reservation and local stop gate."""
        ...

    def stopped(self, invocation: ReservedInvocation) -> bool: ...


@dataclass(frozen=True)
class ExecutionControl:
    deadline: float
    stop_requested: Callable[[], bool]

    def check(self) -> None:
        if self.stop_requested():
            raise ContractError("Invocation stop requested", "TOOL_CANCELLED")
        if monotonic() >= self.deadline:
            raise ContractError("Invocation deadline exceeded", "TOOL_TIMEOUT")


class ToolHandler(Protocol):
    """Trusted handlers must drain owned work on cancellation before returning.

    CPU-bound work belongs in a supervised process. No detached tasks or threads
    may outlive this call; process handlers must retain unknown stop evidence.
    """

    async def __call__(self, invocation: ReservedInvocation, arguments: Any, control: ExecutionControl) -> AdapterResult: ...


UnknownRecorder = Callable[[ReservedInvocation, str, Any], ArtifactRef]


class ToolExecutor:
    def __init__(self, registry: ToolRegistry, reader: ArtifactReader, gate: InvocationGate,
                 record_unknown: UnknownRecorder, *, execution_mode: str, capabilities: frozenset[str]) -> None:
        self._registry = registry
        self._reader = reader
        self._gate = gate
        self._record_unknown = record_unknown
        self._mode = execution_mode
        self._capabilities = capabilities
        self._handlers: dict[tuple[str, str], ToolHandler] = {}
        self._mcp_handlers: dict[bytes, ToolHandler] = {}

    def register_handler(self, key: str, implementation_digest: str, handler: ToolHandler) -> None:
        identity = (key, implementation_digest)
        if identity in self._handlers or len(self._handlers) >= 1024 or not callable(handler):
            raise ContractError("Invalid handler registration", "TOOL_HANDLER_CONFLICT")
        self._handlers[identity] = handler

    def register_mcp_handler(self, tool: ToolRef, origin: McpOrigin, handler: ToolHandler) -> None:
        """Trusted composition binds an already verified server/tool profile.

        Registration neither connects a transport nor grants availability. MCP
        dispatch retains the exact catalog, arguments and reservation checks.
        """
        validate_harness("McpOrigin", origin)
        if self._registry.definition(tool)["origin"] != origin:
            raise ContractError("MCP handler origin mismatch", "TOOL_HANDLER_CONFLICT")
        identity = canonical_bytes(tool)
        if identity in self._mcp_handlers or len(self._mcp_handlers) >= 1024 or not callable(handler):
            raise ContractError("Invalid MCP handler registration", "TOOL_HANDLER_CONFLICT")
        self._mcp_handlers[identity] = handler

    async def execute(self, catalog: ToolCatalogSnapshot, invocation: ReservedInvocation) -> AdapterResult:
        validate_harness("ReservedInvocation", invocation)
        invocation = deepcopy(invocation)
        definition = self._registry.resolve(catalog, invocation["tool"])
        origin = definition["origin"]
        if origin["kind"] == "native":
            handler = self._handlers.get((origin["handler_key"], origin["implementation_digest"]))
        else:
            handler = self._mcp_handlers.get(canonical_bytes(invocation["tool"]))
        if handler is None or self._mode not in definition["execution_modes"] or not set(definition["required_capabilities"]) <= self._capabilities:
            raise ContractError("Tool execution capability unavailable", "EXECUTION_CAPABILITY_UNAVAILABLE")
        limits = invocation["limits"]
        limit_keys: tuple[Literal["timeout_ms", "max_argument_bytes", "max_result_bytes", "max_artifact_bytes", "max_items"], ...] = (
            "timeout_ms", "max_argument_bytes", "max_result_bytes", "max_artifact_bytes", "max_items",
        )
        if any(limits[key] > definition["limits"][key] for key in limit_keys):
            raise ContractError("Invocation exceeds tool limits", "TOOL_LIMIT_EXCEEDED")
        arguments = loads(read_artifact(self._reader, invocation["arguments_ref"], limits["max_argument_bytes"]))
        self._registry.schemas.validate(definition["input_schema"], arguments, limits["max_argument_bytes"])
        if digest(arguments, limits["max_argument_bytes"]) != invocation["arguments_hash"]:
            raise ContractError("Tool arguments changed", "TOOL_ARGUMENTS_MISMATCH")
        remaining = (datetime.fromisoformat(invocation["deadline_at"].replace("Z", "+00:00")) - datetime.now(timezone.utc)).total_seconds()
        control = ExecutionControl(monotonic() + min(remaining, limits["timeout_ms"] / 1000), lambda: self._gate.stopped(deepcopy(invocation)))
        control.check()
        # Availability is checked by runtime in the reservation transaction.
        # Revocation after that commit follows the runtime's in-flight protocol.
        if not self._gate.claim(deepcopy(invocation)):
            raise ContractError("No matching unused reservation", "TOOL_RESERVATION_REJECTED")
        control.check()
        result: AdapterResult | None = None
        try:
            # Cancel in this task and await the handler's cleanup, never abandon
            # an executor task. OS work requires its own verified stop path.
            async with asyncio.timeout(max(0, control.deadline - monotonic())):
                result = await handler(deepcopy(invocation), deepcopy(arguments), control)
            returned_after_deadline = monotonic() >= control.deadline
            validate_harness("AdapterResult", result)
            if result["call_id"] != invocation["call_id"] or result["tool"] != invocation["tool"]:
                raise ContractError("Tool result binding mismatch")
            if result["kind"] == "process_started":
                raise ContractError("Background tools are not enabled")
            read_artifact(self._reader, result["evidence_ref"], limits["max_artifact_bytes"])
            if result["kind"] == "completed":
                data = loads(read_artifact(self._reader, result["data_ref"], limits["max_result_bytes"]))
                self._registry.schemas.validate(definition["output_schema"], data, limits["max_result_bytes"])
                # Stop intent gates new work, not verified facts from cleanup.
                # A handler still cannot turn a missed deadline into success.
                if result["outcome"] == "succeeded" and returned_after_deadline:
                    raise ContractError("Invocation deadline exceeded", "TOOL_TIMEOUT")
            return deepcopy(result)
        except (Exception, asyncio.CancelledError):
            # Any failure after entering the handler may have side effects.
            # Persistence failure is allowed to propagate to runtime's fault path.
            try:
                canonical_bytes(result, min(limits["max_artifact_bytes"], 1048576))
            except ContractError:
                result = None
            evidence = self._record_unknown(deepcopy(invocation), "TOOL_RESULT_UNVERIFIED", result)
            read_artifact(self._reader, evidence, limits["max_artifact_bytes"])
            unknown: UnknownResult = {"kind": "unknown", "call_id": invocation["call_id"], "tool": invocation["tool"],
                       "evidence_ref": evidence, "reason_code": "TOOL_RESULT_UNVERIFIED"}
            validate_harness("AdapterResult", unknown)
            return unknown
