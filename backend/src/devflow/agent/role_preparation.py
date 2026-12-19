"""Explicit candidate role stop and exact read-only preparation lineage."""

from dataclasses import asdict
from importlib.metadata import version

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import StateSnapshot

from devflow.agent.documents.agent import encode_agent_document
from devflow.agent.consumed_interrupt import _record
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.documents.graph import encode_graph_document
from devflow.agent.graphs.run_graph import RunState, compile_run_graph_variant
from devflow.agent.stopped_boundary import _unstarted_child
from devflow.agent.tool_interrupt_history import _previous, _transition
from devflow.application.workspace_protection.checkpoint import CheckpointSaver
from devflow.agent.ports import AgentRuntime, ModelRoleRequest, RunGraphError
from devflow.agent.state.ports import GraphPosition
from devflow.agent.state.logical_model import LogicalModelRuntime
from devflow.application.models.retry_resolution import ModelRetryResolver
from devflow.agent.state.role_preparation import (
    ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_PROTOCOL, ROLE_PREPARATION_STATE_VERSION,
    StoppedRolePreparation,
)
from devflow.agent.state.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.agent.state.compaction_link import (
    SUCCESSOR_GRAPH_VERSION, SUCCESSOR_PROTOCOL, SUCCESSOR_STATE_VERSION,
)
from devflow.agent.documents.compaction import COMPACTION_RESET_FIELDS
from devflow.agent.state.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_PROTOCOL, FALLBACK_STATE_VERSION


