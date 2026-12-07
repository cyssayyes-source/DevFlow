"""Explicit loop-only candidate; original profiles never select this implicitly."""

from langgraph.graph.state import CompiledStateGraph

from devflow.agent.run_graph import RunState, _compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import TrackedSqliteSaver
from devflow.runtime.ports.agent import AgentRuntime, RunGraphError
from devflow.runtime.ports.logical_model import LogicalModelRuntime
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolver


def compile_logical_run_graph(
    runtime: AgentRuntime, saver: TrackedSqliteSaver, *,
    logical_runtime: LogicalModelRuntime, retry_resolver: ModelRetryResolver,
    max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    if (not callable(getattr(logical_runtime, "prepare_logical_model_step", None))
            or not callable(getattr(retry_resolver, "resolve_model_retry", None))):
        raise RunGraphError("Logical graph requires preparation and retry capabilities")
    return _compile_run_graph(runtime, saver, max_tool_calls=max_tool_calls,
                              resolver=retry_resolver, retain_tool_control=True,
                              logical_runtime=logical_runtime)
