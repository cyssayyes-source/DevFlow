"""Candidate durable driver for a serial, explicitly bounded RunGraph.

The compiler must provide input_sync, completion_boundary and completion_gate
nodes, durable identity/input_cursor channels, and static operation boundaries.
Runtime owns persistent admission, epoch takeover, and every business mutation.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict
from typing import Any, Literal, TypeVar, cast

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot

from devflow.agent.documents.agent import encode_agent_document
from devflow.agent.nodes.dispatch import graph_dispatch, require_dispatch_position
from devflow.agent.documents.graph import encode_graph_document
from devflow.application.workspace_protection.checkpoint import CheckpointSaver
from devflow.agent.ports import ModelOutcome, ModelRoleRequest, PreparedModelStep, WaitConsumption, WaitEntry
from devflow.application.workspace_protection.checkpoint import CheckpointStoreBinding
from devflow.agent.state.controlled_run import (
    CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_PROTOCOL, CONTROLLED_RUN_STATE_VERSION,
)
from devflow.agent.state.ports import (
    AppliedInputs, DrainEvidence, GraphIdentity, GraphPosition, InputBatch,
    ResumeIntent, TaskPosition, WaitBinding, WaitEvidence, WaitPosition,
)
from devflow.agent.state.graph_recovery import HUMAN_WAIT_MARKER, UnenteredWaitProof
from devflow.agent.state.graph_boundary import StoppedBoundaryFacts
from devflow.agent.state.graph_continuation import CompletionContinuationProof
from devflow.application.models.retry_resolution import (
    RETRY_RESOLUTION_GRAPH_VERSION, RETRY_RESOLUTION_STATE_VERSION,
)
from devflow.agent.state.tool_control import TOOL_CONTROL_GRAPH_VERSION, TOOL_CONTROL_STATE_VERSION
from devflow.agent.state.logical_model import (
    LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION, LOGICAL_RUN_PROTOCOL,
    PreparedLogicalModel,
)
from devflow.agent.state.role_preparation import (
    ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION, ROLE_PREPARATION_PROTOCOL,
)
from devflow.agent.state.compaction_boundary import (
    COMPACTION_GRAPH_VERSION, COMPACTION_PROTOCOL, COMPACTION_STATE_VERSION, StoppedCompactionResult,
)
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.compaction_link import (
    PreparedCompactionLink, StoppedCompactionLink, SUCCESSOR_GRAPH_VERSION,
    SUCCESSOR_PROTOCOL, SUCCESSOR_STATE_VERSION,
)
from devflow.agent.state.compaction_successor import CompactionSuccessor
from devflow.agent.state.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_PROTOCOL, ADOPTED_STATE_VERSION
from devflow.agent.state.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_PROTOCOL, FALLBACK_STATE_VERSION, CompactionFallback, PreparedCompactionFallback,
)


T = TypeVar("T")


class GraphConflict(ValueError):
    """The supplied cursor or operation does not match durable graph facts."""


class DurableGraphAdapter:
    def __init__(self, graph: CompiledStateGraph[Any, Any, Any, Any], saver: CheckpointSaver, identity: GraphIdentity, *, recursion_limit: int = 64) -> None:
        if type(recursion_limit) is not int or recursion_limit < 1:
            raise ValueError("Invalid recursion limit")
        if cast(Any, graph.checkpointer) is not saver:
            raise ValueError("Graph must use the tracked checkpoint store")
        resolved_retry = "model_retry_resolution" in graph.channels
        controlled = "controlled_run_protocol" in graph.channels
        logical = "logical_loop_protocol" in graph.channels
        role_preparation = "role_preparation_protocol" in graph.channels
        compaction = "compaction_protocol" in graph.channels
        successor = "successor_protocol" in graph.channels
        adopted = "compaction_adopted_protocol" in graph.channels
        fallback = "compaction_fallback_protocol" in graph.channels
        logical_version = FALLBACK_STATE_VERSION if fallback else ADOPTED_STATE_VERSION if adopted else SUCCESSOR_STATE_VERSION if successor else COMPACTION_STATE_VERSION if compaction else ROLE_PREPARATION_STATE_VERSION if role_preparation else LOGICAL_RUN_STATE_VERSION
        if (fallback != (identity.graph_version == FALLBACK_GRAPH_VERSION)
                or fallback and (identity.state_schema_version != FALLBACK_STATE_VERSION or not adopted)):
            raise GraphConflict("Fallback compiler and graph version do not match")
        if (adopted != (identity.graph_version in {ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION})
                or adopted and (identity.state_schema_version != logical_version or not successor)):
            raise GraphConflict("Adopted successor compiler and graph version do not match")
        if (successor != (identity.graph_version in {SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION})
                or successor and (identity.state_schema_version != logical_version or not compaction)):
            raise GraphConflict("Successor compiler and graph version do not match")
        if (compaction != (identity.graph_version in {COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION})
                or compaction and (identity.state_schema_version != logical_version or not role_preparation)):
            raise GraphConflict("Compaction compiler and graph version do not match")
        if (role_preparation != (identity.graph_version in {ROLE_PREPARATION_GRAPH_VERSION, COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION})
                or role_preparation and (identity.state_schema_version != logical_version or not logical)):
            raise GraphConflict("Role preparation compiler and graph version do not match")
        if (logical != (identity.graph_version in {LOGICAL_RUN_GRAPH_VERSION, ROLE_PREPARATION_GRAPH_VERSION, COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION})
                or logical and (identity.state_schema_version != logical_version
                                or not controlled or "logical_model_preparation" not in graph.channels)):
            raise GraphConflict("Logical loop compiler and graph version do not match")
        if (controlled != (identity.graph_version in {CONTROLLED_RUN_GRAPH_VERSION, LOGICAL_RUN_GRAPH_VERSION, ROLE_PREPARATION_GRAPH_VERSION, COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION})
                or controlled and (identity.state_schema_version != (logical_version if logical else CONTROLLED_RUN_STATE_VERSION)
                                   or not resolved_retry or "tool_control_protocol" not in graph.channels)):
            raise GraphConflict("Controlled compiler and graph version do not match")
        if not controlled and (resolved_retry != (identity.graph_version == RETRY_RESOLUTION_GRAPH_VERSION)
                or resolved_retry and identity.state_schema_version != RETRY_RESOLUTION_STATE_VERSION):
            raise GraphConflict("Retry resolution compiler and graph version do not match")
        retained_tools = "tool_control_protocol" in graph.channels
        if not controlled and (retained_tools != (identity.graph_version == TOOL_CONTROL_GRAPH_VERSION)
                or retained_tools and identity.state_schema_version != TOOL_CONTROL_STATE_VERSION):
            raise GraphConflict("Tool control compiler and graph version do not match")
        self.graph = graph
        self.saver = saver
        self._original_saver = saver
        self._store_binding = CheckpointStoreBinding(saver.store_path, saver.store_instance_id)
        self.identity = identity
        self.config: RunnableConfig = {"configurable": {"thread_id": identity.graph_thread_id}, "recursion_limit": recursion_limit}
        self._active: asyncio.Task[Any] | None = None
        self._stopped = False
        self._checkpoint_id: str | None = None

    def checkpoint_store_binding(self) -> CheckpointStoreBinding:
        """Read the original store identity without inspecting checkpoint payloads."""
        saver = self._original_saver
        if (self.saver is not saver or cast(Any, self.graph.checkpointer) is not saver
                or CheckpointStoreBinding(saver.store_path, saver.store_instance_id) != self._store_binding):
            raise GraphConflict("Graph checkpoint store binding changed")
        saver.require_open()
        return self._store_binding

    async def _owned(self, action: Callable[[], Awaitable[T]], *, passive: bool = False) -> T:
        if self._stopped and not passive:
            raise GraphConflict("Driver has been stopped; runtime must coordinate a new owner")
        self.checkpoint_store_binding()
        saver, thread = self.saver, self.identity.graph_thread_id
        saver.acquire_driver(thread)

        async def run() -> T:
            try:
                return await action()
            finally:
                try:
                    await saver.drain(thread)
                finally:
                    saver.release_driver(thread)

        task = asyncio.create_task(run())
        self._active = task

        def finished(done: asyncio.Task[Any]) -> None:
            if self._active is done:
                self._active = None
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            self._stopped = True
            raise

    async def _snapshot(self) -> StateSnapshot:
        await self.saver.drain(self.identity.graph_thread_id)
        if self.saver.failures(self.identity.graph_thread_id):
            raise GraphConflict("Checkpoint write failure requires recovery")
        snapshot = await self.graph.aget_state(self.config, subgraphs=True)
        if not snapshot.config.get("configurable", {}).get("checkpoint_id"):
            raise GraphConflict("Graph has no durable checkpoint")
        if snapshot.values.get("identity") != asdict(self.identity):
            raise GraphConflict("Run, thread, epoch or graph version does not match")
        if (self.identity.graph_version in {CONTROLLED_RUN_GRAPH_VERSION, LOGICAL_RUN_GRAPH_VERSION, ROLE_PREPARATION_GRAPH_VERSION, COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
                and snapshot.values.get("controlled_run_protocol") != CONTROLLED_RUN_PROTOCOL):
            raise GraphConflict("Controlled checkpoint lacks its original protocol marker")
        if (self.identity.graph_version in {LOGICAL_RUN_GRAPH_VERSION, ROLE_PREPARATION_GRAPH_VERSION, COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
                and snapshot.values.get("logical_loop_protocol") != LOGICAL_RUN_PROTOCOL):
            raise GraphConflict("Logical checkpoint lacks its original protocol marker")
        if (self.identity.graph_version in {ROLE_PREPARATION_GRAPH_VERSION, COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
                and snapshot.values.get("role_preparation_protocol") != ROLE_PREPARATION_PROTOCOL):
            raise GraphConflict("Role preparation checkpoint lacks its original protocol marker")
        if (self.identity.graph_version in {COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
                and snapshot.values.get("compaction_protocol") != COMPACTION_PROTOCOL):
            raise GraphConflict("Compaction checkpoint lacks its original protocol marker")
        if (self.identity.graph_version in {SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
                and snapshot.values.get("successor_protocol") != SUCCESSOR_PROTOCOL):
            raise GraphConflict("Successor checkpoint lacks its original protocol marker")
        if (self.identity.graph_version in {ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}
                and snapshot.values.get("compaction_adopted_protocol") != ADOPTED_PROTOCOL):
            raise GraphConflict("Adopted successor checkpoint lacks its original protocol marker")
        if (self.identity.graph_version == FALLBACK_GRAPH_VERSION
                and snapshot.values.get("compaction_fallback_protocol") != FALLBACK_PROTOCOL):
            raise GraphConflict("Fallback checkpoint lacks its original protocol marker")
        self._checkpoint_id = snapshot.config["configurable"]["checkpoint_id"]
        return snapshot

    def position_from_snapshot(self, snapshot: StateSnapshot) -> GraphPosition:
        """Project a loaded snapshot without claiming it is the current checkpoint."""
        tasks: list[TaskPosition] = []
        waits: list[WaitPosition] = []

        def walk(current: StateSnapshot) -> None:
            cfg = current.config["configurable"]
            namespace = cfg.get("checkpoint_ns", "")
            checkpoint_id = cfg.get("checkpoint_id")
            if checkpoint_id is None:
                if current.tasks or current.interrupts:
                    raise GraphConflict("Active child position has no durable checkpoint")
                return
            if len(current.tasks) > 1 or len(current.next) > 1:
                raise GraphConflict("RunGraph must remain serial")
            for task in current.tasks:
                if task.error is not None:
                    raise GraphConflict("Failed graph task requires runtime reconciliation")
                tasks.append(TaskPosition(task.id, task.name, namespace, checkpoint_id))
                if isinstance(task.state, StateSnapshot):
                    walk(task.state)
                    continue
                for item in task.interrupts:
                    value = item.value
                    if not isinstance(value, dict) or set(value) != {"kind", "wait_id", "revision"}:
                        raise GraphConflict("Interrupt does not contain a typed wait binding")
                    binding = WaitBinding(**value)
                    waits.append(WaitPosition(binding, item.id, checkpoint_id, namespace, task.id))

        walk(snapshot)
        if len(waits) > 1:
            raise GraphConflict("Serial RunGraph cannot have multiple blocking waits")
        if not snapshot.next:
            raise GraphConflict("Nonterminal RunGraph lost its resumable root position")
        kind: Literal["human_wait", "completion_candidate", "boundary"] = "human_wait" if waits else "completion_candidate" if snapshot.values.get("boundary_kind") == "completion_candidate" else "boundary"
        return GraphPosition(self.identity, snapshot.config["configurable"]["checkpoint_id"], snapshot.next, tuple(tasks), tuple(waits), kind)

    async def _expected(self, expected: GraphPosition) -> StateSnapshot:
        current = await self._snapshot()
        if self.position_from_snapshot(current) != expected:
            raise GraphConflict("Stale or mismatched graph position")
        return current

    def _require_drained(self) -> None:
        thread = self.identity.graph_thread_id
        if self.saver.pending(thread) or self.saver.failures(thread):
            raise GraphConflict("Checkpoint inspection requires drained writers without failures")

    async def active_checkpoint(self, expected: GraphPosition) -> StateSnapshot:
        """Read inside the original dispatch without acquiring a second driver."""
        try:
            origin = require_dispatch_position(self.identity)
        except ValueError:
            raise GraphConflict("Checkpoint verification requires the original dispatch") from None
        if origin != expected:
            raise GraphConflict("Checkpoint verification changed its dispatch position")
        owner = self._active
        thread = self.identity.graph_thread_id
        if self._stopped or owner is None or owner.done() or not self.saver.driver_active(thread):
            raise GraphConflict("Checkpoint verification requires the original active driver")
        self.checkpoint_store_binding()
        self._require_drained()
        snapshot = await self._expected(expected)
        if self._stopped or self._active is not owner or owner.done() or not self.saver.driver_active(thread):
            raise GraphConflict("Driver stopped during checkpoint verification")
        self._require_drained()
        self.checkpoint_store_binding()
        return snapshot

    async def read_active_checkpoint(
        self, expected: GraphPosition, read: Callable[[StateSnapshot], Awaitable[T]],
    ) -> T:
        """Keep role evidence bound to the active dispatch across asynchronous reads."""
        owner = self._active
        snapshot = await self.active_checkpoint(expected)
        result = await read(snapshot)
        if self._active is not owner:
            raise GraphConflict("Checkpoint owner changed during verification")
        await self.active_checkpoint(expected)
        return result

    async def read_stopped_checkpoint(
        self, expected: GraphPosition, read: Callable[[StateSnapshot], Awaitable[T]],
    ) -> T:
        """Read evidence at an exact position under exclusive, passive ownership."""
        if not isinstance(expected, GraphPosition) or expected.identity != self.identity:
            raise GraphConflict("Checkpoint inspection requires the original graph position")
        return await self._read_stopped_checkpoint(expected, read)

    async def _read_stopped_checkpoint(
        self, expected: GraphPosition | None, read: Callable[[StateSnapshot], Awaitable[T]],
    ) -> T:
        thread = self.identity.graph_thread_id
        if (not self._stopped or (self._active is not None and not self._active.done())
                or self.saver.driver_active(thread)):
            raise GraphConflict("Inspection requires the stopped original driver and drained writers")
        self._require_drained()

        async def action() -> T:
            # Continuation recovery discovers the current position from the stored history.
            if expected is None:
                snapshot = await self._snapshot()
                position = self.position_from_snapshot(snapshot)
            else:
                snapshot = await self._expected(expected)
                position = expected
            self.checkpoint_store_binding()
            self._require_drained()
            result = await read(snapshot)
            self.checkpoint_store_binding()
            self._require_drained()
            await self._expected(position)
            self._require_drained()
            self.checkpoint_store_binding()
            return result

        return await self._owned(action, passive=True)

    async def start(self, initial: Mapping[str, Any]) -> GraphPosition:
        payload = json.loads(json.dumps(dict(initial), allow_nan=False))
        if payload.get("identity") != asdict(self.identity):
            raise GraphConflict("Initial identity does not match driver")

        async def action() -> GraphPosition:
            if not await self.saver.thread_is_unused(self.identity.graph_thread_id):
                raise GraphConflict("Existing thread must resume its durable position")
            await self.graph.ainvoke(payload, self.config, durability="sync")
            return self.position_from_snapshot(await self._snapshot())

        return await self._owned(action)

    async def inspect(self) -> GraphPosition:
        return await self._owned(self._inspect, passive=True)

    async def _inspect(self) -> GraphPosition:
        return self.position_from_snapshot(await self._snapshot())

    async def advance(self, expected: GraphPosition, *, continuation_id: str | None = None) -> GraphPosition:
        async def action() -> GraphPosition:
            snapshot = await self._expected(expected)
            if expected.waits:
                raise GraphConflict("A real interrupt requires the matching resume intent")
            if expected.kind == "completion_candidate":
                if not continuation_id or snapshot.next != ("completion_gate",):
                    raise GraphConflict("Completion continuation requires a stable ID and gate")
                if snapshot.values.get("continuation_id") == continuation_id:
                    raise GraphConflict("Continuation has already been consumed")
                await self.graph.aupdate_state(self.config, {"continuation_id": continuation_id, "completion": None, "boundary_kind": "boundary"}, as_node="completion_boundary")
            elif continuation_id is not None:
                raise GraphConflict("Continuation ID is only valid at completion boundary")
            with graph_dispatch(expected):
                await self.graph.ainvoke(None, self.config, durability="sync")
            return self.position_from_snapshot(await self._snapshot())

        return await self._owned(action)

    async def resume(self, expected: GraphPosition, intent: ResumeIntent) -> GraphPosition:
        async def action() -> GraphPosition:
            await self._expected(expected)
            if expected.waits != (intent.target,):
                raise GraphConflict("Intent does not target the original namespace/task/interrupt")
            with graph_dispatch(expected):
                await self.graph.ainvoke(Command(resume={intent.target.interrupt_id: asdict(intent)}), self.config, durability="sync")
            position = self.position_from_snapshot(await self._snapshot())
            if intent.target in position.waits:
                raise GraphConflict("Wait consumption has not been durably established")
            return position

        return await self._owned(action)

    async def apply_inputs(self, expected: GraphPosition, batch: InputBatch) -> AppliedInputs:
        document = {**asdict(batch), "input_ids": list(batch.input_ids)}

        async def action() -> AppliedInputs:
            snapshot = await self._expected(expected)
            values = snapshot.values
            if values.get("input_batch") == document:
                return AppliedInputs(batch, self.position_from_snapshot(snapshot))
            self._validate_batch(batch)
            if expected.waits or snapshot.next != ("input_sync",):
                raise GraphConflict("Input batch may only replace the input_sync control node")
            cursor = values.get("input_cursor")
            old = {"applied_input_seq": batch.expected_applied_input_seq, "context_revision": batch.previous_context_revision}
            if cursor != old:
                raise GraphConflict("Input batch does not extend the durable input cursor")
            await self.graph.aupdate_state(self.config, {
                "input_batch": document,
                "input_cursor": {"applied_input_seq": batch.to_seq, "context_revision": batch.context_revision},
            }, as_node="input_sync")
            stored = await self._snapshot()
            if stored.values.get("input_batch") != document:
                raise GraphConflict("Input checkpoint could not be verified")
            return AppliedInputs(batch, self.position_from_snapshot(stored))

        return await self._owned(action)

    def _validate_batch(self, batch: InputBatch) -> None:
        numbers = (batch.execution_epoch, batch.expected_applied_input_seq, batch.from_seq, batch.to_seq, batch.previous_context_revision, batch.context_revision)
        if any(type(value) is not int or value < 0 for value in numbers):
            raise GraphConflict("Invalid batch counters")
        digest = hashlib.sha256(json.dumps(list(batch.input_ids), ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
        if (batch.execution_epoch != self.identity.execution_epoch or not batch.batch_id or not batch.inputs_ref
            or batch.from_seq != batch.expected_applied_input_seq + 1 or batch.to_seq < batch.from_seq
            or batch.context_revision != batch.previous_context_revision + 1
            or len(batch.input_ids) != batch.to_seq - batch.from_seq + 1 or len(set(batch.input_ids)) != len(batch.input_ids)
            or any(not isinstance(item, str) or not item for item in batch.input_ids) or batch.input_ids_hash != digest):
            raise GraphConflict("Input batch identity, range, epoch or digest is invalid")

    async def inspect_wait(self, binding: WaitBinding) -> WaitEvidence:
        async def action() -> WaitEvidence:
            snapshot = await self._snapshot()
            position = self.position_from_snapshot(snapshot)
            for target in position.waits:
                if target.binding == binding:
                    return WaitEvidence(binding, "entered", position, target)
            receipts: set[str] = set()

            def inspect_receipts(current: StateSnapshot) -> None:
                receipt = current.values.get("wait_consumption")
                if isinstance(receipt, dict) and receipt.get("binding") == asdict(binding):
                    intent_id = receipt.get("intent_id")
                    if not isinstance(intent_id, str) or not intent_id:
                        raise GraphConflict("Malformed durable wait-consumption receipt")
                    receipts.add(intent_id)
                for task in current.tasks:
                    if isinstance(task.state, StateSnapshot):
                        inspect_receipts(task.state)

            inspect_receipts(snapshot)
            if len(receipts) > 1:
                raise GraphConflict("Conflicting durable wait-consumption receipts")
            if receipts:
                return WaitEvidence(binding, "consumed", position, intent_id=receipts.pop())
            # Absence of an interrupt does not prove that dispatch never entered it.
            return WaitEvidence(binding, "unverified", position)

        return await self._owned(action, passive=True)

    async def verify_prepared_step(self, identity: GraphIdentity, step: PreparedModelStep) -> None:
        """Verify the current model dispatch inside this adapter's active segment.

        Runtime uses this as ModelGateway's checkpoint callback. It is not an
        admission decision and cannot authorize a standalone or historical call.
        """
        await self._verify_model_checkpoint(identity, step)

    async def verify_model_retry(self, identity: GraphIdentity, step: PreparedModelStep,
                                 outcome: ModelOutcome) -> GraphPosition:
        """Bind retry resolution to the original active leaf and durable values."""
        if (identity.graph_version, identity.state_schema_version) not in {
                (CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION),
                (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                (ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION),
                (COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION),
                (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION), (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
                (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}:
            raise GraphConflict("Retry verification requires the controlled graph")
        return await self._verify_model_checkpoint(identity, step, outcome=outcome)

    async def verify_compaction_route(self, identity: GraphIdentity, original_request: ModelRoleRequest) -> GraphPosition:
        from devflow.agent.compaction_boundary import verify_compaction_route

        return await verify_compaction_route(self, identity, original_request)

    async def verify_compaction_preparation(self, identity: GraphIdentity, request: CompactionRequest) -> GraphPosition:
        from devflow.agent.compaction_boundary import verify_compaction_preparation

        return await verify_compaction_preparation(self, identity, request)

    async def verify_compaction_step(
        self, identity: GraphIdentity, request: CompactionRequest, step: PreparedModelStep, *,
        outcome: ModelOutcome | None = None,
    ) -> GraphPosition:
        from devflow.agent.documents.compaction import compaction_request

        binding = compaction_request(asdict(request))
        if ((identity.graph_version, identity.state_schema_version) not in {
                (COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION), (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION),
                (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION), (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)}
                or binding.identity != identity or binding.summary_request.role != step.role):
            raise GraphConflict("Compactor verification requires its original request and version")
        return await self._verify_model_checkpoint(identity, step, outcome=outcome, compaction=binding)

    async def inspect_compaction_result(self, expected: GraphPosition) -> StoppedCompactionResult:
        from devflow.agent.compaction_boundary import StoppedCompactionReader

        return await StoppedCompactionReader(self).inspect_compaction_result(expected)

    async def verify_successor_route(self, identity: GraphIdentity, request: CompactionRequest) -> GraphPosition:
        from devflow.agent.successor_boundary import verify_successor_route
        return await verify_successor_route(self, identity, request)

    async def verify_successor_preparation(self, identity: GraphIdentity, successor: CompactionSuccessor) -> GraphPosition:
        from devflow.agent.successor_boundary import verify_successor_preparation
        return await verify_successor_preparation(self, identity, successor)

    async def inspect_compaction_link(self, expected: GraphPosition) -> StoppedCompactionLink:
        from devflow.agent.successor_boundary import inspect_compaction_link
        return await inspect_compaction_link(self, expected)

    async def verify_successor_adoption(self, identity: GraphIdentity, link: PreparedCompactionLink) -> GraphPosition:
        from devflow.agent.successor_boundary import verify_successor_adoption
        return await verify_successor_adoption(self, identity, link)

    async def verify_successor_step(self, identity: GraphIdentity, link: PreparedCompactionLink, *,
                                    outcome: ModelOutcome | None = None) -> GraphPosition:
        from devflow.agent.successor_execution_boundary import verify_successor_step
        return await verify_successor_step(self, identity, link, outcome=outcome)

    async def verify_compaction_continuation(self, identity: GraphIdentity, request: CompactionRequest) -> GraphPosition:
        from devflow.agent.fallback_boundary import verify_compaction_continuation
        return await verify_compaction_continuation(self, identity, request)

    async def verify_fallback_preparation(self, identity: GraphIdentity, fallback: CompactionFallback) -> GraphPosition:
        from devflow.agent.fallback_boundary import verify_fallback_preparation
        return await verify_fallback_preparation(self, identity, fallback)

    async def verify_fallback_step(self, identity: GraphIdentity, prepared: PreparedCompactionFallback, *,
                                   outcome: ModelOutcome | None = None) -> GraphPosition:
        from devflow.agent.fallback_boundary import verify_fallback_step
        return await verify_fallback_step(self, identity, prepared, outcome=outcome)

    async def _verify_model_checkpoint(self, identity: GraphIdentity, step: PreparedModelStep, *,
                                       outcome: ModelOutcome | None = None,
                                       compaction: CompactionRequest | None = None) -> GraphPosition:
        thread = self.identity.graph_thread_id
        if (identity != self.identity or self._stopped or self._active is None or self._active.done()
                or not self.saver.driver_active(thread)):
            raise GraphConflict("Model checkpoint verification requires its active driver")
        try:
            encode_graph_document(identity)
            encode_agent_document(step)
            if outcome is not None:
                encode_agent_document(outcome)
                if outcome.kind != "retry_wait" or outcome.model_step_id != step.model_step_id:
                    raise ValueError("Invalid retry outcome")
            origin = require_dispatch_position(identity)
            encode_graph_document(origin)
        except (ValueError, TypeError):
            raise GraphConflict("Model request lacks its verified dispatch origin") from None
        if (origin.kind != "boundary" or origin.waits or not origin.tasks
                or origin.tasks[-1].node != ("request_once" if outcome is None else "retry_gate")):
            raise GraphConflict("Model operation is not at its original task")
        snapshot = await self._snapshot()
        if self.position_from_snapshot(snapshot) != origin:
            raise GraphConflict("Model dispatch checkpoint changed after segment admission")
        current = snapshot
        for index, expected in enumerate(origin.tasks):
            if (current.values.get("identity") != asdict(identity)
                    or current.interrupts or len(current.tasks) != 1 or current.next != (expected.node,)
                    or current.tasks[0].id != expected.task_id or current.tasks[0].error is not None
                    or current.tasks[0].interrupts):
                raise GraphConflict("Model checkpoint has another pending task or interrupt")
            stored = await self.saver.aget_tuple(current.config)
            if stored is None:
                raise GraphConflict("Prepared model checkpoint is missing")
            config = stored.config["configurable"]
            if (config.get("thread_id") != thread
                    or config.get("checkpoint_ns", "") != expected.checkpoint_namespace
                    or config.get("checkpoint_id") != expected.checkpoint_id
                    or stored.checkpoint["channel_values"].get("identity") != asdict(identity)):
                raise GraphConflict("Prepared model checkpoint identity changed")
            if (compaction is not None and index < len(origin.tasks) - 1
                    and list(stored.pending_writes or ()) not in ([], [(current.tasks[0].id, "__interrupt__", ())])):
                raise GraphConflict("Compactor ancestor has foreign or noncanonical static writes")
            for _, channel, value in stored.pending_writes or ():
                # An empty ancestor interrupt is LangGraph's static child stop.
                if index < len(origin.tasks) - 1 and channel == "__interrupt__" and not value:
                    continue
                raise GraphConflict("Model request already has unconsumed task writes")
            task = current.tasks[0]
            if index < len(origin.tasks) - 1:
                if not isinstance(task.state, StateSnapshot):
                    raise GraphConflict("Prepared model ancestry is unresolved")
                current = task.state
                continue
            values = stored.checkpoint["channel_values"]
            try:
                request = ModelRoleRequest(**values["model_request"])
                encode_agent_document(request)
            except (KeyError, ValueError, TypeError):
                raise GraphConflict("Prepared model request is missing or invalid") from None
            if (task.state is not None or values.get("identity") != asdict(identity)
                    or values.get("model_step") != asdict(step)
                    or outcome is not None and values.get("model_outcome") != asdict(outcome)
                    or (request.request_id, request.role) != (step.request_id, step.role)):
                raise GraphConflict("Prepared model request does not match its original step")
            if identity.graph_version in {LOGICAL_RUN_GRAPH_VERSION, ROLE_PREPARATION_GRAPH_VERSION, COMPACTION_GRAPH_VERSION, SUCCESSOR_GRAPH_VERSION, ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION}:
                from devflow.agent.logical_model import preparation

                try:
                    prepared = preparation(values.get("logical_model_preparation"))
                except ValueError:
                    raise GraphConflict("Logical model lacks its original preparation") from None
                if (not isinstance(prepared, PreparedLogicalModel) or prepared.identity != identity
                        or prepared.request != request or prepared.step != step
                        or values.get("logical_loop_protocol") != LOGICAL_RUN_PROTOCOL
                        or len(origin.tasks) != 2):
                    raise GraphConflict("Logical model preparation changed its original step")
                if origin.tasks[0].node == "compactor":
                    from devflow.agent.compaction_boundary import verify_compactor_origin

                    if compaction is None:
                        raise GraphConflict("Compactor requires its complete registered request verifier")
                    binding = await verify_compactor_origin(self, snapshot)
                    if (binding != compaction or values.get("compaction_request") != asdict(binding)
                            or request != binding.summary_request
                            or origin.tasks[-1].checkpoint_namespace != "compactor:" + origin.tasks[0].task_id
                            or (step.input_ref, step.input_sha256)
                            != (binding.context_ref.artifact_id, binding.context_ref.sha256)):
                        raise GraphConflict("Compactor leaf changed its original registration")
                elif (compaction is not None or origin.tasks[0].node != "model"
                        or origin.tasks[-1].checkpoint_namespace != "model:" + origin.tasks[0].task_id
                        or snapshot.values.get("model_request") != asdict(request)
                        or snapshot.values.get("role") != request.role
                        or snapshot.values.get("logical_model_preparation") is not None):
                    raise GraphConflict("Logical model preparation changed its original step")
        latest = await self._snapshot()
        if (self._stopped or self._active is None or self._active.done() or not self.saver.driver_active(thread)
                or self.saver.pending(thread) or self.saver.failures(thread)
                or self.position_from_snapshot(latest) != origin):
            raise GraphConflict("Prepared model checkpoint is no longer stable")
        return origin

    async def verify_completion_candidate(self, expected: GraphPosition, candidate_ref: str) -> None:
        """Verify a stopped root's exact candidate; runtime still owns termination."""
        thread = self.identity.graph_thread_id
        if (not self._stopped or (self._active is not None and not self._active.done())
                or self.saver.driver_active(thread) or self.saver.pending(thread) or self.saver.failures(thread)):
            raise GraphConflict("Completion verification requires a stopped driver and drained writers")
        try:
            encode_graph_document(expected)
        except (ValueError, TypeError):
            raise GraphConflict("Invalid original completion position") from None
        if (type(candidate_ref) is not str or not candidate_ref.strip() or len(candidate_ref) > 512
                or expected.kind != "completion_candidate" or expected.waits
                or expected.next_nodes != ("completion_gate",)):
            raise GraphConflict("Completion candidate lacks its original root gate")

        async def action() -> None:
            snapshot = await self._expected(expected)
            if (snapshot.values.get("completion") != candidate_ref
                    or len(snapshot.tasks) != 1 or snapshot.tasks[0].name != "completion_gate"
                    or snapshot.tasks[0].state is not None or snapshot.interrupts):
                raise GraphConflict("Root checkpoint does not contain this completion candidate")
            stored = await self.saver.aget_tuple(snapshot.config)
            if (stored is None or stored.pending_writes
                    or stored.checkpoint["channel_values"].get("completion") != candidate_ref
                    or stored.config["configurable"].get("checkpoint_ns", "") != ""
                    or stored.config["configurable"].get("thread_id") != thread
                    or stored.config["configurable"].get("checkpoint_id") != expected.checkpoint_id):
                raise GraphConflict("Completion checkpoint has missing or unconsumed writes")
            if self.saver.pending(thread) or self.saver.failures(thread):
                raise GraphConflict("Completion checkpoint writers are uncertain")

        await self._owned(action, passive=True)

    async def inspect_stopped_boundary(self, expected: GraphPosition) -> StoppedBoundaryFacts:
        from devflow.agent.stopped_boundary import inspect_boundary

        try:
            encode_graph_document(expected)
        except (ValueError, TypeError):
            raise GraphConflict("Invalid original boundary position") from None
        if expected.waits or expected.kind == "human_wait":
            raise GraphConflict("Use the original wait inspection for HITL boundaries")

        async def read(snapshot: StateSnapshot) -> StoppedBoundaryFacts:
            return await inspect_boundary(self, expected, snapshot)

        return await self.read_stopped_checkpoint(expected, read)

    async def inspect_completion_continuation(
        self, origin: GraphPosition, *, candidate_ref: str, continuation_id: str,
    ) -> CompletionContinuationProof:
        from devflow.agent.completion_continuation import inspect_continuation

        try:
            encode_graph_document(origin)
        except (ValueError, TypeError):
            raise GraphConflict("Invalid original completion position") from None
        if (origin.identity != self.identity or origin.kind != "completion_candidate" or origin.waits
                or origin.next_nodes != ("completion_gate",) or len(origin.tasks) != 1
                or any(type(value) is not str or not value.strip() or len(value) > 512
                       for value in (candidate_ref, continuation_id))):
            raise GraphConflict("Continuation requires the original candidate and stable identity")

        async def read(snapshot: StateSnapshot) -> CompletionContinuationProof:
            return await inspect_continuation(
                self, origin, snapshot, candidate_ref=candidate_ref, continuation_id=continuation_id,
            )

        return await self._read_stopped_checkpoint(None, read)

    async def inspect_unentered_wait(self, origin: GraphPosition, entry: WaitEntry) -> UnenteredWaitProof:
        thread = self.identity.graph_thread_id
        if (not self._stopped or (self._active is not None and not self._active.done())
            or self.saver.driver_active(thread) or self.saver.pending(thread) or self.saver.failures(thread)):
            raise GraphConflict("Unentered proof requires a stopped driver and drained writers")
        try:
            encode_graph_document(origin)
            encode_agent_document(entry)
        except ValueError:
            raise GraphConflict("Invalid original wait facts") from None
        from devflow.agent.documents.graph_recovery import encode_graph_recovery_document

        async def action() -> UnenteredWaitProof:
            snapshot = await self._snapshot()
            position = self.position_from_snapshot(snapshot)
            if not position.tasks or not origin.tasks:
                raise GraphConflict("Unentered proof requires an original child task")
            awaiting = position.tasks[-1]
            original = origin.tasks[-1]
            proof = UnenteredWaitProof(
                "unentered_wait", HUMAN_WAIT_MARKER, entry, origin, position,
                awaiting, original.checkpoint_id,
            )
            try:
                encode_graph_recovery_document(proof)
            except ValueError:
                raise GraphConflict("Original wait task chain does not match recovery position") from None

            current = snapshot
            child_values: Mapping[str, Any] = {}
            for expected in position.tasks:
                if current.interrupts or any(task.interrupts or task.error is not None for task in current.tasks):
                    raise GraphConflict("Interrupt or failed task cannot prove an unentered wait")
                stored = await self.saver.aget_tuple(current.config)
                if stored is None:
                    raise GraphConflict("Recovery checkpoint is missing")
                config = stored.config["configurable"]
                if (config.get("thread_id") != thread
                    or config.get("checkpoint_ns", "") != expected.checkpoint_namespace
                    or config.get("checkpoint_id") != expected.checkpoint_id):
                    raise GraphConflict("Recovery checkpoint identity changed")
                self._check_unentered_writes(stored.pending_writes or (), awaiting.task_id)
                values = stored.checkpoint["channel_values"]
                if expected == awaiting:
                    if values.get("wait_consumption") is not None:
                        raise GraphConflict("Wait consumption cannot prove an unentered wait")
                    parent = (stored.parent_config or {}).get("configurable", {})
                    if (parent.get("thread_id") != thread
                        or parent.get("checkpoint_ns", "") != awaiting.checkpoint_namespace
                        or parent.get("checkpoint_id") != original.checkpoint_id
                        or current.next != ("await_human",)
                        or len(current.tasks) != 1 or current.tasks[0].state is not None
                        or bool(stored.pending_writes)
                        or values.get("wait_entry") != asdict(entry)):
                        raise GraphConflict("Recovered wait is not the direct awaiting successor")
                    child_values = values
                else:
                    self._check_previous_consumption(values.get("wait_consumption"), entry.binding)
                    if len(current.tasks) != 1 or not isinstance(current.tasks[0].state, StateSnapshot):
                        raise GraphConflict("Recovery ancestor task is unresolved")
                    current = current.tasks[0].state

            before = await self.saver.aget_tuple({"configurable": {
                "thread_id": thread, "checkpoint_ns": original.checkpoint_namespace,
                "checkpoint_id": original.checkpoint_id,
            }})
            if before is None:
                raise GraphConflict("Original marked checkpoint is missing")
            original_config = before.config["configurable"]
            if (original_config.get("thread_id") != thread
                or original_config.get("checkpoint_ns", "") != original.checkpoint_namespace
                or original_config.get("checkpoint_id") != original.checkpoint_id):
                raise GraphConflict("Original checkpoint identity changed")
            self._check_unentered_writes(before.pending_writes or (), awaiting.task_id)
            writes = before.pending_writes or ()
            entry_writes = [(task_id, value) for task_id, channel, value in writes if channel == "wait_entry"]
            branch_writes = [(task_id, value) for task_id, channel, value in writes if channel == "branch:to:await_human"]
            if entry_writes != [(original.task_id, asdict(entry))] or branch_writes != [(original.task_id, None)]:
                raise GraphConflict("Original recheck task did not persist the exact wait-entry transition")
            original_values = before.checkpoint["channel_values"]
            for checked_values in (original_values, child_values):
                if (checked_values.get("wait_protocol_marker") != HUMAN_WAIT_MARKER
                    or checked_values.get("identity") != asdict(self.identity)
                    or checked_values.get("wait_binding") != asdict(entry.binding)
                    or checked_values.get("wait_consumption") is not None):
                    raise GraphConflict("Original and recovered wait markers or bindings differ")
            if (original_values.get("wait_entry") is not None
                or original_values.get("wait_request") != child_values.get("wait_request")
                or "branch:to:recheck_wait_entry" not in original_values
                or "branch:to:await_human" not in child_values):
                raise GraphConflict("Marked child checkpoint transition is not an entry boundary")
            if self.saver.pending(thread) or self.saver.failures(thread):
                raise GraphConflict("Uncertain checkpoint writer invalidates recovery proof")
            return proof

        return await self._owned(action, passive=True)

    @staticmethod
    def _check_previous_consumption(value: Any, binding: WaitBinding) -> None:
        if value is None:
            return
        try:
            if not isinstance(value, dict):
                raise ValueError()
            receipt = WaitConsumption(**{**value, "binding": WaitBinding(**value["binding"])})
            encode_agent_document(receipt)
        except (ValueError, TypeError, KeyError):
            raise GraphConflict("Malformed ancestor wait consumption prevents proof") from None
        if receipt.binding == binding:
            raise GraphConflict("Ancestor consumed the wait being recovered")

    @staticmethod
    def _check_unentered_writes(writes: Sequence[tuple[str, str, Any]], awaiting_task_id: str) -> None:
        for task_id, channel, value in writes:
            if (task_id == awaiting_task_id or channel in {"__interrupt__", "__resume__", "__error__"}
                or (channel == "wait_consumption" and value is not None)):
                raise GraphConflict("Pending wait, resume, error or consumption evidence prevents proof")

    async def stop_and_drain(self, *, timeout: float) -> DrainEvidence:
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Invalid drain timeout")
        self._stopped = True
        active = self._active
        if active is not None:
            await asyncio.wait({active}, timeout=timeout)
        stopped = (active is None or active.done()) and not self.saver.driver_active(self.identity.graph_thread_id)
        pending = self.saver.pending(self.identity.graph_thread_id)
        return DrainEvidence(self.identity, stopped, stopped and pending == 0, pending, self.saver.failures(self.identity.graph_thread_id), self._checkpoint_id)
