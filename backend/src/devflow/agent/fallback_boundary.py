"""Original fallback route/preparation/model lineage, without send authority."""

from dataclasses import asdict

from langgraph.checkpoint.base import CheckpointTuple
from langgraph.types import StateSnapshot

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.compaction_boundary import _active, verify_compaction_result_snapshot
from devflow.agent.consumed_interrupt import _plain, _record
from devflow.agent.fallback_run import (
    FALLBACK_OUTPUT_FIELDS, FALLBACK_ROUTE_FIELDS, document, fallback, model_fields, prepared_fallback,
)
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.logical_model import preparation
from devflow.agent.successor_execution_boundary import _DYNAMIC_FIELDS, _state
from devflow.agent.successor_run import SUCCESSOR_RESET_FIELDS
from devflow.agent.tool_interrupt_history import _previous, _transition
from devflow.runtime.ports.agent import ModelOutcome
from devflow.runtime.ports.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_PROTOCOL, FALLBACK_STATE_VERSION, CompactionFallback, PreparedCompactionFallback,
)
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit, StoppedModelLoopLimit


def _version(driver: DurableGraphAdapter) -> None:
    if (driver.identity.graph_version, driver.identity.state_schema_version) != (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION):
        raise GraphConflict("Fallback proof requires its explicit graph and state version")


async def verify_compaction_continuation(driver: DurableGraphAdapter, identity: GraphIdentity,
                                        request: CompactionRequest) -> GraphPosition:
    _version(driver)
    origin, snapshot = await _active(driver, identity, "compaction_ready")
    if len(origin.tasks) != 1:
        raise GraphConflict("Continuation is not the original root task")
    facts = await verify_compaction_result_snapshot(driver, snapshot)
    if facts.request != request or facts.outcome is None or facts.outcome.kind != "accepted":
        raise GraphConflict("Continuation replaced its original accepted summary")
    latest, _ = await _active(driver, identity, "compaction_ready")
    if latest != origin:
        raise GraphConflict("Continuation changed during verification")
    return origin


async def _root(driver: DurableGraphAdapter, snapshot: StateSnapshot, *, completed: bool = False
                ) -> tuple[CompactionFallback, CheckpointTuple]:
    _version(driver)
    root = await _record(driver, snapshot)
    task = snapshot.tasks[0]
    values = snapshot.values
    try:
        binding = fallback(values.get("compaction_fallback"))
    except (ValueError, TypeError):
        raise GraphConflict("Fallback root lacks its complete original decision") from None
    if (snapshot.next != ("fallback",) or snapshot.interrupts or task.interrupts or root.metadata.get("parents") != {}
            or values.get("compaction_fallback_protocol") != FALLBACK_PROTOCOL
            or values.get("compaction_continuation_kind") != "fallback" or binding.result.request.identity != driver.identity
            or any(values.get(key) is not None for key in SUCCESSOR_RESET_FIELDS | FALLBACK_OUTPUT_FIELDS)
            or not completed and list(root.pending_writes or ()) not in ([], [(task.id, "__interrupt__", ())])):
        raise GraphConflict("Fallback root changed its original pending state")
    route, before = await _previous(driver, root, {})
    if route.next != ("compaction_ready",) or route.tasks[0].state is not None:
        raise GraphConflict("Fallback did not originate at the original accepted-summary gate")
    facts = await verify_compaction_result_snapshot(driver, route, historical_route=True)
    if binding.result != facts or values.get("compaction_fallback") != document(binding):
        raise GraphConflict("Fallback decision replaced its complete accepted summary")
    _transition(before, root, route, FALLBACK_ROUTE_FIELDS, {"fallback"})
    return binding, root


async def _child(driver: DurableGraphAdapter, snapshot: StateSnapshot, node: str
                 ) -> tuple[CompactionFallback, StateSnapshot, CheckpointTuple, CheckpointTuple]:
    binding, root = await _root(driver, snapshot)
    task = snapshot.tasks[0]
    if not isinstance(task.state, StateSnapshot):
        raise GraphConflict("Fallback lacks its original child checkpoint")
    child = task.state
    record = await _record(driver, child)
    if (child.next != (node,) or child.interrupts or child.tasks[0].interrupts or child.tasks[0].state is not None
            or record.pending_writes or record.config["configurable"].get("checkpoint_ns") != "fallback:" + task.id
            or record.metadata.get("parents") != {"": root.config["configurable"]["checkpoint_id"]}):
        raise GraphConflict("Fallback child changed its original task or parent")
    return binding, child, record, root


