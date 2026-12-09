"""Original successor route and preparation evidence from the retained saver."""

from dataclasses import asdict

from langgraph.checkpoint.base import CheckpointTuple
from langgraph.types import StateSnapshot

from devflow.agent.compaction_boundary import _active, verify_compaction_result_snapshot
from devflow.agent.consumed_interrupt import _record
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.logical_model import preparation
from devflow.agent.successor_run import document, prepared_link, successor
from devflow.agent.tool_interrupt_history import _previous, _transition
from devflow.runtime.ports.compaction_link import (
    PreparedCompactionLink, StoppedCompactionLink, SUCCESSOR_GRAPH_VERSION, SUCCESSOR_PROTOCOL, SUCCESSOR_STATE_VERSION,
)
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.compaction_successor import CompactionSuccessor
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit, StoppedModelLoopLimit
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_PROTOCOL, FALLBACK_STATE_VERSION


def _version(driver: DurableGraphAdapter) -> None:
    if (driver.identity.graph_version, driver.identity.state_schema_version) not in {
            (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION), (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
            (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}:
        raise GraphConflict("Successor proof requires its explicit graph and state version")


async def verify_successor_route(driver: DurableGraphAdapter, identity: GraphIdentity,
                                 request: CompactionRequest) -> GraphPosition:
    _version(driver)
    origin, snapshot = await _active(driver, identity, "compaction_ready")
    if len(origin.tasks) != 1:
        raise GraphConflict("Successor route is not the original root task")
    facts = await verify_compaction_result_snapshot(driver, snapshot)
    if facts.request != request or facts.outcome is None or facts.outcome.kind != "accepted":
        raise GraphConflict("Successor route replaced its accepted summary")
    latest, _ = await _active(driver, identity, "compaction_ready")
    if latest != origin:
        raise GraphConflict("Successor route changed during verification")
    return origin


async def _root(driver: DurableGraphAdapter, snapshot: StateSnapshot, *, completed: bool = False) -> tuple[CompactionSuccessor, CheckpointTuple]:
    _version(driver)
    root = await _record(driver, snapshot)
    task = snapshot.tasks[0]
    values = snapshot.values
    try:
        binding = successor(values.get("compaction_successor"))
    except (ValueError, TypeError):
        raise GraphConflict("Successor root lacks its complete original registration") from None
    if (snapshot.next != ("successor",) or snapshot.interrupts or task.interrupts
            or root.metadata.get("parents") != {} or values.get("successor_protocol") != SUCCESSOR_PROTOCOL
            or binding.compaction.identity != driver.identity
            or any(values.get(key) is not None for key in ("compaction_link", "successor_preparation", "successor_result_kind"))
            or not completed and list(root.pending_writes or ()) not in ([], [(task.id, "__interrupt__", ())])):
        raise GraphConflict("Successor root changed its original pending state")
    route, before = await _previous(driver, root, {})
    if route.next != ("compaction_ready",) or route.tasks[0].state is not None:
        raise GraphConflict("Successor did not originate at the exact accepted-summary gate")
    facts = await verify_compaction_result_snapshot(driver, route, historical_route=True)
    if facts.request != binding.compaction or facts.outcome is None or facts.outcome.kind != "accepted":
        raise GraphConflict("Successor registration replaced its accepted summary")
    fields = {"compaction_successor"}
    if driver.identity.graph_version == FALLBACK_GRAPH_VERSION:
        from devflow.agent.fallback_run import FALLBACK_RESET_FIELDS, FALLBACK_ROUTE_FIELDS
        if (values.get("compaction_fallback_protocol") != FALLBACK_PROTOCOL
                or values.get("compaction_continuation_kind") != "successor"
                or any(values.get(key) is not None for key in FALLBACK_RESET_FIELDS - {"compaction_continuation_kind"})):
            raise GraphConflict("Successor retained a conflicting fallback")
        fields = FALLBACK_ROUTE_FIELDS
    _transition(before, root, route, fields, {"successor"})
    if values.get("compaction_successor") != document(binding):
        raise GraphConflict("Successor registration is not its original document")
    return binding, root


async def _child(driver: DurableGraphAdapter, snapshot: StateSnapshot, node: str) -> tuple[CompactionSuccessor, StateSnapshot, CheckpointTuple, CheckpointTuple]:
    binding, root = await _root(driver, snapshot)
    task = snapshot.tasks[0]
    if not isinstance(task.state, StateSnapshot):
        raise GraphConflict("Successor lacks its original child checkpoint")
    child = task.state
    record = await _record(driver, child)
    if (child.next != (node,) or child.interrupts or child.tasks[0].interrupts or child.tasks[0].state is not None
            or record.pending_writes
            or record.config["configurable"].get("checkpoint_ns") != "successor:" + task.id
            or record.metadata.get("parents") != {"": root.config["configurable"]["checkpoint_id"]}):
        raise GraphConflict("Successor child changed its original task or parent")
    return binding, child, record, root


def _initial(driver: DurableGraphAdapter, binding: CompactionSuccessor, snapshot: StateSnapshot,
             record: CheckpointTuple) -> None:
    if (snapshot.next != ("prepare_successor_step",) or snapshot.tasks[0].state is not None
            or snapshot.interrupts or snapshot.tasks[0].interrupts
            or record.metadata.get("step") != 0
            or snapshot.values != {"identity": asdict(driver.identity), "compaction_successor": document(binding)}):
        raise GraphConflict("Successor preparation changed its original empty input")


async def _prepared(driver: DurableGraphAdapter, binding: CompactionSuccessor, child: StateSnapshot,
                    record: CheckpointTuple, root: CheckpointTuple) -> tuple[PreparedCompactionLink, StateSnapshot]:
    try:
        link = prepared_link(child.values.get("compaction_link"))
    except (TypeError, ValueError):
        raise GraphConflict("Successor link is malformed") from None
    if (child.next != ("successor_adoption_gate",) or child.tasks[0].state is not None
            or child.interrupts or child.tasks[0].interrupts
            or link.successor != binding or record.metadata.get("step") != 1
            or child.values != {"identity": asdict(driver.identity), "compaction_successor": document(binding),
                "successor_protocol": SUCCESSOR_PROTOCOL, "successor_preparation": asdict(link.preparation),
                "compaction_link": document(link), "successor_result_kind": "prepared"}):
        raise GraphConflict("Successor link replaced its original prepared values")
    parents = {"": root.config["configurable"]["checkpoint_id"]}
    previous, before = await _previous(driver, record, parents)
    _initial(driver, binding, previous, before)
    _transition(before, record, previous,
        {"successor_protocol", "successor_preparation", "compaction_link", "successor_result_kind"},
        {"successor_adoption_gate"})
    return link, previous


async def verify_successor_preparation(driver: DurableGraphAdapter, identity: GraphIdentity,
                                       expected: CompactionSuccessor) -> GraphPosition:
    _version(driver)
    origin, snapshot = await _active(driver, identity, "prepare_successor_step")
    if len(origin.tasks) != 2 or origin.tasks[0].node != "successor":
        raise GraphConflict("Successor preparation lacks its exact original wrapper")
    binding, child, record, _ = await _child(driver, snapshot, "prepare_successor_step")
    _initial(driver, binding, child, record)
    if binding != expected:
        raise GraphConflict("Successor preparation replaced its complete registration")
    latest, _ = await _active(driver, identity, "prepare_successor_step")
    if latest != origin:
        raise GraphConflict("Successor preparation changed during verification")
    return origin


async def inspect_compaction_link(driver: DurableGraphAdapter, expected: GraphPosition) -> StoppedCompactionLink:
    _version(driver)
    thread = driver.identity.graph_thread_id
    if (not driver._stopped or driver._active is not None and not driver._active.done()
            or driver.saver.driver_active(thread) or driver.saver.pending(thread) or driver.saver.failures(thread)):
        raise GraphConflict("Successor link requires the original stopped driver")
    try:
        encode_graph_document(expected)
    except (ValueError, TypeError):
        raise GraphConflict("Invalid original successor link position") from None
    if (expected.identity != driver.identity or expected.kind != "boundary" or expected.waits
            or expected.next_nodes != ("successor",) or len(expected.tasks) != 2
            or expected.tasks[0].node != "successor" or expected.tasks[-1].node != "successor_adoption_gate"):
        raise GraphConflict("Successor link is not at its exact original adoption gate")

    async def read() -> StoppedCompactionLink:
        snapshot = await driver._expected(expected)
        binding, child, record, root = await _child(driver, snapshot, "successor_adoption_gate")
        link, previous = await _prepared(driver, binding, child, record, root)
        origin = driver._position(snapshot._replace(tasks=(snapshot.tasks[0]._replace(state=previous),)))
        latest = await driver._expected(expected)
        if driver.saver.pending(thread) or driver.saver.failures(thread) or driver._position(latest) != expected:
            raise GraphConflict("Successor link is no longer stable")
        driver.checkpoint_store_binding()
        return StoppedCompactionLink(expected, origin, link)

    return await driver._owned(read, passive=True)


async def verify_successor_adoption(driver: DurableGraphAdapter, identity: GraphIdentity,
                                    expected: PreparedCompactionLink) -> GraphPosition:
    if (driver.identity.graph_version, driver.identity.state_schema_version) not in {
            (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION), (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}:
        raise GraphConflict("Successor adoption proof requires its explicit state11 graph")
    try:
        encode_graph_document(identity)
        document(expected)
        if type(expected) is not PreparedCompactionLink or expected.preparation.identity != identity:
            raise ValueError("Foreign successor link")
    except (TypeError, ValueError):
        raise GraphConflict("Successor adoption lacks its complete original link") from None
    origin, snapshot = await _active(driver, identity, "successor_adoption_gate")
    if len(origin.tasks) != 2 or origin.tasks[0].node != "successor":
        raise GraphConflict("Successor adoption lacks its exact original wrapper")
    binding, child, record, root = await _child(driver, snapshot, "successor_adoption_gate")
    link, _ = await _prepared(driver, binding, child, record, root)
    if link != expected:
        raise GraphConflict("Successor adoption replaced its complete prepared link")
    latest, _ = await _active(driver, identity, "successor_adoption_gate")
    if latest != origin:
        raise GraphConflict("Successor adoption changed during verification")
    return origin


async def inspect_successor_limit(driver: DurableGraphAdapter, expected: GraphPosition) -> StoppedModelLoopLimit:
    _version(driver)
    thread = driver.identity.graph_thread_id
    if (not driver._stopped or driver._active is not None and not driver._active.done()
            or driver.saver.driver_active(thread) or driver.saver.pending(thread) or driver.saver.failures(thread)):
        raise GraphConflict("Successor limit requires the original stopped driver")
    try:
        encode_graph_document(expected)
    except (ValueError, TypeError):
        raise GraphConflict("Invalid original successor limit position") from None
    if (expected.identity != driver.identity or expected.kind != "boundary" or expected.waits
            or expected.next_nodes != ("successor_limit",) or len(expected.tasks) != 1
            or expected.tasks[0].node != "successor_limit" or expected.tasks[0].checkpoint_namespace != ""):
        raise GraphConflict("Successor limit is not its original root gate")

    async def read() -> StoppedModelLoopLimit:
        snapshot = await driver._expected(expected)
        root = await _record(driver, snapshot)
        if (root.pending_writes or snapshot.interrupts or snapshot.tasks[0].interrupts
                or snapshot.tasks[0].state is not None or root.metadata.get("parents") != {}):
            raise GraphConflict("Successor limit has unresolved root work")
        original = root
        for _ in range(2048):
            source, before = await _previous(driver, original, {})
            if source.next != ("successor_limit",):
                break
            _transition(before, original, source, set(), {"successor_limit"})
            original = before
        else:
            raise GraphConflict("Successor limit history exceeds its bound")
        binding, _ = await _root(driver, source, completed=True)
        task = source.tasks[0]
        if not isinstance(task.state, StateSnapshot):
            raise GraphConflict("Successor limit lacks its completed original child")
        child = task.state
        record = await _record(driver, child, completed=True)
        parents = {"": before.config["configurable"]["checkpoint_id"]}
        try:
            limit = preparation(child.values.get("successor_preparation"))
        except (TypeError, ValueError):
            raise GraphConflict("Successor limit is malformed") from None
        if (not isinstance(limit, ModelLoopLimit) or limit.identity != driver.identity or limit.request != binding.request
                or record.config["configurable"].get("checkpoint_ns") != "successor:" + task.id
                or record.metadata.get("parents") != parents or record.metadata.get("step") != 1
                or child.values != {"identity": asdict(driver.identity), "compaction_successor": document(binding),
                    "successor_protocol": SUCCESSOR_PROTOCOL, "successor_preparation": asdict(limit),
                    "compaction_link": None, "successor_result_kind": "limit"}):
            raise GraphConflict("Successor limit changed its original preparation binding")
        preparing, prior = await _previous(driver, record, parents)
        _initial(driver, binding, preparing, prior)
        _transition(prior, record, preparing,
            {"successor_protocol", "successor_preparation", "compaction_link", "successor_result_kind"}, set())
        fields = {"compaction_link", "successor_preparation", "successor_result_kind"}
        _transition(before, original, source, fields, {"successor_limit"}, completed_child=True)
        if any(original.checkpoint["channel_values"].get(key) != child.values[key] for key in fields):
            raise GraphConflict("Successor wrapper changed its original refusal")
        latest = await driver._expected(expected)
        if driver.saver.pending(thread) or driver.saver.failures(thread) or driver._position(latest) != expected:
            raise GraphConflict("Successor refusal is no longer stable")
        driver.checkpoint_store_binding()
        return StoppedModelLoopLimit(expected, expected.tasks[0], limit)

    return await driver._owned(read, passive=True)
