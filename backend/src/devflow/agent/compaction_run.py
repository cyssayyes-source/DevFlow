"""Explicit candidate compactor branch; no summary adoption or task replacement."""

from langgraph.graph.state import CompiledStateGraph

from devflow.agent.run_graph import RunState, _compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import TrackedSqliteSaver
from devflow.runtime.ports.agent import AgentRuntime, RunGraphError
from devflow.runtime.ports.compaction_request import CompactionRuntime
from devflow.runtime.ports.logical_model import LogicalModelRuntime
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolver


def compile_compaction_run_graph(
    runtime: AgentRuntime, saver: TrackedSqliteSaver, *,
    logical_runtime: LogicalModelRuntime, retry_resolver: ModelRetryResolver,
    compaction_runtime: CompactionRuntime, max_tool_calls: int,
) -> CompiledStateGraph[RunState, None, RunState, RunState]:
    if any(not callable(getattr(owner, name, None)) for owner, name in (
            (logical_runtime, "prepare_logical_model_step"), (retry_resolver, "resolve_model_retry"),
            (compaction_runtime, "load_compaction_request"), (compaction_runtime, "prepare_compaction_step"))):
        raise RunGraphError("Compaction graph requires its explicit runtime capabilities")
    return _compile_run_graph(runtime, saver, max_tool_calls=max_tool_calls,
        resolver=retry_resolver, retain_tool_control=True, logical_runtime=logical_runtime,
        stop_after_role=True, compaction_runtime=compaction_runtime)
