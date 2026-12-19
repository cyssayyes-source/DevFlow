"""Exact compactor ancestry and stopped exchange facts, without publication."""

from dataclasses import asdict
from importlib.metadata import version

from langgraph.types import StateSnapshot

from devflow.agent.documents.agent import encode_agent_document
from devflow.agent.documents.compaction import (
    COMPACTION_OUTPUTS, COMPACTION_RESET_FIELDS, compaction_request, compaction_retry,
)
from devflow.agent.consumed_interrupt import _record
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.documents.graph import encode_graph_document
from devflow.agent.nodes.dispatch import require_dispatch_position
from devflow.agent.logical_model import preparation
from devflow.agent.tool_interrupt_history import _previous, _transition
from devflow.agent.ports import ModelOutcome, ModelRoleRequest
from devflow.agent.state.compaction_boundary import (
    COMPACTION_GRAPH_VERSION, COMPACTION_PROTOCOL, COMPACTION_STATE_VERSION, StoppedCompactionResult,
)
from devflow.agent.state.compaction_link import (
    SUCCESSOR_GRAPH_VERSION, SUCCESSOR_PROTOCOL, SUCCESSOR_STATE_VERSION,
)
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import LOGICAL_RUN_PROTOCOL, ModelLoopLimit
from devflow.agent.state.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.agent.state.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_PROTOCOL, FALLBACK_STATE_VERSION, CompactionFallback,
)


_GATES = {"compaction_ready": "accepted", "compaction_result": "result", "compaction_limit": "limit"}


