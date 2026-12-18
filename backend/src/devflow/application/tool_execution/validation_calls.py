"""Prepare and verify frozen validation calls through application ports."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from hashlib import sha256
from typing import Any, Protocol, cast

from devflow.application.runs.graph import GraphIdentity
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.serialization import canonical_json
from devflow.application.tool_execution.prepare import PreparedToolCall
from devflow.application.tool_execution.validation import (
    ValidationScope,
    select_validation_request,
    selector_arguments,
)
from devflow.tools.types import ArtifactRef as WireRef
from devflow.tools.types import ToolRef


class FrozenValidationPolicyReader(Protocol):
    def frozen_for(self, transaction: Any, run_id: str) -> Any | None: ...


class ValidationPolicyReader(FrozenValidationPolicyReader, Protocol):
    database: Any
    scheduler: Any
    store: Any


class ValidationDecisionBasis(Protocol):
    @property
    def applied_input_seq(self) -> int: ...

    @property
    def context_revision(self) -> int: ...


class ValidationDecisionSource(Protocol):
    @property
    def basis(self) -> ValidationDecisionBasis: ...


class ValidationCallMapping(Protocol):
    @property
    def call_id(self) -> str: ...

    @property
    def invocation(self) -> dict[str, Any]: ...

    @property
    def source(self) -> ValidationDecisionSource: ...


class ValidationGateway(Protocol):
    def uses_runtime(self, scheduler: Any, store: Any) -> bool: ...

    def accepts_process(self, tool: ToolRef) -> bool: ...

    def prepare_validation(
        self,
        identity: GraphIdentity,
        call_id: str,
        tool: ToolRef,
        validation: Any,
        *,
        based_input_seq: int,
        context_revision: int,
        source_ref: WireRef,
        bind_child_environment: bool = False,
    ) -> PreparedToolCall: ...

    async def prepare_validation_async(
        self,
        identity: GraphIdentity,
        call_id: str,
        tool: ToolRef,
        validation: Any,
        *,
        based_input_seq: int,
        context_revision: int,
        source_ref: WireRef,
    ) -> PreparedToolCall: ...


def validate_settlement_retry(
    identity: GraphIdentity,
    call_id: str,
    *,
    current: Any | None,
    worker_id: str,
    stopped_calls: set[str],
    owned_calls: set[str],
    pending: tuple[dict[str, Any], Any, list[tuple[Any, str]]] | None,
) -> tuple[dict[str, Any], Any, list[tuple[Any, str]]] | None:
    """Authorize retry using only durable run facts and owner-local state."""
    if current is None or (
        current["graph_thread_id"], current["execution_epoch"], current["worker_id"]
    ) != (identity.graph_thread_id, identity.execution_epoch, worker_id):
        raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
    if call_id in stopped_calls:
        raise AdmissionDenied("TOOL_CALL_UNSETTLED")
    if pending is None:
        if call_id not in owned_calls:
            raise AdmissionDenied("VALIDATION_OWNER_REQUIRED")
        return None
    document = pending[0]
    if document["request"]["identity"] != asdict(identity):
        raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
    return pending


def _selected_request(
    policies: FrozenValidationPolicyReader,
    transaction: Any,
    run_id: str,
    arguments: dict[str, Any],
) -> Any | None:
    frozen = policies.frozen_for(transaction, run_id)
    if frozen is None:
        return None
    return select_validation_request(cast(Sequence[ValidationScope], frozen.scopes), frozen.requests(), arguments)


def _json_compatible(value: Any) -> Any:
    """Convert dataclass tuple fields into canonical JSON arrays before comparison."""
    if isinstance(value, dict):
        return {key: _json_compatible(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_compatible(item) for item in value]
    return value


def verify_validation_mapping(
    policies: FrozenValidationPolicyReader,
    transaction: Any,
    request: dict[str, Any],
    value: dict[str, Any],
    call_id: str,
    invocation: dict[str, Any],
) -> None:
    """Verify that the process request exactly matches its frozen selector."""
    selected = _selected_request(
        policies, transaction, request["identity"]["run_id"], invocation["arguments"]
    )
    options = value["options"]
    value_digest = sha256(canonical_json(value).encode("utf-8")).hexdigest()
    if (
        selected is None
        or canonical_json(options["request"]) != canonical_json(_json_compatible(asdict(selected)))
        or request["arguments"] != value["arguments"]
        or options.get("child_environment_binding") != "selected-interpreter.v1"
        or "environment_binding" not in value
        or request["validation_request_hash"] != value_digest
        or options["identity"] != request["identity"]
        or options["call_id"] != call_id
        or options["source_ref"] != request["source_ref"]
        or options["based_input_seq"] != request["based_input_seq"]
        or options["context_revision"] != request["context_revision"]
        or request["operation"] != "execute_process"
        or request["tool"] != invocation["tool"]
    ):
        raise AdmissionDenied("VALIDATION_SELECTOR_MISMATCH")


class ValidationToolCalls:
    """Bind selected validation scopes to the original process approval gateway."""

    def __init__(self, policies: ValidationPolicyReader, gateway: ValidationGateway) -> None:
        if not gateway.uses_runtime(policies.scheduler, policies.store):
            raise ValueError("Validation requires the original Gateway and policy store")
        self.policies, self.gateway = policies, gateway

    def _request(
        self,
        transaction: Any,
        run_id: str,
        invocation: dict[str, Any],
    ) -> Any | None:
        if not self.gateway.accepts_process(invocation["tool"]):
            return None
        return _selected_request(self.policies, transaction, run_id, invocation["arguments"])

    def prepare(
        self,
        identity: GraphIdentity,
        mapping: ValidationCallMapping,
        source_ref: WireRef,
    ) -> PreparedToolCall | None:
        with self.policies.database.transaction() as transaction:
            request = self._request(transaction, identity.run_id, mapping.invocation)
        if request is None:
            return None
        return self.gateway.prepare_validation(
            identity,
            mapping.call_id,
            mapping.invocation["tool"],
            request,
            based_input_seq=mapping.source.basis.applied_input_seq,
            context_revision=mapping.source.basis.context_revision,
            source_ref=source_ref,
            bind_child_environment=True,
        )

    async def prepare_async(
        self,
        identity: GraphIdentity,
        mapping: ValidationCallMapping,
        source_ref: WireRef,
    ) -> PreparedToolCall | None:
        with self.policies.database.transaction() as transaction:
            request = self._request(transaction, identity.run_id, mapping.invocation)
        if request is None:
            return None
        return await self.gateway.prepare_validation_async(
            identity,
            mapping.call_id,
            mapping.invocation["tool"],
            request,
            based_input_seq=mapping.source.basis.applied_input_seq,
            context_revision=mapping.source.basis.context_revision,
            source_ref=source_ref,
        )

    def verify(self, transaction: Any, document: dict[str, Any], mapping: ValidationCallMapping) -> bool:
        """Check the persisted mapping using only the transaction and frozen policy."""
        request = document["request"]
        if "validation_request_hash" not in request:
            return False
        prepared = document.get("validation_request")
        if not self.gateway.accepts_process(mapping.invocation["tool"]) or type(prepared) is not dict:
            raise AdmissionDenied("VALIDATION_SELECTOR_MISMATCH")
        verify_validation_mapping(
            self.policies, transaction, request, prepared["document"], mapping.call_id, mapping.invocation
        )
        return True


__all__ = ["ValidationToolCalls", "selector_arguments", "verify_validation_mapping"]
