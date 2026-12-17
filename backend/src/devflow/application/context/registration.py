"""Bind a verified role snapshot to its registered context."""

from collections.abc import Callable
from typing import Any, cast

from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import DecisionBasis, PlanDocument
from devflow.application.common.errors import IdempotencyConflict
from devflow.application.runs.ports import GraphIdentity
from devflow.context.ports import SourceGuard
from devflow.tools.validation import canonical_bytes


def stage_binding(
    identity: GraphIdentity,
    guard: SourceGuard,
    snapshot: dict[str, Any],
    source_ref: str,
    *,
    current: Callable[[str], tuple[str, str] | None],
    insert: Callable[[str, str], None],
) -> None:
    plan = (
        None
        if snapshot["plan"] is None
        else cast(PlanDocument, decode_agent_document(canonical_bytes(snapshot["plan"]), expected_type=PlanDocument))
    )
    basis = DecisionBasis(
        identity.run_id,
        identity.execution_epoch,
        snapshot["based_input_seq"],
        snapshot["context_revision"],
        guard,
        snapshot["evidence_digest"],
        None if plan is None else plan.pointer,
        snapshot["step_id"],
    )
    encoded = encode_agent_document(basis).decode()
    prior = current(guard.assembly_id)
    if prior is None:
        insert(source_ref, encoded)
    elif prior != (source_ref, encoded):
        raise IdempotencyConflict("Assembly already has another role basis")