def _initial(driver: DurableGraphAdapter, binding: CompactionFallback, child: StateSnapshot, record: CheckpointTuple) -> None:
    if (child.next != ("prepare_fallback_step",) or child.tasks[0].state is not None
            or child.interrupts or child.tasks[0].interrupts or record.metadata.get("step") != 0
            or child.values != {"identity": asdict(driver.identity), "compaction_fallback": document(binding)}):
        raise GraphConflict("Fallback preparation changed its original empty input")


async def verify_fallback_preparation(driver: DurableGraphAdapter, identity: GraphIdentity,
                                      expected: CompactionFallback) -> GraphPosition:
    _version(driver)
    origin, snapshot = await _active(driver, identity, "prepare_fallback_step")
    if len(origin.tasks) != 2 or origin.tasks[0].node != "fallback":
        raise GraphConflict("Fallback preparation lacks its exact original wrapper")
    binding, child, record, _ = await _child(driver, snapshot, "prepare_fallback_step")
    _initial(driver, binding, child, record)
    if binding != expected:
        raise GraphConflict("Fallback preparation replaced its complete decision")
    latest, _ = await _active(driver, identity, "prepare_fallback_step")
    if latest != origin:
        raise GraphConflict("Fallback preparation changed during verification")
    return origin


def _prepared_fields(value: PreparedCompactionFallback) -> dict[str, object]:
    return {"compaction_fallback_protocol": FALLBACK_PROTOCOL, "fallback_preparation": asdict(value.preparation),
            "prepared_fallback": document(value), "fallback_result_kind": "prepared", **model_fields(value)}


async def verify_fallback_step(driver: DurableGraphAdapter, identity: GraphIdentity,
                               prepared: PreparedCompactionFallback, *, outcome: ModelOutcome | None = None) -> GraphPosition:
    _version(driver)
    try:
        checked = prepared_fallback(document(prepared))
        if checked.preparation.identity != identity:
            raise ValueError("Foreign fallback preparation")
        if outcome is not None:
            encode_agent_document(outcome)
            if outcome.kind != "retry_wait" or outcome.model_step_id != checked.preparation.step.model_step_id:
                raise ValueError("Foreign fallback retry")
    except (TypeError, ValueError):
        raise GraphConflict("Fallback execution lacks its complete original preparation") from None
    node = "request_once" if outcome is None else "retry_gate"
    origin, snapshot = await _active(driver, identity, node)
    if len(origin.tasks) != 2 or origin.tasks[0].node != "fallback":
        raise GraphConflict("Fallback execution lacks its exact original wrapper")
    binding, child, record, root = await _child(driver, snapshot, node)
    if binding != checked.fallback:
        raise GraphConflict("Fallback execution replaced its complete decision")
    initial_output = _prepared_fields(checked)
    fixed = {"identity": asdict(identity), "compaction_fallback": document(binding),
             **{key: value for key, value in initial_output.items() if key not in _DYNAMIC_FIELDS}}
    current_outcome, _ = _state(child, checked, fixed)
    if outcome is not None and current_outcome != outcome:
        raise GraphConflict("Fallback retry replaced its complete original outcome")
    parents = {"": root.config["configurable"]["checkpoint_id"]}
    while record.metadata["step"] >= 1:
        previous, before = await _previous(driver, record, parents)
        if previous.next == ("prepare_fallback_step",):
            _initial(driver, binding, previous, before)
            if (record.metadata["step"] != 1 or child.next != ("request_once",)
                    or _plain(child.values) != _plain({**previous.values, **initial_output})):
                raise GraphConflict("Fallback execution changed its original preparation output")
            _transition(before, record, previous, set(initial_output), {"request_once"})
            break
        prior_outcome, _ = _state(previous, checked, fixed)
        current_outcome, current_retry = _state(child, checked, fixed)
        if previous.next == ("request_once",):
            if child.next != ("retry_gate",) or current_outcome is None:
                raise GraphConflict("Fallback request did not produce its original retry")
            _transition(before, record, previous, {"model_outcome", "model_retry_ready"}, {"retry_gate"})
        elif previous.next == ("retry_gate",):
            if (current_retry is None or current_retry.original_outcome != prior_outcome or current_outcome != prior_outcome):
                raise GraphConflict("Fallback retry decision replaced its original outcome")
            target = "request_once" if current_retry.disposition == "ready" else "retry_gate"
            if child.next != (target,):
                raise GraphConflict("Fallback retry decision changed its original route")
            _transition(before, record, previous, {"model_retry_resolution"}, {target})
        else:
            raise GraphConflict("Fallback execution passed an unsupported boundary")
        child, record = previous, before
    else:
        raise GraphConflict("Fallback execution lacks its original preparation")
    latest, _ = await _active(driver, identity, node)
    if latest != origin:
        raise GraphConflict("Fallback execution changed during verification")
    return origin


