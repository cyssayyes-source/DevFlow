"""Read one resource child's original stopped checkpoint without graph writes."""

from dataclasses import asdict
from typing import Literal, cast

from contracts.validation import ContractError
from langgraph.types import StateSnapshot

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.documents.graph import encode_graph_document
from devflow.agent.graphs.resource_graph import ResourceState, decode_decision, decode_operation, decode_state
from devflow.agent.stopped_boundary import inspect_boundary
from devflow.agent.state.ports import GraphPosition
from devflow.agent.state.resource import StoppedResourceFacts
from devflow.agent.state.resource import (
    RESOURCE_GRAPH_PROTOCOL, RESOURCE_GRAPH_VERSION, RESOURCE_STATE_VERSION,
)


class StoppedResourceReader:
    """Optional capability over the actual retained adapter, not a fresh saver."""

    def __init__(self, driver: DurableGraphAdapter) -> None:
        self._driver = driver

    async def inspect_resource_boundary(self, expected: GraphPosition) -> StoppedResourceFacts:
        driver, thread = self._driver, self._driver.identity.graph_thread_id
        if (not driver._stopped or (driver._active is not None and not driver._active.done())
                or driver.saver.driver_active(thread) or driver.saver.pending(thread)
                or driver.saver.failures(thread)):
            raise GraphConflict("Resource inspection requires the stopped original driver and drained writers")
        try:
            encode_graph_document(expected)
        except (TypeError, ValueError):
            raise GraphConflict("Invalid original resource position") from None
        if (expected.identity != driver.identity or expected.waits or expected.kind != "boundary"
                or (driver.identity.graph_version, driver.identity.state_schema_version)
                != (RESOURCE_GRAPH_VERSION, RESOURCE_STATE_VERSION)
                or expected.next_nodes != ("resource",) or len(expected.tasks) != 2
                or expected.tasks[0].node != "resource" or expected.tasks[0].checkpoint_namespace != ""
                or expected.tasks[1].checkpoint_namespace != "resource:" + expected.tasks[0].task_id):
            raise GraphConflict("Resource inspection requires the exact original child path")
        phases: dict[str, Literal["inspect", "execute", "settle", "blocked"]] = {
            "inspect_resource": "inspect", "execute_resource_once": "execute",
            "resource_settled": "settle", "resource_blocked": "blocked",
        }
        if expected.tasks[-1].node not in phases:
            raise GraphConflict("Position is not a resource boundary")

        async def read() -> StoppedResourceFacts:
            await inspect_boundary(driver, expected)
            root = await driver._expected(expected)
            child = root.tasks[0].state
            if not isinstance(child, StateSnapshot):
                raise GraphConflict("Original resource child is unavailable")
            record = await driver.saver.aget_tuple(child.config)
            if record is None:
                raise GraphConflict("Original resource checkpoint is unavailable")
            values = record.checkpoint["channel_values"]
            public = {key: value for key, value in values.items() if key in ResourceState.__annotations__}
            scheduling = {key: value for key, value in values.items() if key not in ResourceState.__annotations__}
            if (public != child.values or scheduling != {"branch:to:" + expected.tasks[-1].node: None}
                    or values.get("resource_protocol") != RESOURCE_GRAPH_PROTOCOL
                    or root.values.get("resource_protocol") != RESOURCE_GRAPH_PROTOCOL
                    or root.values.get("resource_boundary") != values.get("resource_boundary")
                    or child.tasks[0].state is not None
                    or record.metadata.get("source") != "loop"
                    or record.metadata.get("parents") != {"": expected.checkpoint_id}):
                raise GraphConflict("Resource child no longer matches its original parent")
            try:
                boundary, result = decode_state(cast(ResourceState, values))
                decision = (decode_decision(values["resource_decision"])
                            if values.get("resource_decision") is not None else None)
                operation = (decode_operation(values["resource_operation"])
                             if values.get("resource_operation") is not None else None)
            except (ContractError, TypeError, KeyError, ValueError):
                raise GraphConflict("Malformed original resource facts") from None
            if (asdict(boundary.identity) != root.values.get("identity")
                    or (decision is not None and decision.boundary != boundary)
                    or (operation is not None and operation.boundary != boundary)
                    or operation != (decision.operation if decision is not None else None)):
                raise GraphConflict("Resource decision or operation binding changed")
            phase = phases[expected.tasks[-1].node]
            route = values.get("resource_route")
            if phase == "inspect":
                valid = (
                    decision is None and operation is None and result is None and route is None
                    or decision is not None and decision.disposition == "wait" and route == "wait"
                    and (result is None or result.status == "observed")
                    or operation is not None and decision is not None and result is not None
                    and result.operation == operation and result.status == "observed" and route == "wait"
                )
            elif phase == "execute":
                valid = (decision is not None and operation is not None and route == "execute"
                         and operation.sequence == (result.operation.sequence + 1 if result else 1)
                         and (result is None or result.status == "observed"))
            elif phase == "settle":
                valid = (decision is not None and decision.disposition == "settled"
                         and decision.settlement_ref is not None and operation is None and route == "settled"
                         and (result is None or result.status == "observed"))
            else:
                valid = (decision is not None and route == "blocked"
                         and (decision.disposition == "unknown"
                              or result is not None and result.status == "unknown" and result.operation == operation
                              or operation is not None and operation.sequence == (result.operation.sequence + 1 if result else 1)
                              and (result is None or result.status == "observed")))
            if not valid:
                raise GraphConflict("Resource phase contradicts its original operation or result")
            latest = await driver._expected(expected)
            if (driver.saver.pending(thread) or driver.saver.failures(thread)
                    or driver._position(latest) != expected):
                raise GraphConflict("Resource checkpoint is no longer stable")
            driver.checkpoint_store_binding()
            return StoppedResourceFacts(expected, expected.tasks[-1], phase, boundary, decision, operation, result)

        return await driver._owned(read, passive=True)
