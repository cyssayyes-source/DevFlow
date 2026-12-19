"""Explicit successor preparation candidate; adoption and sending remain closed."""

from dataclasses import asdict
import json
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from devflow.agent.documents.compaction_link import (
    decode_compaction_link_document, encode_compaction_link_document,
)
from devflow.agent.logical_model import preparation
from devflow.agent.graphs.run_graph import CompactionRunState, RunState, compile_run_graph_variant
from devflow.application.workspace_protection.checkpoint import CheckpointSaver
from devflow.agent.ports import AgentRuntime, ModelGraphError, RunGraphError
from devflow.agent.state.compaction_link import (
    CompactionSuccessorRuntime, PreparedCompactionLink, SUCCESSOR_PROTOCOL,
)
from devflow.agent.state.compaction_request import CompactionRuntime
from devflow.agent.state.compaction_successor import CompactionSuccessor
from devflow.agent.state.ports import GraphIdentity
from devflow.agent.state.logical_model import LogicalModelRuntime, ModelLoopLimit, PreparedLogicalModel
from devflow.application.models.retry_resolution import ModelRetryResolver


SUCCESSOR_RESET_FIELDS = {"compaction_successor", "compaction_link", "successor_preparation", "successor_result_kind"}
SUCCESSOR_OUTPUT_FIELDS = {"compaction_link", "successor_preparation", "successor_result_kind"}


class SuccessorRunState(CompactionRunState, total=False):
    successor_protocol: str
    compaction_successor: dict[str, Any] | None
    compaction_link: dict[str, Any] | None
    successor_preparation: dict[str, Any] | None
    successor_result_kind: str | None


class SuccessorState(TypedDict, total=False):
    identity: dict[str, Any]
    compaction_successor: dict[str, Any]
    successor_protocol: str
    successor_preparation: dict[str, Any]
    compaction_link: dict[str, Any] | None
    successor_result_kind: str


def document(value: CompactionSuccessor | PreparedCompactionLink) -> dict[str, Any]:
    """Use the bounded codec before placing a plain document in the checkpoint."""
    result: dict[str, Any] = json.loads(encode_compaction_link_document(value))
    return result


def successor(value: Any) -> CompactionSuccessor:
    result = decode_compaction_link_document(_content(value), expected_type=CompactionSuccessor)
    if not isinstance(result, CompactionSuccessor):
        raise ModelGraphError("Successor state lacks its complete registration")
    return result


def prepared_link(value: Any) -> PreparedCompactionLink:
    result = decode_compaction_link_document(_content(value), expected_type=PreparedCompactionLink)
    if not isinstance(result, PreparedCompactionLink):
        raise ModelGraphError("Successor state lacks its complete prepared link")
    return result


def _content(value: Any) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (ValueError, TypeError, RecursionError):
        raise ModelGraphError("Invalid successor checkpoint document") from None


class SuccessorPreparation:
    def __init__(self, runtime: CompactionSuccessorRuntime) -> None:
        self.runtime = runtime

    async def prepare(self, state: SuccessorState) -> dict[str, Any]:
        binding = successor(state["compaction_successor"])
        identity = GraphIdentity(**state["identity"])
        if binding.compaction.identity != identity:
            raise ModelGraphError("Successor preparation changed its identity")
        result = await self.runtime.prepare_successor_step(identity, binding)
        if not isinstance(result, (PreparedLogicalModel, ModelLoopLimit)):
            raise ModelGraphError("Successor preparation requires a typed logical receipt")
        checked = preparation(asdict(result))
        if checked.identity != identity or checked.request != binding.request:
            raise ModelGraphError("Successor preparation changed its original request")
        link = document(PreparedCompactionLink(binding, checked)) if isinstance(checked, PreparedLogicalModel) else None
        return {"successor_protocol": SUCCESSOR_PROTOCOL, "successor_preparation": asdict(checked),
                "compaction_link": link, "successor_result_kind": "limit" if link is None else "prepared"}


def compile_successor_child(runtime: CompactionSuccessorRuntime) -> CompiledStateGraph[Any, Any, Any, Any]:
    def adoption_gate(state: SuccessorState) -> dict[str, Any]:
        prepared_link(state["compaction_link"])
        raise ModelGraphError("Successor adoption is not implemented by this candidate")

    graph = StateGraph(SuccessorState)
    graph.add_node("prepare_successor_step", SuccessorPreparation(runtime).prepare)
    graph.add_node("successor_adoption_gate", adoption_gate)
    graph.add_edge(START, "prepare_successor_step")
    graph.add_conditional_edges("prepare_successor_step", lambda state: state["successor_result_kind"],
                                {"prepared": "successor_adoption_gate", "limit": END})
    graph.add_edge("successor_adoption_gate", END)
    return graph.compile(name="CompactionSuccessorGraph",
        interrupt_before=["prepare_successor_step", "successor_adoption_gate"])


def compile_compaction_successor_run_graph(
    runtime: AgentRuntime, saver: CheckpointSaver, *, logical_runtime: LogicalModelRuntime,
    retry_resolver: ModelRetryResolver, compaction_runtime: CompactionRuntime,
    successor_runtime: CompactionSuccessorRuntime, max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    for owner, name in ((logical_runtime, "prepare_logical_model_step"), (retry_resolver, "resolve_model_retry"),
                        (compaction_runtime, "load_compaction_request"), (compaction_runtime, "prepare_compaction_step"),
                        (successor_runtime, "load_compaction_successor"), (successor_runtime, "prepare_successor_step")):
        if not callable(getattr(owner, name, None)):
            raise RunGraphError("Successor graph requires its explicit runtime capabilities")
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls, resolver=retry_resolver,
        retain_tool_control=True, logical_runtime=logical_runtime, stop_after_role=True,
        compaction_runtime=compaction_runtime, successor_runtime=successor_runtime)
