"""Explicit graph versions that retain the original compactor protocol."""

from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_link import SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION


SUCCESSOR_GRAPHS = frozenset({
    (SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION),
    (ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION),
})


COMPACTION_GRAPHS = frozenset({
    (COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION),
    (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION),
    *SUCCESSOR_GRAPHS,
})
