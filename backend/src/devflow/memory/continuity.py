"""Historical recovery hints only. Runtime owns live checkpoint and artifact checks."""

from dataclasses import dataclass
from hashlib import sha256
import sqlite3

from devflow.agent.graph_documents import decode_graph_document
from devflow.runtime.ports.graph import DrainEvidence, GraphIdentity, GraphPosition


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
    segment = reader.execute(
        """SELECT g.id,g.execution_epoch,g.status,g.position,g.drain,c.graph_version,c.state_schema_version
           FROM graph_segments g JOIN run_configurations c ON c.run_id=g.run_id
           WHERE g.run_id=? ORDER BY g.rowid DESC LIMIT 1""", (run["id"],),
    ).fetchone()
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
    row = reader.execute(
        """SELECT h.id AS history_id,h.content_hash AS history_hash,
                  m.id AS manifest_id,m.content_hash AS manifest_hash,
                  a.binding,a.binding_hash,s.binding AS successor,s.binding_hash AS successor_hash,
                  r.binding AS ready,r.binding_hash AS ready_hash
           FROM compaction_adoptions a
           JOIN compaction_successors s ON s.id=a.successor_id AND s.run_id=a.run_id
           JOIN compaction_ready r ON r.id=s.ready_id AND r.run_id=a.run_id
           JOIN artifacts h ON h.id=r.history_ref AND h.run_id=a.run_id
           JOIN artifacts m ON m.id=s.manifest_ref AND m.run_id=a.run_id
           WHERE a.run_id=? AND a.graph_segment_id=?
             AND h.kind='compaction_history' AND h.classification='restricted_raw'
             AND m.kind='compaction_successor_manifest' AND m.classification='restricted_raw'
             AND json_extract(a.binding,'$.segment.position_sha256')=?
             AND json_extract(s.binding,'$.basis.applied_input_seq')=?
             AND json_extract(s.binding,'$.basis.context_revision')=?
             AND json_extract(s.binding,'$.basis.execution_epoch')=?
             AND json_extract(s.binding,'$.context.manifest_ref.artifact_id')=m.id
             AND json_extract(s.binding,'$.context.manifest_ref.sha256')=m.content_hash
             AND json_extract(r.binding,'$.history_ref.artifact_id')=h.id
             AND json_extract(r.binding,'$.history_ref.sha256')=h.content_hash
           LIMIT 1""",
        (run["id"], segment["id"], digest, run["applied_input_seq"], run["context_revision"],
         run["execution_epoch"]),
    ).fetchone()
    if row is None or any(sha256(row[key].encode()).hexdigest() != row[key + "_hash"]
                          for key in ("binding", "successor", "ready")):
        return Continuity(position.checkpoint_id, digest)
    return Continuity(position.checkpoint_id, digest, row["history_id"], row["history_hash"],
                      row["manifest_id"], row["manifest_hash"])
