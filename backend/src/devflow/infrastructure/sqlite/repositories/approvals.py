"""Approval evidence and authorization writes within the caller's unit of work."""

import sqlite3
from typing import Literal, cast

from devflow.application.approvals.consume import ApprovalEvidence
from devflow.application.approvals.stage import StoredProposal
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.tools import source_artifact as source_artifact, tool_call as tool_call


def execution_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row = tx.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version,c.execution_policy_digest,"
        "c.deadline_at,c.config_snapshot FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,),
    ).fetchone()
    return None if row is None else cast(sqlite3.Row, row)


def has_workspace_claim(tx: SqliteUnitOfWork, run_id: str, workspace_id: str) -> bool:
    return tx.execute(
        "SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?", (run_id, workspace_id)
    ).fetchone() is not None


def wait_with_proposal(tx: SqliteUnitOfWork, wait_id: str) -> sqlite3.Row | None:
    row = tx.execute(
        "SELECT a.*,p.request,p.proposal_ref,p.binding_hash,p.review,p.expires_at "
        "FROM approvals a JOIN human_proposals p USING(request_id) WHERE a.id=?", (wait_id,),
    ).fetchone()
    return None if row is None else cast(sqlite3.Row, row)


def proposal_for_execution(
    tx: SqliteUnitOfWork, request_id: str, run_id: str, epoch: int,
) -> sqlite3.Row | None:
    row = tx.execute(
        "SELECT * FROM human_proposals WHERE request_id=? AND run_id=? AND execution_epoch=?",
        (request_id, run_id, epoch),
    ).fetchone()
    return None if row is None else cast(sqlite3.Row, row)


def wait_for_request(tx: SqliteUnitOfWork, request_id: str) -> sqlite3.Row | None:
    row = tx.execute("SELECT id,revision FROM approvals WHERE request_id=?", (request_id,)).fetchone()
    return None if row is None else cast(sqlite3.Row, row)


def next_revision(tx: SqliteUnitOfWork, run_id: str, call_id: str) -> int:
    row = tx.execute(
        "SELECT coalesce(max(revision),0)+1 FROM approvals WHERE run_id=? AND call_id=?", (run_id, call_id)
    ).fetchone()
    return int(row[0])


def insert_wait(
    tx: SqliteUnitOfWork, *, wait_id: str, request_id: str, run_id: str,
    epoch: int, call_id: str, revision: int, created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO approvals (id,request_id,run_id,execution_epoch,call_id,revision,status,created_at) "
        "VALUES (?,?,?,?,?,?,'preparing',?)",
        (wait_id, request_id, run_id, epoch, call_id, revision, created_at),
    )


def reserve_run_slot(tx: SqliteUnitOfWork, run_id: str, wait_id: str) -> None:
    tx.execute("UPDATE runs SET blocking_approval_id=?,version=version+1 WHERE id=?", (wait_id, run_id))


def resume_intent(tx: SqliteUnitOfWork, approval_id: str) -> sqlite3.Row | None:
    row = tx.execute("SELECT * FROM human_resume_intents WHERE approval_id=?", (approval_id,)).fetchone()
    return None if row is None else cast(sqlite3.Row, row)


def insert_resume_intent(
    tx: SqliteUnitOfWork, *, intent_id: str, approval_id: str, kind: str,
    target: str, payload: str, created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO human_resume_intents "
        "(id,approval_id,kind,target,payload,status,created_at) VALUES (?,?,?,?,?,'pending',?)",
        (intent_id, approval_id, kind, target, payload, created_at),
    )


def settle_resume_intent(tx: SqliteUnitOfWork, intent_id: str, settled_at: str) -> None:
    tx.execute("UPDATE human_resume_intents SET status='settled',settled_at=? WHERE id=?", (settled_at, intent_id))


def dispatch_resume_intent(tx: SqliteUnitOfWork, intent_id: str, segment_id: str) -> None:
    tx.execute(
        "UPDATE human_resume_intents SET status='dispatched',dispatch_segment_id=? WHERE id=?",
        (segment_id, intent_id),
    )


def record_decision(tx: SqliteUnitOfWork, approval_id: str, status: str, decision: str, decided_at: str) -> None:
    tx.execute(
        "UPDATE approvals SET status=?,decision=?,decided_at=?,version=version+1 WHERE id=?",
        (status, decision, decided_at, approval_id),
    )


def invalidate(tx: SqliteUnitOfWork, approval_id: str, status: str, reason: str) -> None:
    tx.execute(
        "UPDATE approvals SET status=?,version=version+1,invalidation_reason=? WHERE id=?",
        (status, reason, approval_id),
    )


def publish_wait(tx: SqliteUnitOfWork, approval_id: str) -> None:
    tx.execute("UPDATE approvals SET status='pending',version=version+1 WHERE id=?", (approval_id,))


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
