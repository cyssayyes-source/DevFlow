"""Explicit loop-only candidate; original profiles never select this implicitly."""

from langgraph.graph.state import CompiledStateGraph

from devflow.agent.graphs.run_graph import RunState, compile_run_graph_variant
from devflow.application.workspace_protection.checkpoint import CheckpointSaver
from devflow.agent.ports import AgentRuntime, RunGraphError
from devflow.agent.state.logical_model import LogicalModelRuntime
from devflow.application.models.retry_resolution import ModelRetryResolver


def compile_logical_run_graph(
    runtime: AgentRuntime, saver: CheckpointSaver, *,
    logical_runtime: LogicalModelRuntime, retry_resolver: ModelRetryResolver,
    max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    if (not callable(getattr(logical_runtime, "prepare_logical_model_step", None))
            or not callable(getattr(retry_resolver, "resolve_model_retry", None))):
        raise RunGraphError("Logical graph requires preparation and retry capabilities")
    return compile_run_graph_variant(runtime, saver, max_tool_calls=max_tool_calls,
                              resolver=retry_resolver, retain_tool_control=True,
                              logical_runtime=logical_runtime)
