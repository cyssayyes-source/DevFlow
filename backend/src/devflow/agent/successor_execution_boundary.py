"""Exact adopted-successor model ancestry, without business send authority."""

from dataclasses import asdict
from typing import Any

from langgraph.types import StateSnapshot

from devflow.agent.adopted_successor_run import adopted_model_fields
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.compaction_boundary import _active
from devflow.agent.compaction_documents import compaction_retry
from devflow.agent.consumed_interrupt import _plain
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.successor_boundary import _child, _prepared
from devflow.agent.successor_run import document
from devflow.agent.tool_interrupt_history import _previous, _transition
from devflow.runtime.ports.agent import ModelOutcome
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_link import PreparedCompactionLink, SUCCESSOR_PROTOCOL
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, PreparedCompactionFallback
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution


_DYNAMIC_FIELDS = {"model_outcome", "model_retry_ready", "model_retry_resolution"}


def _outcome(value: Any, link: PreparedCompactionLink | PreparedCompactionFallback) -> ModelOutcome | None:
    if value is None:
        return None
    try:
        if type(value) is not dict:
            raise ValueError("Outcome is not an object")
        result = ModelOutcome(**value)
        encode_agent_document(result)
        if (_plain(value) != _plain(asdict(result)) or result.kind != "retry_wait"
                or result.model_step_id != link.preparation.step.model_step_id):
            raise ValueError("Outcome changed its original retry step")
        return result
    except (ValueError, TypeError):
        raise GraphConflict("Successor model history has an invalid original outcome") from None


def _state(snapshot: StateSnapshot, link: PreparedCompactionLink | PreparedCompactionFallback,
           fixed: dict[str, Any]) -> tuple[ModelOutcome | None, ModelRetryResolution | None]:
    values = snapshot.values
    if (snapshot.next not in (("request_once",), ("retry_gate",))
            or snapshot.interrupts or snapshot.tasks[0].interrupts or snapshot.tasks[0].state is not None
            or type(values) is not dict or set(values) != set(fixed) | _DYNAMIC_FIELDS
            or _plain({key: values[key] for key in fixed}) != _plain(fixed)
            or values["model_retry_ready"] is not False):
        raise GraphConflict("Successor model history changed its immutable prepared link")
    outcome = _outcome(values["model_outcome"], link)
    try:
        retry = compaction_retry(values["model_retry_resolution"])
    except (ValueError, TypeError):
        raise GraphConflict("Successor model history has an invalid retry resolution") from None
    if retry is not None and (retry.identity != link.preparation.identity or retry.step != link.preparation.step
                              or retry.disposition not in {"wait", "ready"}):
        raise GraphConflict("Successor model history replaced its original retry binding")
    if snapshot.next == ("request_once",):
        if ((outcome is None and retry is not None) or (outcome is not None and
                (retry is None or retry.disposition != "ready" or retry.original_outcome != outcome))):
            raise GraphConflict("Successor request lacks its exact original retry admission")
    elif outcome is None:
        raise GraphConflict("Successor retry gate lacks its original retry outcome")
    return outcome, retry


async def verify_successor_step(
    driver: DurableGraphAdapter, identity: GraphIdentity, link: PreparedCompactionLink, *,
    outcome: ModelOutcome | None = None,
) -> GraphPosition:
    """Prove the active leaf and completed adoption hook in its original lineage.

    A must independently verify its adoption record, current sources, and final
    transactional send admission; this checkpoint proof grants none of those.
    """
    if (driver.identity.graph_version, driver.identity.state_schema_version) not in {
            (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION), (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}:
        raise GraphConflict("Successor execution requires the explicit adopted graph version")
    try:
        link_document = document(link)
        if type(link) is not PreparedCompactionLink or link.preparation.identity != identity:
            raise ValueError("Foreign successor link")
        if outcome is not None:
            encode_agent_document(outcome)
            if outcome.kind != "retry_wait" or outcome.model_step_id != link.preparation.step.model_step_id:
                raise ValueError("Foreign retry outcome")
    except (ValueError, TypeError):
        raise GraphConflict("Successor execution lacks its complete original link") from None

    node = "request_once" if outcome is None else "retry_gate"
    origin, snapshot = await _active(driver, identity, node)
    if len(origin.tasks) != 2 or origin.tasks[0].node != "successor":
        raise GraphConflict("Successor execution lacks its exact original wrapper")
    binding, child, record, root = await _child(driver, snapshot, node)
    if binding != link.successor:
        raise GraphConflict("Successor execution replaced its complete registration")
    adopted = adopted_model_fields(link_document)
    fixed = {"identity": asdict(identity), "compaction_successor": document(binding),
             "successor_protocol": SUCCESSOR_PROTOCOL, "successor_preparation": asdict(link.preparation),
             "compaction_link": link_document, "successor_result_kind": "prepared",
             **{key: value for key, value in adopted.items() if key not in _DYNAMIC_FIELDS}}
    current_outcome, _ = _state(child, link, fixed)
    if outcome is not None and current_outcome != outcome:
        raise GraphConflict("Successor retry replaced its complete original outcome")
    parents = {"": root.config["configurable"]["checkpoint_id"]}

    # Each verified predecessor decrements the actual step number. Traverse in
    # constant memory without turning a history-window size into a retry cap.
    while record.metadata["step"] > 1:
        previous, before = await _previous(driver, record, parents)
        if previous.next == ("successor_adoption_gate",):
            prepared, _ = await _prepared(driver, binding, previous, before, root)
            if (prepared != link or child.next != ("request_once",)
                    or _plain(child.values) != _plain({**previous.values, **adopted})):
                raise GraphConflict("Successor execution changed its original adoption output")
            _transition(before, record, previous, set(adopted), {"request_once"})
            break

        prior_outcome, _ = _state(previous, link, fixed)
        current_outcome, current_retry = _state(child, link, fixed)
        if previous.next == ("request_once",):
            if child.next != ("retry_gate",) or current_outcome is None:
                raise GraphConflict("Successor request did not produce its original retry boundary")
            _transition(before, record, previous, {"model_outcome", "model_retry_ready"}, {"retry_gate"})
        elif previous.next == ("retry_gate",):
            if (current_retry is None or current_retry.original_outcome != prior_outcome
                    or current_outcome != prior_outcome):
                raise GraphConflict("Successor retry decision replaced its original outcome")
            target = "request_once" if current_retry.disposition == "ready" else "retry_gate"
            if child.next != (target,):
                raise GraphConflict("Successor retry decision changed its original route")
            _transition(before, record, previous, {"model_retry_resolution"}, {target})
        else:
            raise GraphConflict("Successor execution passed an unsupported model boundary")
        child, record = previous, before
    else:
        raise GraphConflict("Successor execution has no original adoption transition")

    latest, _ = await _active(driver, identity, node)
    if latest != origin:
        raise GraphConflict("Successor execution changed during verification")
    return origin
