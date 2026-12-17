"""Approval evidence and authorization writes within the caller's unit of work."""

import sqlite3
from typing import Literal

from devflow.application.approvals.consume import ApprovalEvidence
from devflow.application.approvals.stage import StoredProposal
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def tool_call(reader: sqlite3.Connection | SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    # An ID owned by a different Run must not appear absent to review-only callers.
    row: sqlite3.Row | None = reader.execute("SELECT * FROM tool_calls WHERE id=?", (call_id,)).fetchone()
    return row


def source_artifact(
    reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, artifact_id: str
) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT content_hash,size,classification,kind FROM artifacts WHERE id=? AND run_id=?",
        (artifact_id, run_id),
    ).fetchone()
    return row


def latest_evidence(tx: SqliteUnitOfWork, call_id: str, run_id: str) -> ApprovalEvidence | None:
    # Keep unsettled revisions in the result set. An older approval cannot substitute.
    row = tx.execute(
        """SELECT a.id AS approval_id, a.revision, a.execution_epoch, a.status, a.decision,
                  a.settled, a.confirmed_segment_id, p.arguments_ref, c.arguments_artifact_id,
                  p.review, p.request, p.binding_hash, p.expires_at,
                  i.id AS intent_id, i.kind AS intent_kind, i.status AS intent_status,
                  i.payload, i.dispatch_segment_id, g.status AS segment_status,
                  g.operation AS segment_operation
             FROM approvals a JOIN human_proposals p USING(request_id)
             JOIN tool_calls c ON c.id=a.call_id AND c.run_id=a.run_id
             LEFT JOIN human_resume_intents i ON i.approval_id=a.id
             LEFT JOIN graph_segments g ON g.id=i.dispatch_segment_id
            WHERE a.call_id=? AND a.run_id=? ORDER BY a.revision DESC LIMIT 1""",
        (call_id, run_id),
    ).fetchone()
    return None if row is None else ApprovalEvidence(**dict(row))


def record_authorization(
    tx: SqliteUnitOfWork, kind: Literal["patch", "process"], call_id: str,
    evidence: ApprovalEvidence, recorded_at: str,
) -> None:
    sql = {
        "patch": "INSERT INTO patch_authorizations VALUES (?,?,?,?,?,?)",
        "process": "INSERT INTO process_authorizations VALUES (?,?,?,?,?,?)",
    }[kind]
    tx.execute(sql, (call_id, evidence.approval_id, evidence.revision, evidence.binding_hash,
                     evidence.intent_id, recorded_at))


def proposal(reader: sqlite3.Connection | SqliteUnitOfWork, request_id: str) -> StoredProposal | None:
    row = reader.execute(
        "SELECT binding_hash, request FROM human_proposals WHERE request_id=?", (request_id,)
    ).fetchone()
    return None if row is None else StoredProposal(row["binding_hash"], row["request"])


def insert_proposal(
    tx: SqliteUnitOfWork, *, request_id: str, run_id: str, epoch: int, call_id: str,
    proposal_ref: str, arguments_ref: str, request: str, review: str, binding_hash: str,
    expires_at: str | None, created_at: str,
) -> None:
    tx.execute(
        """INSERT INTO human_proposals (
               request_id, run_id, execution_epoch, call_id, proposal_ref, arguments_ref,
               request, review, binding_hash, expires_at, created_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (request_id, run_id, epoch, call_id, proposal_ref, arguments_ref, request,
         review, binding_hash, expires_at, created_at),
    )
