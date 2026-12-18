"""SQLite read projections for bounded Short-Term Memory snapshots."""

import sqlite3
from typing import Protocol, cast


class SqlReader(Protocol):
    def execute(self, sql: str, parameters: tuple[object, ...], /) -> sqlite3.Cursor: ...


def run_session(reader: SqlReader, run_id: str, session_id: str) -> sqlite3.Row | None:
    row = reader.execute(
        """SELECT r.id, r.session_id, r.workspace_id, r.applied_input_seq,
                  r.context_revision, r.last_event_seq, r.status,
                  s.archived_at, r.graph_thread_id, r.execution_epoch
             FROM runs AS r JOIN sessions AS s
               ON s.id=r.session_id AND s.workspace_id=r.workspace_id
            WHERE r.id=? AND s.id=?""",
        (run_id, session_id),
    ).fetchone()
    return cast(sqlite3.Row | None, row)


def message_ordinal(reader: SqlReader, message_id: str, session_id: str) -> int | None:
    row = reader.execute(
        "SELECT ordinal FROM messages WHERE id=? AND session_id=? "
        "AND status IN ('final','partial') AND usage_class<>'superseded'",
        (message_id, session_id),
    ).fetchone()
    return None if row is None else int(row["ordinal"])


def message_page(
    reader: SqlReader, session_id: str, anchor: int, direction: str, limit: int,
) -> list[sqlite3.Row]:
    if direction not in {"ASC", "DESC"}:
        raise ValueError("Invalid message page direction")
    return reader.execute(
        f"""SELECT ordinal,id,version,role,run_id,status,usage_class,content_hash,
                   content_ref,content,created_at,partial_reason,content_offset
            FROM messages WHERE session_id=? AND ordinal>? AND status IN ('final','partial')
            AND usage_class<>'superseded' ORDER BY ordinal {direction} LIMIT ?""",
        (session_id, anchor, limit),
    ).fetchall()


def run_events(reader: SqlReader, run_id: str, limit: int) -> list[sqlite3.Row]:
    return reader.execute(
        """SELECT seq, type, schema_version, run_version, occurred_at, payload
             FROM run_events WHERE run_id=? ORDER BY seq DESC LIMIT ?""",
        (run_id, limit),
    ).fetchall()


def latest_graph_segment(reader: SqlReader, run_id: str) -> sqlite3.Row | None:
    row = reader.execute(
        """SELECT g.id,g.execution_epoch,g.status,g.position,g.drain,c.graph_version,c.state_schema_version
             FROM graph_segments g JOIN run_configurations c ON c.run_id=g.run_id
            WHERE g.run_id=? ORDER BY g.rowid DESC LIMIT 1""",
        (run_id,),
    ).fetchone()
    return cast(sqlite3.Row | None, row)


def adopted_compaction_for_segment(
    reader: SqlReader, run_id: str, segment_id: str, position_hash: str,
    applied_input_seq: int, context_revision: int, execution_epoch: int,
) -> sqlite3.Row | None:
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
        (run_id, segment_id, position_hash, applied_input_seq, context_revision, execution_epoch),
    ).fetchone()
    return cast(sqlite3.Row | None, row)
