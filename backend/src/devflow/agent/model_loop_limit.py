"""Prove a loop refusal from the original stopped model preparation lineage."""

from dataclasses import asdict
from importlib.metadata import version

from langgraph.types import StateSnapshot

from devflow.agent.consumed_interrupt import _plain, _record
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.logical_model import preparation
from devflow.agent.tool_interrupt_history import _previous, _transition
from devflow.runtime.ports.graph import GraphPosition
from devflow.runtime.ports.logical_model import (
    LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_PROTOCOL, LOGICAL_RUN_STATE_VERSION,
    ModelLoopLimit, StoppedModelLoopLimit,
)
from devflow.runtime.ports.role_preparation import ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION
from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.runtime.ports.compaction_link import SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION


class StoppedModelLoopReader:
    def __init__(self, driver: DurableGraphAdapter) -> None:
        self._driver = driver

    async def inspect_model_loop_limit(self, expected: GraphPosition) -> StoppedModelLoopLimit:
        driver, thread = self._driver, self._driver.identity.graph_thread_id
        if driver.identity.graph_version == FALLBACK_GRAPH_VERSION and expected.next_nodes == ("fallback_limit",):
            from devflow.agent.fallback_boundary import inspect_fallback_limit
            return await inspect_fallback_limit(driver, expected)
        if (driver.identity.graph_version in {SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
                and expected.next_nodes == ("successor_limit",)):
            from devflow.agent.successor_boundary import inspect_successor_limit
            return await inspect_successor_limit(driver, expected)
        if (not driver._stopped or driver._active is not None and not driver._active.done()
                or driver.saver.driver_active(thread) or driver.saver.pending(thread)
                or driver.saver.failures(thread)):
            raise GraphConflict("Loop limit inspection requires the stopped original driver")
        try:
            encode_graph_document(expected)
        except (ValueError, TypeError):
            raise GraphConflict("Invalid original loop limit position") from None
        if (expected.identity != driver.identity or expected.kind != "boundary" or expected.waits
                or expected.next_nodes != ("loop_limit_gate",) or len(expected.tasks) != 1
                or expected.tasks[0].node != "loop_limit_gate" or expected.tasks[0].checkpoint_namespace != ""
                or (driver.identity.graph_version, driver.identity.state_schema_version) not in {
                    (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                    (ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION),
                    (COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION),
                    (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION), (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
                    (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}):
            raise GraphConflict("Loop limit requires its exact original root gate")
        if any(version(package) != pinned for package, pinned in (
                ("langgraph", "1.2.25"), ("langgraph-checkpoint", "4.3.2"),
                ("langgraph-checkpoint-sqlite", "3.1.3"))):
            raise GraphConflict("Loop limit proof requires the verified graph engine")

        async def read() -> StoppedModelLoopLimit:
            snapshot = await driver._expected(expected)
            root = await _record(driver, snapshot)
            if (root.pending_writes or snapshot.interrupts or snapshot.tasks[0].interrupts
                    or snapshot.tasks[0].state is not None or root.metadata.get("parents") != {}):
                raise GraphConflict("Loop limit root has unresolved work")
            values = root.checkpoint["channel_values"]
            try:
                limit = preparation(values.get("logical_model_preparation"))
            except ValueError:
                raise GraphConflict("Loop limit lacks its complete refusal receipt") from None
            if (not isinstance(limit, ModelLoopLimit) or limit.identity != driver.identity
                    or asdict(limit.request) != values.get("model_request")
                    or values.get("role") != limit.request.role
                    or values.get("logical_loop_protocol") != LOGICAL_RUN_PROTOCOL
                    or values.get("route") != "loop_limit" or values.get("completion") is not None
                    or any(values.get(key) is not None for key in ("model_step", "model_outcome", "model_retry_resolution"))
                    or values.get("model_retry_ready") is not False):
                raise GraphConflict("Loop limit conflicts with original request or retained results")

            original = root
            # Only inert gate transitions may intervene after the original refusal.
            for _ in range(2048):
                source, before = await _previous(driver, original, {})
                if source.next != ("loop_limit_gate",):
                    break
                _transition(before, original, source, set(), {"loop_limit_gate"})
                original = before
            else:
                raise GraphConflict("Loop limit lineage exceeds its bounded inspection size")
            task = source.tasks[0]
            if (source.next != ("model",) or not isinstance(task.state, StateSnapshot)
                    or source.values.get("logical_model_preparation") is not None
                    or source.values.get("completion") is not None
                    or source.values.get("logical_loop_protocol") != LOGICAL_RUN_PROTOCOL):
                raise GraphConflict("Loop refusal did not return from its original model wrapper")
            fields = {"model_step", "model_outcome", "model_retry_resolution", "model_retry_ready",
                      "logical_model_preparation", "route"}
            _transition(before, original, source, fields, {"loop_limit_gate"}, completed_child=True)
            child = task.state
            completed = await _record(driver, child, completed=True)
            parents = {"": before.config["configurable"]["checkpoint_id"]}
            namespace = "model:" + task.id
            if (completed.config["configurable"].get("checkpoint_ns") != namespace
                    or completed.metadata.get("parents") != parents
                    or completed.metadata.get("step") != 1
                    or child.values != {"identity": asdict(driver.identity), "model_request": asdict(limit.request),
                        "logical_loop_protocol": LOGICAL_RUN_PROTOCOL, "logical_model_preparation": asdict(limit),
                        "model_step": None, "model_outcome": None, "model_retry_ready": False,
                        "model_retry_resolution": None}
                    or source.values.get("model_request") != asdict(limit.request)):
                raise GraphConflict("Loop refusal changed its completed child binding")
            preparing, prepared_from = await _previous(driver, completed, parents)
            if (preparing.next != ("prepare_model_step",) or prepared_from.metadata.get("step") != 0
                    or preparing.values != {"identity": asdict(driver.identity), "model_request": asdict(limit.request)}):
                raise GraphConflict("Loop refusal is not the original preparation result")
            child_fields = (fields - {"route"}) | {"logical_loop_protocol"}
            _transition(prepared_from, completed, preparing, child_fields, set())
            if any(_plain(original.checkpoint["channel_values"].get(key)) != _plain(child.values.get(key))
                   for key in fields - {"route"}):
                raise GraphConflict("Model wrapper changed its original refusal")
            latest = await driver._expected(expected)
            if (driver.saver.pending(thread) or driver.saver.failures(thread)
                    or driver._position(latest) != expected):
                raise GraphConflict("Loop refusal checkpoint is no longer stable")
            driver.checkpoint_store_binding()
            return StoppedModelLoopLimit(expected, expected.tasks[0], limit)

        return await driver._owned(read, passive=True)
