"""Task-local, driver-verified origin for one bounded graph advance or resume."""

from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Iterator

from devflow.runtime.ports.graph import GraphIdentity, GraphPosition


_POSITION: ContextVar[GraphPosition | None] = ContextVar("devflow_graph_dispatch_position", default=None)


@contextmanager
def graph_dispatch(position: GraphPosition) -> Iterator[None]:
    token = _POSITION.set(position)
    try:
        yield
    finally:
        _POSITION.reset(token)


def require_dispatch_position(identity: GraphIdentity) -> GraphPosition:
    position = _POSITION.get()
    if position is None or position.identity != identity:
        raise ValueError("Graph operation requires its original verified dispatch position")
    return position
