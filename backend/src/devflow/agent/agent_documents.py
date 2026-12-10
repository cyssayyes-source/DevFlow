"""Bounded offline agent values; decoding never grants runtime authority.

The independent schema is the sole structural source. Current-source checks,
artifact ownership and transactional acceptance remain runtime obligations.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import fields
from functools import lru_cache
import json
from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints

from contracts.validation import ContractError, SCHEMA_ROOT, loads, read_json, validate
from devflow.agent import decisions as decision
from devflow.runtime.ports import agent as ports
from devflow.runtime.ports.context import Role, SourceGuard, SourceVersion
from devflow.runtime.ports.graph import WaitBinding


MAX_DOCUMENT_BYTES = 1_048_576
AGENT_SCHEMA_URI = "https://schemas.devflow.invalid/agent/v1/agent.schema.json"
AGENT_DOCUMENT_SCHEMA = read_json(SCHEMA_ROOT / "agent-v1" / "agent.schema.json")
if AGENT_DOCUMENT_SCHEMA["$id"] != AGENT_SCHEMA_URI:
    raise RuntimeError("Unexpected agent schema identity")

_TYPES = {kind.__name__: kind for kind in (
    decision.PlanPointer, decision.DecisionBasis, decision.DecisionSource,
    decision.PlanProposal, decision.QuestionProposal, decision.ToolDecision,
    decision.StepCandidate, decision.ReplanRequest, decision.AcceptStep,
    decision.ContinueStep, decision.ReplanDecision, decision.FinalReport,
    decision.SummaryCandidate, decision.AcceptanceCriterion, decision.PlanStep,
    decision.PlanDocument, decision.PlanRequirements, decision.LoopPolicy,
    decision.LoopEvent, decision.LoopState, decision.LoopUpdate,
    ports.WaitRequest, ports.WaitEntry, ports.WaitConsumption,
    ports.ModelRoleRequest, ports.PreparedModelStep, ports.ModelOutcome,
    ports.ToolGroup, ports.ToolCallState, ports.ToolObservation,
    ports.PlanSnapshot, ports.AcceptanceEvidence, ports.ObservationProgress,
)}
_DECISIONS = (
    decision.PlanProposal, decision.QuestionProposal, decision.ToolDecision,
    decision.StepCandidate, decision.ReplanRequest, decision.AcceptStep,
    decision.ContinueStep, decision.ReplanDecision, decision.FinalReport,
    decision.SummaryCandidate,
)
_NESTED_TYPES = (*_TYPES.values(), SourceGuard, SourceVersion, WaitBinding)


class AgentDocumentError(ValueError):
    code = "AGENT_DOCUMENT_INVALID"

    def __init__(self) -> None:
        super().__init__("Agent document rejected")


def _require(condition: bool) -> None:
    if not condition:
        raise AgentDocumentError()


def _exact_numbers(value: Any) -> None:
    # Agent facts contain counts, never fractional measurements. JSON Schema
    # otherwise accepts 1.0 for integer, including inside referenced domains.
    if type(value) is float:
        raise AgentDocumentError()
    if type(value) is dict:
        for item in value.values():
            _exact_numbers(item)
    elif type(value) is list:
        for item in value:
            _exact_numbers(item)


@lru_cache(maxsize=len(_NESTED_TYPES))
def _hints(kind: type) -> dict[str, Any]:
    return get_type_hints(kind)


def _construct(kind: Any, value: Any) -> Any:
    origin = get_origin(kind)
    if origin in (Union, UnionType):
        if value is None and type(None) in get_args(kind):
            return None
        alternatives = tuple(item for item in get_args(kind) if item is not type(None))
        _require(len(alternatives) == 1)
        return _construct(alternatives[0], value)
    if origin in (tuple, frozenset):
        _require(type(value) is list)
        return origin(_construct(get_args(kind)[0], item) for item in value)
    if origin is Literal:
        return value
    if kind in _NESTED_TYPES:
        hints = _hints(kind)
        result = kind(**{
            item.name: _construct(hints[item.name], value[item.name])
            for item in fields(kind) if item.init
        })
        _semantics(result)
        return result
    _require(kind in (str, int, bool) and type(value) is kind)
    return value


def _unique_criteria(criteria: tuple[decision.AcceptanceCriterion, ...]) -> None:
    _require(len({item.criterion_id for item in criteria}) == len(criteria))


def _internal_requirements(plan: decision.PlanDocument) -> decision.PlanRequirements:
    """Structural validation cannot substitute for the original requirements."""
    return decision.PlanRequirements(
        frozenset(goal for step in plan.steps if step.required for goal in step.goal_ids),
        (), frozenset(),
        frozenset(capability for step in plan.steps for capability in step.capabilities),
        1024,
    )


def _semantics(value: Any) -> None:
    if isinstance(value, SourceGuard):
        from devflow.context.documents import validate_context_document

        validate_context_document("SourceGuard", _plain(value, 0, [0]))
    elif isinstance(value, decision.PlanStep):
        _unique_criteria(value.acceptance)
        _require(value.step_id not in value.depends_on)
    elif isinstance(value, decision.PlanRequirements):
        _unique_criteria(value.acceptance)
    elif isinstance(value, decision.PlanDocument):
        decision.validate_plan(value, _internal_requirements(value), value.basis)
    elif isinstance(value, decision.LoopState):
        _require(len({event.event_id for event in value.events}) == len(value.events))
    elif isinstance(value, decision.LoopUpdate):
        _require(not value.replayed or bool(value.state.events))
    elif isinstance(value, ports.PlanSnapshot):
        if value.plan is None:
            _require(not value.accepted_step_ids)
        else:
            decision.validate_plan(value.plan, value.requirements, value.current_basis)
            steps = {step.step_id: step for step in value.plan.steps}
            _require(value.accepted_step_ids <= steps.keys())
            _require(all(set(steps[name].depends_on) <= value.accepted_step_ids for name in value.accepted_step_ids))


def _basis(value: Any) -> decision.DecisionBasis | None:
    if isinstance(value, decision.DecisionBasis):
        return value
    if isinstance(value, (decision.DecisionSource, decision.PlanDocument)):
        return value.basis
    if isinstance(value, _DECISIONS):
        return value.source.basis
    if isinstance(value, ports.PlanSnapshot):
        return value.current_basis
    return None


def _decode_structure(content: bytes) -> tuple[Any, str | None]:
    document = loads(content)
    _exact_numbers(document)
    if document.get("schema_version") == 3:
        validate("https://schemas.devflow.invalid/agent/v3/entry.schema.json", document, "PlannerDecision")
    else:
        validate(AGENT_SCHEMA_URI, document)
    _require(type(document["schema_version"]) is int)
    kind = _TYPES[document["type"]]
    value = _construct(kind, document["value"])
    if isinstance(value, _DECISIONS):
        decision.validate_role_decision(document["role"], value, value.source.basis)
    return value, document.get("role", getattr(value, "role", None))


@lru_cache(maxsize=128)
def _decoded_structure(content: bytes) -> tuple[Any, str | None]:
    # Bundled schemas are fixed for this process. No runtime authority is cached.
    return _decode_structure(content)


def decode_agent_document(
    content: bytes, *, expected_type: type | None = None,
    expected_role: Role | None = None,
    expected_basis: decision.DecisionBasis | None = None,
    plan_requirements: decision.PlanRequirements | None = None,
) -> Any:
    """Decode immutable facts and optionally bind their role/current basis.

    Supplying expected_basis compares an independently refreshed snapshot. It
    does not check expiry, revocation or ownership in storage. PlanDocument
    decoding checks its DAG; original requirements must be provided to check
    goal coverage, retained constraints and available capabilities.
    """
    if type(content) is not bytes or not content or len(content) > MAX_DOCUMENT_BYTES:
        raise AgentDocumentError()
    try:
        # Bound retained input to 8 MiB and never expose the cached object graph.
        value, actual_role = (deepcopy(_decoded_structure(content)) if len(content) <= 65_536
                              else _decode_structure(content))
        _require(expected_type is None or type(value) is expected_type)
        if expected_role is not None:
            _require(actual_role == expected_role)
        if expected_basis is not None:
            actual_basis = _basis(value)
            if not isinstance(expected_basis, decision.DecisionBasis) or actual_basis is None:
                raise AgentDocumentError()
            decision.require_current_basis(actual_basis, expected_basis)
        if plan_requirements is not None:
            _require(isinstance(value, decision.PlanDocument))
            decision.validate_plan(value, plan_requirements, expected_basis or value.basis)
        return value
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise AgentDocumentError() from None


def _plain(value: Any, depth: int, size: list[int]) -> Any:
    size[0] += 1
    _require(depth <= 64 and size[0] <= 100_000)
    if type(value) in _NESTED_TYPES:
        return {item.name: _plain(getattr(value, item.name), depth + 1, size) for item in fields(value)}
    if type(value) in (tuple, frozenset):
        _require(len(value) <= 10_000)
        items = sorted(value) if isinstance(value, frozenset) else value
        return [_plain(item, depth + 1, size) for item in items]
    if value is None or type(value) in (str, int, bool):
        if isinstance(value, str):
            _require(len(value) <= MAX_DOCUMENT_BYTES)
        return value
    raise AgentDocumentError()


def encode_agent_document(value: Any, *, role: Role | None = None) -> bytes:
    """Encode a supported DTO; role is mandatory only for role decisions."""
    if _TYPES.get(type(value).__name__) is not type(value):
        raise AgentDocumentError()
    try:
        _require((role is not None) == isinstance(value, _DECISIONS))
        document = {"schema_version": 1, "type": type(value).__name__, "value": _plain(value, 0, [0])}
        if role is not None:
            document["role"] = role
        if role == "planner" and isinstance(value, (decision.FinalReport, decision.ToolDecision)):
            document["schema_version"] = 3
        encoded = bytearray()
        encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
        for chunk in encoder.iterencode(document):
            encoded.extend(chunk.encode("utf-8"))
            _require(len(encoded) <= MAX_DOCUMENT_BYTES)
        result = bytes(encoded)
        decode_agent_document(result, expected_type=type(value), expected_role=role)
        return result
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise AgentDocumentError() from None


def verify_loop_update(
    update: decision.LoopUpdate, *, previous: decision.LoopState,
    event: decision.LoopEvent, policy: decision.LoopPolicy,
) -> None:
    """Verify one deterministic counter transition against original action facts."""
    try:
        for value in (update, previous, event, policy):
            encode_agent_document(value)
        _require(update == decision.record_loop_event(previous, event, policy))
    except (ValueError, TypeError, AttributeError):
        raise AgentDocumentError() from None
