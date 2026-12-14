"""Resolve exact frozen unittest selectors to original approved process calls."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.tools import ArtifactRef as WireRef
from devflow.runtime.role_candidates import ToolCallMapping
from devflow.runtime.tools import PreparedToolCall, ReadOnlyToolGateway
from devflow.runtime.validation_records import ValidationRequest
from devflow.runtime.validation_records import _encoded
from devflow.runtime.workspace_validation import UnittestScope, WorkspaceValidationPolicies
from devflow.tools.validation import digest


def selector_arguments(scope: UnittestScope) -> dict[str, Any]:
    """A deterministic request selects a scope; it is not the executed argv."""
    return {"command": {"mode": "direct", "executable": scope.executable,
        "argv": ["-m", "unittest", "discover", "-s", scope.start_directory,
                 "-t", scope.top_level_directory, "-p", scope.pattern]},
        "cwd": ".", "timeout_seconds": scope.timeout_seconds, "max_output_bytes": scope.max_output_bytes}


def _selected_request(tx: SqliteUnitOfWork, run_id: str, arguments: dict[str, Any]) -> ValidationRequest | None:
    frozen = WorkspaceValidationPolicies._frozen(tx, run_id)
    if frozen is None:
        return None
    selected = [request for scope, request in zip(frozen.scopes, frozen.requests(), strict=True)
                if arguments == selector_arguments(scope)]
    if len(selected) > 1:
        raise AdmissionDenied("VALIDATION_SELECTOR_AMBIGUOUS")
    return selected[0] if selected else None


def verify_validation_mapping(tx: SqliteUnitOfWork, request: dict[str, Any], value: dict[str, Any],
                              call_id: str, invocation: dict[str, Any]) -> None:
    selected = _selected_request(tx, request["identity"]["run_id"], invocation["arguments"])
    options = value["options"]
    if (selected is None or _encoded(options["request"]) != _encoded(asdict(selected))
            or request["arguments"] != value["arguments"]
            or options.get("child_environment_binding") != "selected-interpreter.v1"
            or "environment_binding" not in value or request["validation_request_hash"] != digest(value)
            or options["identity"] != request["identity"] or options["call_id"] != call_id
            or options["source_ref"] != request["source_ref"]
            or options["based_input_seq"] != request["based_input_seq"]
            or options["context_revision"] != request["context_revision"]
            or request["operation"] != "execute_process" or request["tool"] != invocation["tool"]):
        raise AdmissionDenied("VALIDATION_SELECTOR_MISMATCH")


class ValidationToolCalls:
    def __init__(self, policies: WorkspaceValidationPolicies, gateway: ReadOnlyToolGateway) -> None:
        if policies.scheduler is not gateway._scheduler or policies.store is not gateway._store:
            raise ValueError("Validation requires the original Gateway and policy store")
        self.policies, self.gateway = policies, gateway

    def _request(self, tx: SqliteUnitOfWork, run_id: str,
                 invocation: dict[str, Any]) -> ValidationRequest | None:
        process = self.gateway._process
        if process is None or not process.accepts(invocation["tool"]):
            return None
        return _selected_request(tx, run_id, invocation["arguments"])

    def prepare(self, identity: GraphIdentity, mapping: ToolCallMapping,
                source_ref: WireRef) -> PreparedToolCall | None:
        with self.policies.database.transaction() as tx:
            request = self._request(tx, identity.run_id, mapping.invocation)
        if request is None:
            return None
        return self.gateway.prepare_validation(identity, mapping.call_id, mapping.invocation["tool"], request,
            based_input_seq=mapping.source.basis.applied_input_seq,
            context_revision=mapping.source.basis.context_revision, source_ref=source_ref, bind_child_environment=True)

    async def prepare_async(self, identity: GraphIdentity, mapping: ToolCallMapping,
                            source_ref: WireRef) -> PreparedToolCall | None:
        with self.policies.database.transaction() as tx:
            request = self._request(tx, identity.run_id, mapping.invocation)
        if request is None:
            return None
        return await self.gateway.prepare_validation_async(identity, mapping.call_id, mapping.invocation["tool"], request,
            based_input_seq=mapping.source.basis.applied_input_seq,
            context_revision=mapping.source.basis.context_revision, source_ref=source_ref)

    def verify(self, tx: SqliteUnitOfWork, doc: dict[str, Any], mapping: ToolCallMapping) -> bool:
        """DB-only original mapping check; the Gateway already sealed this document."""
        request = doc["request"]
        if "validation_request_hash" not in request:
            return False
        prepared = doc.get("validation_request")
        process = self.gateway._process
        if process is None or not process.accepts(mapping.invocation["tool"]) or type(prepared) is not dict:
            raise AdmissionDenied("VALIDATION_SELECTOR_MISMATCH")
        verify_validation_mapping(tx, request, prepared["document"], mapping.call_id, mapping.invocation)
        return True
