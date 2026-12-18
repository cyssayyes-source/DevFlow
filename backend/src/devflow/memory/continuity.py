"""Historical recovery hints only. Runtime owns live checkpoint and artifact checks."""

from dataclasses import dataclass
from hashlib import sha256
import sqlite3

from devflow.agent.documents.graph import decode_graph_document
from devflow.agent.state.ports import DrainEvidence, GraphIdentity, GraphPosition
from devflow.infrastructure.sqlite.repositories.short_term_memory import (
    adopted_compaction_for_segment, latest_graph_segment,
)


@dataclass(frozen=True, slots=True)
class Continuity:
    checkpoint_id: str | None = None
    position_hash: str | None = None
    history_id: str | None = None
    history_hash: str | None = None
    manifest_id: str | None = None
    manifest_hash: str | None = None


def read_continuity(reader: sqlite3.Connection, run: sqlite3.Row) -> Continuity:
    """Never fall back to an earlier segment after an unknown or unfinished one."""
    segment = latest_graph_segment(reader, run["id"])
    if (segment is None or segment["status"] != "settled"
            or segment["execution_epoch"] != run["execution_epoch"]):
        return Continuity()
    try:
        identity = GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                 segment["graph_version"], segment["state_schema_version"])
        raw = segment["position"].encode()
        position: GraphPosition = decode_graph_document(raw, expected_type=GraphPosition, expected_identity=identity)
        drain: DrainEvidence = decode_graph_document(segment["drain"].encode(), expected_type=DrainEvidence,
                                                    expected_identity=identity)
    except ValueError:
        return Continuity()
    if (not drain.driver_stopped or not drain.writers_stopped or drain.pending_writes
            or drain.write_failures or drain.checkpoint_id != position.checkpoint_id):
        return Continuity()
    digest = sha256(raw).hexdigest()
    # Ready and evaluated candidates alone cannot establish adoption. Bind both
    # registered artifacts to the exact decision cursor and stopped position.
    row = adopted_compaction_for_segment(
        reader, run["id"], segment["id"], digest, run["applied_input_seq"],
        run["context_revision"], run["execution_epoch"],
    )
    if row is None or any(sha256(row[key].encode()).hexdigest() != row[key + "_hash"]
                          for key in ("binding", "successor", "ready")):
        return Continuity(position.checkpoint_id, digest)
    return Continuity(position.checkpoint_id, digest, row["history_id"], row["history_hash"],
                      row["manifest_id"], row["manifest_hash"])
