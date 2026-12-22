"""Rank adopted Run interactions without opening their original replay bodies."""

import sqlite3

from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.role_selection import Candidate
from devflow.context.tool_result_projection import MAX_INLINE_BYTES
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import replay


def _read_key(row: sqlite3.Row) -> tuple[str, ...] | None:
    # The canonical read data digest covers the file hash, path, start line,
    # encoding and returned lines. Include the requested range independently.
    if (row["call_count"] != 1 or row["tool_id"] != "native.read_file"
            or row["failed"] or row["truncated"] != 0 or not row["path"]
            or not row["data_hash"] or not row["start_line"] or not row["max_lines"]):
        return None
    return row["path"], row["data_hash"], str(row["start_line"]), str(row["max_lines"])


def replay_candidates(
    tx: SqliteUnitOfWork, identity: GraphIdentity, purpose_ref: str,
) -> tuple[Candidate, ...]:
    """Estimate whole groups. Selected rows still require replay.acquire and source matching."""
    rows = replay.candidate_metadata(tx, identity.run_id, identity.execution_epoch, MAX_INLINE_BYTES)
    candidates = []
    for ordinal, row in enumerate(rows):
        if not row["response_ref"] or row["response_size"] is None:
            raise AdmissionDenied("CONTEXT_REPLAY_ADOPTION_REQUIRED")
        sources: tuple[str, ...] = (row["response_ref"],)
        if row["group_ref"] is not None:
            if not row["evidence_ref"] or not row["call_count"]:
                raise AdmissionDenied("CONTEXT_REPLAY_GROUP_INCOMPLETE")
            sources += (row["evidence_ref"],)
        path = row["path"] if row["tool_id"] in {"native.read_file", "native.search_text", "native.list_files"} else None
        candidates.append(Candidate(
            group_id=row["id"], kind="replay", ordinal=ordinal, source_ids=sources,
            size_bytes=row["response_size"] + row["evidence_size"] + row["data_size"],
            message_count=1 + row["call_count"], mandatory=purpose_ref in sources,
            text=path or "", step_id=row["plan_step_id"], failed=bool(row["failed"]), read_key=_read_key(row),
        ))
    return tuple(candidates)