def compile_role_preparation_run_graph(
    runtime: AgentRuntime, saver: CheckpointSaver, *,
    logical_runtime: LogicalModelRuntime, retry_resolver: ModelRetryResolver,
    max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    """Stop after each original role request, before its model child is entered.

    No context service, compactor role or adoption call is added. Runtime must
    explicitly select this graph/state version; existing profiles stay unchanged.
    """
    if (not callable(getattr(logical_runtime, "prepare_logical_model_step", None))
            or not callable(getattr(retry_resolver, "resolve_model_retry", None))):
        raise RunGraphError("Role preparation graph requires logical preparation and retries")
    return compile_run_graph_variant(
        runtime, saver, max_tool_calls=max_tool_calls,
        resolver=retry_resolver, retain_tool_control=True, logical_runtime=logical_runtime,
        stop_after_role=True,
    )


class StoppedRolePreparationReader:
    def __init__(self, driver: DurableGraphAdapter) -> None:
        self._driver = driver

    async def inspect_role_preparation(self, expected: GraphPosition) -> StoppedRolePreparation:
        return await self._inspect(expected, active=False)

    async def _inspect(self, expected: GraphPosition, *, active: bool) -> StoppedRolePreparation:
        driver, thread = self._driver, self._driver.identity.graph_thread_id
        successor = driver.identity.graph_version in {SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
        compaction = driver.identity.graph_version == COMPACTION_GRAPH_VERSION or successor
        target = "compaction_route" if compaction else "model"
        if active:
            if (driver._stopped or driver._active is None or driver._active.done()
                    or not driver.saver.driver_active(thread) or driver.saver.pending(thread) or driver.saver.failures(thread)):
                raise GraphConflict("Role preparation verification requires the original active driver")
        elif (not driver._stopped or driver._active is not None and not driver._active.done()
              or driver.saver.driver_active(thread) or driver.saver.pending(thread) or driver.saver.failures(thread)):
            raise GraphConflict("Role preparation inspection requires the stopped original driver")
        try:
            encode_graph_document(expected)
        except (ValueError, TypeError):
            raise GraphConflict("Invalid original role preparation position") from None
        if (expected.identity != driver.identity or expected.kind != "boundary" or expected.waits
                or expected.next_nodes != (target,) or len(expected.tasks) != 1
                or expected.tasks[0].node != target or expected.tasks[0].checkpoint_namespace != ""
                or (driver.identity.graph_version, driver.identity.state_schema_version)
                    not in {(ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION),
                            (COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION),
                            (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION), (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
                            (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}):
            raise GraphConflict("Role preparation requires its exact original model-entry boundary")
        if any(version(package) != pinned for package, pinned in (
                ("langgraph", "1.2.25"), ("langgraph-checkpoint", "4.3.2"),
                ("langgraph-checkpoint-sqlite", "3.1.3"))):
            raise GraphConflict("Role preparation proof requires the verified graph engine")

        async def read() -> StoppedRolePreparation:
            snapshot = await driver._expected(expected)
            root = await _record(driver, snapshot)
            task = snapshot.tasks[0]
            if (root.pending_writes or snapshot.interrupts or task.interrupts
                    or root.metadata.get("parents") != {}):
                raise GraphConflict("Role preparation has unresolved root work")
            if compaction:
                if task.state is not None:
                    raise GraphConflict("Compaction route must be an unexecuted ordinary task")
            else:
                namespace = "model:" + task.id
                if isinstance(task.state, StateSnapshot):
                    await _unstarted_child(driver, task.state, namespace, root)
                elif task.state is not None:
                    raise GraphConflict("Role preparation child is unresolved")
                if not await driver.saver.namespace_is_unused(thread, namespace):
                    raise GraphConflict("Role preparation model child has already been entered")
            values = snapshot.values
            try:
                request = ModelRoleRequest(**values["model_request"])
                encode_agent_document(request)
            except (ValueError, TypeError, KeyError):
                raise GraphConflict("Role preparation has no complete original request") from None
            cursor = values.get("input_cursor")
            step_id = values.get("step_id")
            if (values.get("role_preparation_protocol") != ROLE_PREPARATION_PROTOCOL
                    or request.role not in {"planner", "actor", "evaluator", "reporter"}
                    or values.get("role") != request.role or values.get("route") != "model"
                    or values.get("trigger_ref") != request.purpose_ref
                    or type(cursor) is not dict or set(cursor) != {"applied_input_seq", "context_revision"}
                    or any(type(value) is not int or value < 0 for value in cursor.values())
                    or step_id is not None and (type(step_id) is not str or not step_id.strip() or len(step_id) > 256)
                    or values.get("model_retry_ready") is not False
                    or any(values.get(key) is not None for key in (
                        "model_step", "model_outcome", "model_retry_resolution", "logical_model_preparation", "completion"))):
                raise GraphConflict("Role preparation changed its original role or retained model state")
            source, before = await _previous(driver, root, {})
            if (source.next != ("prepare_role",) or source.values.get("role") != request.role
                    or source.values.get("trigger_ref") != request.purpose_ref
                    or source.values.get("step_id") != step_id or source.values.get("input_cursor") != cursor):
                raise GraphConflict("Role request did not originate at the exact preparation task")
            fields = {"model_request", "route", "model_step", "model_outcome", "model_retry_resolution",
                      "model_retry_ready", "logical_model_preparation", "completion"}
            if compaction:
                if (any(values.get(key) is not None for key in COMPACTION_RESET_FIELDS - {"compaction_retry_ready"})
                        or values.get("compaction_retry_ready") is not False):
                    raise GraphConflict("Compaction role boundary retained a previous summary")
                fields |= COMPACTION_RESET_FIELDS
            if successor:
                from devflow.agent.graphs.successor_run import SUCCESSOR_RESET_FIELDS

                if (values.get("successor_protocol") != SUCCESSOR_PROTOCOL
                        or any(values.get(key) is not None for key in SUCCESSOR_RESET_FIELDS)):
                    raise GraphConflict("Role preparation retained a previous successor")
                fields |= SUCCESSOR_RESET_FIELDS
            if driver.identity.graph_version == FALLBACK_GRAPH_VERSION:
                from devflow.agent.graphs.fallback_run import FALLBACK_RESET_FIELDS
                if (values.get("compaction_fallback_protocol") != FALLBACK_PROTOCOL
                        or any(values.get(key) is not None for key in FALLBACK_RESET_FIELDS)):
                    raise GraphConflict("Role preparation retained a previous fallback")
                fields |= FALLBACK_RESET_FIELDS
            _transition(before, root, source, fields, {target})
            if root.checkpoint["channel_values"]["model_request"] != asdict(request):
                raise GraphConflict("Role request state differs from its original output")
            origin = driver._position(source)
            latest = await driver._expected(expected)
            if (driver.saver.pending(thread) or driver.saver.failures(thread)
                    or driver._position(latest) != expected):
                raise GraphConflict("Role preparation checkpoint is no longer stable")
            driver.checkpoint_store_binding()
            return StoppedRolePreparation(expected, origin, request, request.purpose_ref, step_id,
                                          cursor["applied_input_seq"], cursor["context_revision"])

        return await read() if active else await driver._owned(read, passive=True)
