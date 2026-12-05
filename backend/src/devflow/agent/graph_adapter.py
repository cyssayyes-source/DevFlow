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
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict
from typing import Any, TypeVar

from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot

from devflow.agent.dispatch import graph_dispatch
from devflow.infrastructure.checkpoints.sqlite import TrackedSqliteSaver
from devflow.runtime.ports.graph import (
    AppliedInputs, DrainEvidence, GraphIdentity, GraphPosition, InputBatch,
    ResumeIntent, TaskPosition, WaitBinding, WaitEvidence, WaitPosition,
)


T = TypeVar("T")


class GraphConflict(ValueError):
    """The supplied cursor or operation does not match durable graph facts."""


class DurableGraphAdapter:
    def __init__(self, graph: CompiledStateGraph, saver: TrackedSqliteSaver, identity: GraphIdentity, *, recursion_limit: int = 64) -> None:
        if type(recursion_limit) is not int or recursion_limit < 1:
            raise ValueError("Invalid recursion limit")
        if graph.checkpointer is not saver:
            raise ValueError("Graph must use the tracked checkpoint store")
        self.graph = graph
        self.saver = saver
        self.identity = identity
        self.config = {"configurable": {"thread_id": identity.graph_thread_id}, "recursion_limit": recursion_limit}
        self._active: asyncio.Task[Any] | None = None
        self._stopped = False
        self._checkpoint_id: str | None = None

    async def _owned(self, action: Callable[[], Awaitable[T]], *, passive: bool = False) -> T:
        if self._stopped and not passive:
            raise GraphConflict("Driver has been stopped; runtime must coordinate a new owner")
        self.saver.acquire_driver(self.identity.graph_thread_id)

        async def run() -> T:
            try:
                return await action()
            finally:
                try:
                    await self.saver.drain(self.identity.graph_thread_id)
                finally:
                    self.saver.release_driver(self.identity.graph_thread_id)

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
        self._checkpoint_id = snapshot.config["configurable"]["checkpoint_id"]
        return snapshot

    def _position(self, snapshot: StateSnapshot) -> GraphPosition:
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
        kind = "human_wait" if waits else "completion_candidate" if snapshot.values.get("boundary_kind") == "completion_candidate" else "boundary"
        return GraphPosition(self.identity, snapshot.config["configurable"]["checkpoint_id"], snapshot.next, tuple(tasks), tuple(waits), kind)

    async def _expected(self, expected: GraphPosition) -> StateSnapshot:
        current = await self._snapshot()
        if self._position(current) != expected:
            raise GraphConflict("Stale or mismatched graph position")
        return current

    async def start(self, initial: Mapping[str, Any]) -> GraphPosition:
        payload = json.loads(json.dumps(dict(initial), allow_nan=False))
        if payload.get("identity") != asdict(self.identity):
            raise GraphConflict("Initial identity does not match driver")

        async def action() -> GraphPosition:
            existing = await self.graph.aget_state(self.config)
            if existing.config.get("configurable", {}).get("checkpoint_id"):
                raise GraphConflict("Existing thread must resume its durable position")
            await self.graph.ainvoke(payload, self.config, durability="sync")
            return self._position(await self._snapshot())

        return await self._owned(action)

    async def inspect(self) -> GraphPosition:
        return await self._owned(self._inspect, passive=True)

    async def _inspect(self) -> GraphPosition:
        return self._position(await self._snapshot())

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
            return self._position(await self._snapshot())

        return await self._owned(action)

    async def resume(self, expected: GraphPosition, intent: ResumeIntent) -> GraphPosition:
        async def action() -> GraphPosition:
            await self._expected(expected)
            if expected.waits != (intent.target,):
                raise GraphConflict("Intent does not target the original namespace/task/interrupt")
            with graph_dispatch(expected):
                await self.graph.ainvoke(Command(resume={intent.target.interrupt_id: asdict(intent)}), self.config, durability="sync")
            position = self._position(await self._snapshot())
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
                return AppliedInputs(batch, self._position(snapshot))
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
            return AppliedInputs(batch, self._position(stored))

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
            position = self._position(snapshot)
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
