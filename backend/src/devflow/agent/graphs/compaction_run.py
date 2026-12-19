"""Explicit candidate compactor branch; no summary adoption or task replacement."""

from langgraph.graph.state import CompiledStateGraph

from devflow.agent.graphs.run_graph import RunState, compile_run_graph_variant
from devflow.application.workspace_protection.checkpoint import CheckpointSaver
from devflow.agent.ports import AgentRuntime, RunGraphError
from devflow.agent.state.compaction_request import CompactionRuntime
from devflow.agent.state.logical_model import LogicalModelRuntime
from devflow.application.models.retry_resolution import ModelRetryResolver


def compile_compaction_run_graph(
    runtime: AgentRuntime, saver: CheckpointSaver, *,
    logical_runtime: LogicalModelRuntime, retry_resolver: ModelRetryResolver,
    compaction_runtime: CompactionRuntime, max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    if any(not callable(getattr(owner, name, None)) for owner, name in (
            (logical_runtime, "prepare_logical_model_step"), (retry_resolver, "resolve_model_retry"),
            (compaction_runtime, "load_compaction_request"), (compaction_runtime, "prepare_compaction_step"))):
        raise RunGraphError("Compaction graph requires its explicit runtime capabilities")
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls,
        resolver=retry_resolver, retain_tool_control=True, logical_runtime=logical_runtime,
        stop_after_role=True, compaction_runtime=compaction_runtime)
