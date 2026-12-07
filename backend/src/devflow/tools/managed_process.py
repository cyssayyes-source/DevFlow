"""Candidate managed-resource consumer; runtime owns the ledger and authorization."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast

from contracts.execution_v2 import validate_execution_fact
from contracts.validation import ContractError, loads
from devflow.runtime.ports.tools import ArtifactRef, ManagedProcessRef, ReservedInvocation, ToolRef

from .executor import ExecutionControl
from .native_types import NativeObservation
from .validation import ArtifactReader, canonical_bytes, digest, read_artifact, validate_harness


Operation = Literal["query", "terminate"]


@dataclass(frozen=True)
class ManagedLogLine:
    stream: Literal["stdout", "stderr"]
    sequence: int
    text: str


@dataclass(frozen=True)
class ManagedProcessFacts:
    """References must already be saved and belong to this original resource/call."""

    process: ManagedProcessRef
    evidence_ref: ArtifactRef
    observation_ref: ArtifactRef
    logs: tuple[ManagedLogLine, ...] = ()
    next_cursor: str | None = None
    truncated: bool = False


class ManagedProcessLedger(Protocol):
    """A-owned ordinary port; each method rechecks original reservation and scope.

    Resolution never accepts a PID. Authorization must distinguish query from
    terminate, including log read scope. Query validates cursor/resource binding
    and rate/byte/item limits. Terminate retains C's original identity/Job and
    drains owned cleanup before returning; cancellation cannot abandon cleanup.
    Methods check resource/run/workspace/epoch, current policy and graph gate
    atomically with their relevant ledger operation. No default implementation
    or local resource registry is provided by the tool.
    """

    async def resolve(self, invocation: ReservedInvocation, resource_id: str,
                      control: ExecutionControl) -> ManagedProcessRef: ...

    async def authorize(self, invocation: ReservedInvocation, process: ManagedProcessRef,
                        operation: Operation, control: ExecutionControl) -> bool: ...

    async def query(self, invocation: ReservedInvocation, process: ManagedProcessRef, *,
                    cursor: str | None, max_entries: int, max_output_bytes: int,
                    control: ExecutionControl) -> ManagedProcessFacts: ...

    async def terminate(self, invocation: ReservedInvocation, process: ManagedProcessRef,
                        control: ExecutionControl) -> ManagedProcessFacts: ...


@dataclass(frozen=True)
class ManagedProcessObservation:
    kind: Literal["observed", "unknown"]
    observation: NativeObservation
    reason_code: str | None


def manage_process_input_schema() -> dict[str, Any]:
    return {"$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://schemas.devflow.invalid/managed-process/v1/input",
        "type": "object", "additionalProperties": False, "required": ["operation", "resource_id"],
        "properties": {
            "operation": {"type": "string", "maxLength": 9, "enum": ["query", "terminate"]},
            "resource_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "cursor": {"type": "string", "minLength": 1, "maxLength": 2048},
            "max_entries": {"type": "integer", "minimum": 1, "maximum": 1000},
            "max_output_bytes": {"type": "integer", "minimum": 1, "maximum": 65536}}}


def validate_manage_process_arguments(arguments: dict[str, Any]) -> Operation:
    from jsonschema import Draft202012Validator

    canonical_bytes(arguments, 16384)
    if next(Draft202012Validator(manage_process_input_schema()).iter_errors(arguments), None) is not None:
        raise ContractError("Invalid managed process arguments", "TOOL_SCHEMA_VALIDATION_FAILED")
    operation: Operation = arguments["operation"]
    if (operation == "query" and not {"max_entries", "max_output_bytes"} <= set(arguments)
            or operation == "terminate" and set(arguments) != {"operation", "resource_id"}
            or any(type(arguments[key]) is not int for key in ("max_entries", "max_output_bytes") if key in arguments)):
        raise ContractError("Query bounds and terminate fields must be explicit", "TOOL_SCHEMA_VALIDATION_FAILED")
    return operation


def manage_process_output_schema() -> dict[str, Any]:
    identifier = {"type": "string", "minLength": 1, "maxLength": 128}
    reference = {"type": "object", "additionalProperties": False,
        "required": ["artifact_id", "sha256", "size_bytes", "classification"], "properties": {
            "artifact_id": identifier, "sha256": {"type": "string", "minLength": 64, "maxLength": 64},
            "size_bytes": {"type": "integer", "minimum": 0, "maximum": 67108864},
            "classification": {"type": "string", "maxLength": 14, "const": "restricted_raw"}}}
    process = {"type": "object", "additionalProperties": False,
        "required": ["resource_id", "run_id", "workspace_id", "execution_epoch", "launch_call_id", "backend_id", "identity_ref"],
        "properties": {"resource_id": identifier, "run_id": identifier, "workspace_id": identifier,
            "execution_epoch": {"type": "integer", "minimum": 1, "maximum": 9007199254740991},
            "launch_call_id": identifier, "backend_id": identifier, "identity_ref": reference}}
    line = {"type": "object", "additionalProperties": False, "required": ["stream", "sequence", "text"],
        "properties": {"stream": {"type": "string", "maxLength": 6, "enum": ["stdout", "stderr"]},
            "sequence": {"type": "integer", "minimum": 0, "maximum": 9007199254740991},
            "text": {"type": "string", "maxLength": 8192}}}
    data = {"type": ["object", "null"], "additionalProperties": False,
        "required": ["operation", "process", "state", "stopped_verified", "exit_code", "logs", "next_cursor", "observation_ref"],
        "properties": {"operation": {"type": "string", "maxLength": 9, "enum": ["query", "terminate"]},
            "process": process, "state": {"type": "string", "maxLength": 7, "enum": ["running", "stopped", "unknown"]},
            "stopped_verified": {"type": "boolean"}, "exit_code": {"type": ["integer", "null"]},
            "logs": {"type": "array", "maxItems": 1000, "items": line},
            "next_cursor": {"type": ["string", "null"], "minLength": 1, "maxLength": 2048},
            "observation_ref": reference}}
    return {"$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://schemas.devflow.invalid/managed-process/v1/output", "type": "object",
        "additionalProperties": False, "required": ["data", "error_code"],
        "properties": {"data": data, "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}}}


class ManageProcessTool:
    """Only called from a trusted Executor handler after Gateway reservation.

    Schema/fixture checks cannot prove the injected runtime ledger or graph gates.
    This component grants no background or standalone resource execution ability.
    """

    def __init__(self, ledger: ManagedProcessLedger, reader: ArtifactReader, *, tool: ToolRef) -> None:
        validate_harness("ToolRef", tool)
        self._ledger, self._reader, self._tool = ledger, reader, deepcopy(tool)

    @staticmethod
    def _scope(invocation: ReservedInvocation, process: ManagedProcessRef, resource_id: str) -> None:
        validate_harness("ManagedProcessRef", process)
        if (process["resource_id"] != resource_id or process["run_id"] != invocation["run_id"]
                or process["workspace_id"] != invocation["workspace_id"]
                or process["execution_epoch"] != invocation["execution_epoch"]
                or process["identity_ref"]["classification"] != "restricted_raw"):
            raise ContractError("Managed resource scope mismatch", "MANAGED_PROCESS_SCOPE_MISMATCH")

    def _identity(self, process: ManagedProcessRef, maximum: int) -> dict[str, Any]:
        identity = cast(dict[str, Any], loads(read_artifact(self._reader, process["identity_ref"], min(maximum, 65536))))
        validate_execution_fact("ProcessIdentity", identity)
        if (identity["backend_id"] != process["backend_id"] or identity["run_id"] != process["run_id"]
                or identity["workspace_id"] != process["workspace_id"]
                or identity["run_epoch"] != process["execution_epoch"]
                or identity["call_id"] != process["launch_call_id"]):
            raise ContractError("Managed resource launch identity differs", "MANAGED_PROCESS_IDENTITY_MISMATCH")
        return identity

    def _facts(self, invocation: ReservedInvocation, process: ManagedProcessRef,
               operation: Operation, facts: ManagedProcessFacts,
               arguments: dict[str, Any], identity: dict[str, Any]) -> ManagedProcessObservation:
        if type(facts) is not ManagedProcessFacts or facts.process != process:
            raise ContractError("Managed resource result differs", "MANAGED_PROCESS_IDENTITY_MISMATCH")
        self._scope(invocation, facts.process, arguments["resource_id"])
        maximum = invocation["limits"]["max_artifact_bytes"]
        for reference in (facts.evidence_ref, facts.observation_ref):
            if reference.get("classification") != "restricted_raw":
                raise ContractError("Resource evidence must be restricted", "MANAGED_PROCESS_EVIDENCE_INVALID")
            read_artifact(self._reader, reference, maximum)
        observed = loads(read_artifact(self._reader, facts.observation_ref, min(maximum, 65536)))
        validate_execution_fact("ProcessObservation", observed)
        if observed["identity"] != identity:
            raise ContractError("Managed resource result swaps launch identity", "MANAGED_PROCESS_IDENTITY_MISMATCH")
        if (type(facts.logs) is not tuple or type(facts.truncated) is not bool
                or facts.next_cursor is not None and (type(facts.next_cursor) is not str
                    or not 1 <= len(facts.next_cursor) <= 2048)):
            raise ContractError("Invalid resource log envelope", "MANAGED_PROCESS_EVIDENCE_INVALID")
        if operation == "terminate" and (facts.logs or facts.next_cursor is not None):
            raise ContractError("Terminate cannot read logs", "MANAGED_PROCESS_EVIDENCE_INVALID")
        if len(facts.logs) > arguments.get("max_entries", 0):
            raise ContractError("Resource log item bound exceeded", "TOOL_LIMIT_EXCEEDED")
        logs: list[dict[str, Any]] = []
        size, previous = 0, -1
        for entry in facts.logs:
            if (type(entry) is not ManagedLogLine or entry.stream not in {"stdout", "stderr"}
                    or type(entry.sequence) is not int or not previous < entry.sequence <= 9007199254740991
                    or type(entry.text) is not str or len(entry.text) > 8192):
                raise ContractError("Invalid bounded log record", "MANAGED_PROCESS_EVIDENCE_INVALID")
            size += len(entry.text.encode("utf-8"))
            previous = entry.sequence
            logs.append({"stream": entry.stream, "sequence": entry.sequence, "text": entry.text})
        if size > arguments.get("max_output_bytes", 0):
            raise ContractError("Resource log byte bound exceeded", "TOOL_LIMIT_EXCEEDED")
        stopped = (observed["state"] == "stopped" and observed["tree_stopped"] is True
            and observed["writers_drained"] is True and observed["active_processes"] == 0
            and observed["exit_code"] is not None)
        unknown = observed["state"] == "unknown" or observed["state"] == "stopped" and not stopped
        if observed["state"] == "running" and (observed["tree_stopped"] is True
                or observed["exit_code"] is not None or observed["active_processes"] in (None, 0)):
            unknown = True
        if operation == "terminate" and not stopped:
            unknown = True
        data = {"operation": operation, "process": deepcopy(process), "state": observed["state"],
            "stopped_verified": stopped, "exit_code": observed["exit_code"], "logs": logs,
            "next_cursor": facts.next_cursor, "observation_ref": deepcopy(facts.observation_ref)}
        canonical_bytes(data, invocation["limits"]["max_result_bytes"])
        native = NativeObservation(data, {"evidence_ref": deepcopy(facts.evidence_ref),
            "identity_ref": deepcopy(process["identity_ref"]), "operation": operation}, facts.truncated)
        return ManagedProcessObservation("unknown" if unknown else "observed", native,
            "EXECUTION_STOP_UNVERIFIED" if unknown else None)

    async def observe(self, invocation: ReservedInvocation, arguments: dict[str, Any],
                      control: ExecutionControl) -> ManagedProcessObservation:
        validate_harness("ReservedInvocation", invocation)
        invocation, arguments = deepcopy(invocation), deepcopy(arguments)
        operation = validate_manage_process_arguments(arguments)
        if invocation["tool"] != self._tool:
            raise ContractError("Managed tool binding differs", "UNKNOWN_TOOL_VERSION")
        if (digest(arguments, invocation["limits"]["max_argument_bytes"]) != invocation["arguments_hash"]
                or loads(read_artifact(self._reader, invocation["arguments_ref"],
                    invocation["limits"]["max_argument_bytes"])) != arguments):
            raise ContractError("Managed process arguments changed", "TOOL_ARGUMENTS_MISMATCH")
        if (arguments.get("max_entries", 0) > invocation["limits"]["max_items"]
                or arguments.get("max_output_bytes", 0) > invocation["limits"]["max_result_bytes"]):
            raise ContractError("Resource query exceeds invocation bounds", "TOOL_LIMIT_EXCEEDED")
        control.check()
        process = await self._ledger.resolve(deepcopy(invocation), arguments["resource_id"], control)
        process = deepcopy(process)
        self._scope(invocation, process, arguments["resource_id"])
        control.check()
        if await self._ledger.authorize(deepcopy(invocation), deepcopy(process), operation, control) is not True:
            raise ContractError("Managed operation is not authorized", "MANAGED_PROCESS_ACCESS_DENIED")
        control.check()
        identity = self._identity(process, invocation["limits"]["max_artifact_bytes"])
        control.check()
        if operation == "query":
            facts = await self._ledger.query(deepcopy(invocation), deepcopy(process),
                cursor=arguments.get("cursor"), max_entries=arguments["max_entries"],
                max_output_bytes=arguments["max_output_bytes"], control=control)
        else:
            facts = await self._ledger.terminate(deepcopy(invocation), deepcopy(process), control)
        # Verified cleanup facts remain relevant after a stop request. Runtime
        # commits these original facts or unknown; it must not replay terminate.
        return self._facts(invocation, process, operation, deepcopy(facts), arguments, identity)
