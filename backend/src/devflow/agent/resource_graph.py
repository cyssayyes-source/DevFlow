"""Compatibility exports for devflow.agent.graphs.resource_graph."""

from devflow.agent.graphs.resource_graph import (
    ResourceState as ResourceState,
    _artifact as _artifact,
    _boundary as _boundary,
    decode_decision,
    _object as _object,
    decode_operation,
    _require as _require,
    decode_result,
    decode_state,
    compile_resource_graph as compile_resource_graph,
)

_decision = decode_decision
_operation = decode_operation
_result = decode_result
_state = decode_state
