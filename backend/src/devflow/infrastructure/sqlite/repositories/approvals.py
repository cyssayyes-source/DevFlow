"""Approval evidence and authorization writes within the caller's unit of work."""

from typing import Literal

from devflow.application.approvals.consume import ApprovalEvidence
from devflow.infrastructure.sqlite import SqliteUnitOfWork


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