def _engine(driver: DurableGraphAdapter) -> None:
    if ((driver.identity.graph_version, driver.identity.state_schema_version)
            not in {(COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION),
                    (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION), (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
                    (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}
            or any(version(package) != pinned for package, pinned in (
                ("langgraph", "1.2.25"), ("langgraph-checkpoint", "4.3.2"),
                ("langgraph-checkpoint-sqlite", "3.1.3")))):
        raise GraphConflict("Compactor proof requires its explicit version and verified engine")


async def _active(driver: DurableGraphAdapter, identity: GraphIdentity, node: str) -> tuple[GraphPosition, StateSnapshot]:
    _engine(driver)
    thread = driver.identity.graph_thread_id
    if (identity != driver.identity or driver._stopped or driver._active is None or driver._active.done()
            or not driver.saver.driver_active(thread) or driver.saver.pending(thread) or driver.saver.failures(thread)):
        raise GraphConflict("Compaction verification requires its original active driver")
    try:
        origin = require_dispatch_position(identity)
        encode_graph_document(origin)
    except (TypeError, ValueError):
        raise GraphConflict("Compaction operation lacks its original dispatch") from None
    if (origin.kind != "boundary" or origin.waits or not origin.tasks or origin.tasks[-1].node != node):
        raise GraphConflict("Compaction operation is not at its original task")
    snapshot = await driver._expected(origin)
    if (driver._stopped or driver._active is None or driver._active.done()
            or not driver.saver.driver_active(thread) or driver.saver.pending(thread) or driver.saver.failures(thread)):
        raise GraphConflict("Compaction driver stopped during checkpoint verification")
    driver.checkpoint_store_binding()
    return origin, snapshot


async def verify_compaction_route(driver: DurableGraphAdapter, identity: GraphIdentity,
                                  original_request: ModelRoleRequest) -> GraphPosition:
    from devflow.agent.role_preparation import StoppedRolePreparationReader

    origin, _ = await _active(driver, identity, "compaction_route")
    facts = await StoppedRolePreparationReader(driver)._inspect(origin, active=True)
    if facts.request != original_request:
        raise GraphConflict("Compaction route replaced its original role request")
    latest, _ = await _active(driver, identity, "compaction_route")
    if latest != origin:
        raise GraphConflict("Compaction route changed during verification")
    return origin


async def verify_compaction_preparation(driver: DurableGraphAdapter, identity: GraphIdentity,
                                        request: CompactionRequest) -> GraphPosition:
    origin, snapshot = await _active(driver, identity, "prepare_model_step")
    if len(origin.tasks) != 2 or origin.tasks[0].node != "compactor":
        raise GraphConflict("Compactor preparation lacks its original child task")
    checked = await verify_compactor_origin(driver, snapshot)
    task = snapshot.tasks[0]
    root = await _record(driver, snapshot)
    if (checked != request or not isinstance(task.state, StateSnapshot)
            or snapshot.interrupts or task.interrupts
            or list(root.pending_writes or ()) not in ([], [(task.id, "__interrupt__", ())])):
        raise GraphConflict("Compactor preparation changed its registered request or ancestry")
    child = task.state
    stored = await _record(driver, child)
    leaf = child.tasks[0]
    if (child.next != ("prepare_model_step",) or child.interrupts or leaf.interrupts or leaf.state is not None
            or stored.pending_writes or stored.metadata.get("step") != 0
            or stored.metadata.get("parents") != {"": root.config["configurable"]["checkpoint_id"]}
            or stored.config["configurable"].get("checkpoint_ns") != "compactor:" + task.id
            or child.values != {"identity": asdict(identity), "model_request": asdict(request.summary_request),
                                "compaction_request": asdict(request)}):
        raise GraphConflict("Compactor preparation has already changed its original empty step")
    latest, _ = await _active(driver, identity, "prepare_model_step")
    if latest != origin:
        raise GraphConflict("Compactor preparation changed during verification")
    return origin


async def verify_compactor_origin(driver: DurableGraphAdapter, snapshot: StateSnapshot) -> CompactionRequest:
    """Prove the original route output while a child is active or completed."""
    _engine(driver)
    root = await _record(driver, snapshot)
    values = root.checkpoint["channel_values"]
    successor_fields: set[str] = set()
    if driver.identity.graph_version in {SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}:
        from devflow.agent.graphs.successor_run import SUCCESSOR_RESET_FIELDS

        successor_fields = SUCCESSOR_RESET_FIELDS
        if (values.get("successor_protocol") != SUCCESSOR_PROTOCOL
                or any(values.get(key) is not None for key in successor_fields)):
            raise GraphConflict("Compactor retained another successor binding")
    if driver.identity.graph_version == FALLBACK_GRAPH_VERSION:
        from devflow.agent.graphs.fallback_run import FALLBACK_RESET_FIELDS
        if (values.get("compaction_fallback_protocol") != FALLBACK_PROTOCOL
                or any(values.get(key) is not None for key in FALLBACK_RESET_FIELDS)):
            raise GraphConflict("Compactor retained another fallback binding")
        successor_fields = successor_fields | FALLBACK_RESET_FIELDS
    try:
        request = compaction_request(values.get("compaction_request"))
    except ValueError:
        raise GraphConflict("Compactor lacks its complete original registration") from None
    if (snapshot.next != ("compactor",) or request.identity != driver.identity
            or values.get("model_request") != asdict(request.original_request)
            or values.get("role") != request.original_request.role
            or values.get("trigger_ref") != request.original_request.purpose_ref
            or values.get("compaction_protocol") != COMPACTION_PROTOCOL
            or values.get("compaction_route_kind") != "compactor"
            or values.get("compaction_retry_ready") is not False
            or any(values.get(key) is not None for key in (
                "model_step", "model_outcome", "model_retry_resolution", "logical_model_preparation", "completion",
                *(COMPACTION_RESET_FIELDS - {"compaction_request", "compaction_route_kind", "compaction_retry_ready"})))
            or values.get("model_retry_ready") is not False or root.metadata.get("parents") != {}):
        raise GraphConflict("Compactor replaced its original pending task or result")
    route, before = await _previous(driver, root, {})
    if (route.next != ("compaction_route",) or route.tasks[0].state is not None
            or route.values.get("compaction_request") is not None
            or route.values.get("compaction_route_kind") is not None):
        raise GraphConflict("Compactor did not originate from its original route task")
    _transition(before, root, route, {"compaction_request", "compaction_route_kind"}, {"compactor"})
    source, preparing = await _previous(driver, before, {})
    if (source.next != ("prepare_role",) or source.values.get("role") != request.original_request.role
            or source.values.get("trigger_ref") != request.original_request.purpose_ref
            or source.values.get("step_id") != values.get("step_id")
            or source.values.get("input_cursor") != values.get("input_cursor")):
        raise GraphConflict("Compactor lost its original role-request lineage")
    fields = {"model_request", "route", "model_step", "model_outcome", "model_retry_resolution",
              "model_retry_ready", "logical_model_preparation", "completion"} | COMPACTION_RESET_FIELDS | successor_fields
    _transition(preparing, before, source, fields, {"compaction_route"})
    return request


class StoppedCompactionReader:
    def __init__(self, driver: DurableGraphAdapter) -> None:
        self._driver = driver

    async def inspect_compaction_result(self, expected: GraphPosition) -> StoppedCompactionResult:
        return await self._inspect(expected)

    async def _inspect(self, expected: GraphPosition, *, active: bool = False) -> StoppedCompactionResult:
        driver, thread = self._driver, self._driver.identity.graph_thread_id
        _engine(driver)
        if active:
            origin, _ = await _active(driver, driver.identity, "compaction_ready")
            if (driver.identity.graph_version not in {SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION} or origin != expected
                    or expected.next_nodes != ("compaction_ready",) or len(expected.tasks) != 1):
                raise GraphConflict("Active summary inspection requires its original successor route")
        elif (not driver._stopped or driver._active is not None and not driver._active.done()
                or driver.saver.driver_active(thread) or driver.saver.pending(thread) or driver.saver.failures(thread)):
            raise GraphConflict("Compactor inspection requires the original stopped driver")

        async def read() -> StoppedCompactionResult:
            snapshot = await driver._expected(expected)
            result = await self._read_result(expected, snapshot=snapshot)
            latest = await driver._expected(expected)
            if (driver.saver.pending(thread) or driver.saver.failures(thread)
                    or driver._position(latest) != expected):
                raise GraphConflict("Compactor result checkpoint is no longer stable")
            if active:
                origin, _ = await _active(driver, driver.identity, "compaction_ready")
                if origin != expected:
                    raise GraphConflict("Active summary changed during successor verification")
            driver.checkpoint_store_binding()
            return result

        return await read() if active else await driver._owned(read, passive=True)

    async def _read_result(
        self, expected: GraphPosition, *, snapshot: StateSnapshot | None = None,
        historical_route: bool = False,
    ) -> StoppedCompactionResult:
        """Read exact stored lineage, including an original historical root gate.

        This internal helper neither acquires a driver nor proves currentness.
        Its caller must hold the original reader and verify its live boundary
        before and after using these loaded facts.
        """
        driver = self._driver
        _engine(driver)
        try:
            encode_graph_document(expected)
        except (TypeError, ValueError):
            raise GraphConflict("Invalid original compactor position") from None
        if (expected.identity != driver.identity or expected.kind != "boundary" or expected.waits
                or len(expected.next_nodes) != 1 or expected.next_nodes[0] not in _GATES
                or len(expected.tasks) != 1 or expected.tasks[0].node != expected.next_nodes[0]
                or expected.tasks[0].checkpoint_namespace != ""):
            raise GraphConflict("Compactor result lacks its exact original root gate")
        gate = expected.next_nodes[0]
        if historical_route and (driver.identity.graph_version not in {SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
                                 or gate != "compaction_ready"):
            raise GraphConflict("Historical successor route requires its original accepted-summary gate")
        if snapshot is None:
            snapshot = await driver.graph.aget_state({"configurable": {
                "thread_id": driver.identity.graph_thread_id,
                "checkpoint_ns": "", "checkpoint_id": expected.checkpoint_id,
            }}, subgraphs=True)
        if driver._position(snapshot) != expected:
            raise GraphConflict("Compactor facts changed their original root position")
        root = await _record(driver, snapshot)
        if (root.pending_writes and not historical_route or root.metadata.get("parents") != {} or snapshot.interrupts
                or snapshot.tasks[0].interrupts or snapshot.tasks[0].state is not None):
            raise GraphConflict("Compactor result still has unresolved work")
        original = root
        for _ in range(2048):
            source, before = await _previous(driver, original, {})
            if source.next != (gate,):
                break
            _transition(before, original, source, set(), {gate})
            original = before
        else:
            raise GraphConflict("Compactor inert-gate inspection exceeds its bound")
        request = await verify_compactor_origin(driver, source)
        selected_fallback: CompactionFallback | None = None
        if historical_route:
            from devflow.agent.graphs.successor_run import successor

            writes = list(root.pending_writes or ())
            outputs = {channel: value for _, channel, value in writes}
            kind = "successor"
            channels = {"compaction_successor", "branch:to:successor"}
            if driver.identity.graph_version == FALLBACK_GRAPH_VERSION:
                from devflow.agent.graphs.fallback_run import FALLBACK_ROUTE_FIELDS
                selected_kind = outputs.get("compaction_continuation_kind")
                if type(selected_kind) is not str or selected_kind not in {"successor", "fallback"}:
                    raise GraphConflict("Historical continuation lacks its explicit original route")
                kind = selected_kind
                channels = FALLBACK_ROUTE_FIELDS | {"branch:to:" + kind}
            if (len(writes) != len(channels) or set(outputs) != channels
                    or any(task_id != snapshot.tasks[0].id for task_id, _, _ in writes)):
                raise GraphConflict("Historical successor route lacks its complete original writes")
            try:
                if kind == "fallback":
                    from devflow.agent.graphs.fallback_run import fallback
                    selected_fallback = fallback(outputs["compaction_fallback"])
                    if outputs["compaction_successor"] is not None or selected_fallback.result.request != request:
                        raise ValueError("Conflicting fallback selection")
                else:
                    binding = successor(outputs["compaction_successor"])
                    if (binding.compaction != request or driver.identity.graph_version == FALLBACK_GRAPH_VERSION
                            and outputs["compaction_fallback"] is not None):
                        raise ValueError("Conflicting successor selection")
            except (TypeError, ValueError):
                raise GraphConflict("Historical successor route has an invalid original registration") from None
            if outputs["branch:to:" + kind] is not None:
                raise GraphConflict("Historical successor route replaced its original summary")
        task = source.tasks[0]
        if not isinstance(task.state, StateSnapshot):
            raise GraphConflict("Compactor result has no original completed child")
        fields = set(COMPACTION_OUTPUTS.values()) | {"compaction_result_kind"}
        _transition(before, original, source, fields, {gate}, completed_child=True)
        child = task.state
        stored = await _record(driver, child, completed=True)
        parents = {"": before.config["configurable"]["checkpoint_id"]}
        values = child.values
        if (stored.config["configurable"].get("checkpoint_ns") != "compactor:" + task.id
                or stored.metadata.get("parents") != parents
                or set(values) != {"identity", "model_request", "compaction_request", "logical_loop_protocol", *COMPACTION_OUTPUTS}
                or values.get("identity") != asdict(driver.identity)
                or values.get("model_request") != asdict(request.summary_request)
                or values.get("compaction_request") != asdict(request)
                or values.get("logical_loop_protocol") != LOGICAL_RUN_PROTOCOL
                or values.get("model_retry_ready") is not False):
            raise GraphConflict("Compactor child changed its original input binding")
        try:
            prepared = preparation(values["logical_model_preparation"])
            retry = compaction_retry(values["model_retry_resolution"])
            outcome = None if values["model_outcome"] is None else ModelOutcome(**values["model_outcome"])
            if outcome is not None:
                encode_agent_document(outcome)
        except (TypeError, ValueError):
            raise GraphConflict("Compactor retained malformed preparation or results") from None
        if prepared.identity != driver.identity or prepared.request != request.summary_request:
            raise GraphConflict("Compactor receipt belongs to another request")
        previous, prior = await _previous(driver, stored, parents)
        if isinstance(prepared, ModelLoopLimit):
            if (gate != "compaction_limit" or outcome is not None or retry is not None or values["model_step"] is not None
                    or previous.next != ("prepare_model_step",) or stored.metadata.get("step") != 1
                    or prior.metadata.get("step") != 0
                    or previous.values != {"identity": asdict(driver.identity),
                        "model_request": asdict(request.summary_request), "compaction_request": asdict(request)}):
                raise GraphConflict("Compactor limit is not its original preparation refusal")
            _transition(prior, stored, previous, set(COMPACTION_OUTPUTS) | {"logical_loop_protocol"}, set())
        else:
            if (outcome is None or outcome.kind == "retry_wait" or outcome.model_step_id != prepared.step.model_step_id
                    or values["model_step"] != asdict(prepared.step)
                    or (prepared.step.input_ref, prepared.step.input_sha256)
                    != (request.context_ref.artifact_id, request.context_ref.sha256)
                    or gate != ("compaction_ready" if outcome.kind == "accepted" else "compaction_result")
                    or retry is not None and (retry.identity != driver.identity or retry.step != prepared.step)):
                raise GraphConflict("Compactor outcome replaced its original step or input")
            if previous.next == ("request_once",):
                if (retry is not None and retry.disposition != "ready"
                        or previous.values.get("model_outcome") != (asdict(retry.original_outcome) if retry else None)):
                    raise GraphConflict("Compactor request lacks its original retry admission")
                _transition(prior, stored, previous, {"model_outcome", "model_retry_ready"}, set())
            elif previous.next == ("retry_gate",):
                if (retry is None or retry.disposition != "superseded"
                        or previous.values.get("model_outcome") != asdict(retry.original_outcome)
                        or outcome != ModelOutcome(prepared.step.model_step_id, "stale", retry.original_outcome.attempt_id,
                                                   error_code="MODEL_RETRY_SUPERSEDED")):
                    raise GraphConflict("Compactor retry lost its original supersession receipt")
                _transition(prior, stored, previous, {"model_retry_resolution", "model_outcome"}, set())
            else:
                raise GraphConflict("Compactor result did not return from its original model operation")
        outputs = original.checkpoint["channel_values"]
        if (outputs.get("compaction_result_kind") != _GATES[gate]
                or any(outputs.get(target) != values[key] for key, target in COMPACTION_OUTPUTS.items())):
            raise GraphConflict("Compactor wrapper changed its original child output")
        result = StoppedCompactionResult(expected, driver._position(source), request, prepared, outcome, retry)
        if selected_fallback is not None and selected_fallback.result != result:
            raise GraphConflict("Fallback decision replaced its complete original result lineage")
        return result


async def verify_compaction_result_snapshot(
    driver: DurableGraphAdapter, snapshot: StateSnapshot, *, historical_route: bool = False,
) -> StoppedCompactionResult:
    """Prove loaded result lineage under the caller's original live reader.

    This proves neither ownership nor currentness. A historical successor caller
    must additionally prove the complete transition that consumed the route.
    """
    return await StoppedCompactionReader(driver)._read_result(
        driver._position(snapshot), snapshot=snapshot, historical_route=historical_route,
    )