async def inspect_fallback_limit(driver: DurableGraphAdapter, expected: GraphPosition) -> StoppedModelLoopLimit:
    _version(driver)
    thread = driver.identity.graph_thread_id
    if (not driver._stopped or driver._active is not None and not driver._active.done()
            or driver.saver.driver_active(thread) or driver.saver.pending(thread) or driver.saver.failures(thread)):
        raise GraphConflict("Fallback limit requires the original stopped driver")
    try:
        encode_graph_document(expected)
    except (TypeError, ValueError):
        raise GraphConflict("Invalid original fallback limit position") from None
    if (expected.identity != driver.identity or expected.kind != "boundary" or expected.waits
            or expected.next_nodes != ("fallback_limit",) or len(expected.tasks) != 1
            or expected.tasks[0].node != "fallback_limit" or expected.tasks[0].checkpoint_namespace != ""):
        raise GraphConflict("Fallback limit is not its original root gate")

    async def read() -> StoppedModelLoopLimit:
        snapshot = await driver._expected(expected)
        root = await _record(driver, snapshot)
        if (root.pending_writes or snapshot.interrupts or snapshot.tasks[0].interrupts
                or snapshot.tasks[0].state is not None or root.metadata.get("parents") != {}):
            raise GraphConflict("Fallback limit has unresolved root work")
        original = root
        for _ in range(2048):
            source, before = await _previous(driver, original, {})
            if source.next != ("fallback_limit",):
                break
            _transition(before, original, source, set(), {"fallback_limit"})
            original = before
        else:
            raise GraphConflict("Fallback limit history exceeds its inspection bound")
        binding, _ = await _root(driver, source, completed=True)
        task = source.tasks[0]
        if not isinstance(task.state, StateSnapshot):
            raise GraphConflict("Fallback limit lacks its completed original child")
        child = task.state
        record = await _record(driver, child, completed=True)
        parents = {"": before.config["configurable"]["checkpoint_id"]}
        try:
            limit = preparation(child.values.get("fallback_preparation"))
        except (TypeError, ValueError):
            raise GraphConflict("Fallback limit is malformed") from None
        summary = binding.result.preparation
        if (not isinstance(limit, ModelLoopLimit) or limit.identity != driver.identity
                or limit.request != binding.result.request.original_request
                or limit.limits_ref != summary.limits_ref or limit.max_loops != summary.max_loops
                or record.config["configurable"].get("checkpoint_ns") != "fallback:" + task.id
                or record.metadata.get("parents") != parents or record.metadata.get("step") != 1
                or child.values != {"identity": asdict(driver.identity), "compaction_fallback": document(binding),
                    "compaction_fallback_protocol": FALLBACK_PROTOCOL, "fallback_preparation": asdict(limit),
                    "prepared_fallback": None, "fallback_result_kind": "limit"}):
            raise GraphConflict("Fallback limit changed its original refusal")
        preparing, prior = await _previous(driver, record, parents)
        _initial(driver, binding, preparing, prior)
        _transition(prior, record, preparing, {"compaction_fallback_protocol", *FALLBACK_OUTPUT_FIELDS}, set())
        _transition(before, original, source, FALLBACK_OUTPUT_FIELDS, {"fallback_limit"}, completed_child=True)
        if any(original.checkpoint["channel_values"].get(key) != child.values[key] for key in FALLBACK_OUTPUT_FIELDS):
            raise GraphConflict("Fallback wrapper changed its original refusal")
        latest = await driver._expected(expected)
        if driver.saver.pending(thread) or driver.saver.failures(thread) or driver._position(latest) != expected:
            raise GraphConflict("Fallback refusal is no longer stable")
        driver.checkpoint_store_binding()
        return StoppedModelLoopLimit(expected, expected.tasks[0], limit)

    return await driver._owned(read, passive=True)
