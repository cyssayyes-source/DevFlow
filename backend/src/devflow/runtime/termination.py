"""Shared stopped-execution barrier and atomic failed/cancelled result commit."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
import hashlib
import sqlite3
from typing import Any, Literal
from uuid import uuid4

from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation_dispositions import apply_dispositions, snapshot_dispositions
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.scheduler import RunScheduler, _event, _stamp
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes


def execution_basis(tx: SqliteUnitOfWork, identity: GraphIdentity, run: sqlite3.Row, *,
                    coordinator: GraphCoordinator, models: ModelGateway, tools: ReadOnlyToolGateway,
                    reason: Literal["RUN_CANCELLED", "RUN_FAILED"], terminal_graph: bool = False) -> dict[str, Any]:
    prefix = "CANCELLATION" if reason == "RUN_CANCELLED" else "FAILURE"
    claim = tx.execute("SELECT * FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                       (identity.run_id, run["workspace_id"])).fetchone()
    if claim is None:
        raise AdmissionDenied("WORKSPACE_CLAIM_REQUIRED")
    graph = (coordinator.terminal_retirement_check(tx, identity) if terminal_graph
             else coordinator.retirement_check(tx, identity))
    facts: dict[str, Any] = {"identity": asdict(identity), "worker_id": run["worker_id"],
        "run": dict(run), "claim": dict(claim), "graph": graph,
        "models": models.retirement_check(tx, identity), "tools": tools.retirement_check(tx, identity)}
    processes = tx.execute("SELECT p.call_id,c.reservation_id,c.status,r.* FROM process_plans p "
        "JOIN tool_calls c ON c.id=p.call_id LEFT JOIN process_results r ON r.call_id=p.call_id "
        "WHERE p.run_id=? ORDER BY p.call_id", (identity.run_id,)).fetchall()
    if any(row["reservation_id"] is not None and (row["disposed"] != 1 or row["outcome"] in {None, "unknown"})
           for row in processes):
        raise AdmissionDenied(prefix + "_PROCESS_UNSETTLED")
    files = tx.execute("SELECT f.* FROM file_changes f JOIN change_sets c ON c.id=f.change_set_id "
        "WHERE c.run_id=? ORDER BY f.id", (identity.run_id,)).fetchall()
    if any(row["status"] in {"planned", "started", "unknown"} for row in files):
        raise AdmissionDenied(prefix + "_FILE_UNSETTLED")
    account = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (identity.run_id,)).fetchone()
    if account is not None and (account["reserved_tokens"] != 0 or account["reserved_seconds"] != 0):
        raise AdmissionDenied(prefix + "_BUDGET_UNSETTLED")
    facts.update(processes=[dict(row) for row in processes], files=[dict(row) for row in files],
        budget=None if account is None else dict(account), dispositions=snapshot_dispositions(tx, identity, reason=reason))
    if len(canonical_bytes(facts)) > 8 * 1024 * 1024:
        raise AdmissionDenied(prefix + "_EVIDENCE_TOO_LARGE")
    return facts


async def commit_terminal(scheduler: RunScheduler, store: LocalArtifactStore, *,
                          coordinator: GraphCoordinator | None, messages: MessageRepository,
                          policy: ApprovalRedactionPolicy, identity: GraphIdentity,
                          basis: dict[str, Any], evidence_document: dict[str, Any], summary: str,
                          outcome: Literal["cancelled", "failed"],
                          barrier: Callable[[SqliteUnitOfWork], dict[str, Any]],
                          prior: Callable[[SqliteUnitOfWork], dict[str, Any] | None],
                          terminal_graph: bool = False,
                          validation_status: Literal["not_run", "passed", "failed", "inconclusive"] = "not_run") -> dict[str, Any]:
    if terminal_graph and coordinator is None:
        raise ValueError("Graph retirement requires its actual coordinator")
    if scheduler.protection is not None:
        await asyncio.to_thread(scheduler.protection.terminal, identity.run_id)
    database, registry = scheduler.database, SqliteArtifactRegistry(scheduler.database)
    reason: Literal["RUN_CANCELLED", "RUN_FAILED"] = "RUN_CANCELLED" if outcome == "cancelled" else "RUN_FAILED"
    prefix = "CANCELLATION" if outcome == "cancelled" else "FAILURE"
    evidence = await asyncio.to_thread(store.publish_raw, identity.run_id, canonical_bytes(evidence_document))
    with database.transaction() as tx:
        if barrier(tx) != basis:
            raise AdmissionDenied(prefix + "_BASIS_CHANGED")
        registry.register(tx, evidence, kind="run_terminal_evidence", created_at=_stamp(scheduler.clock()))
        tx.commit()
    projection = await asyncio.to_thread(store.publish_projection, identity.run_id, summary.encode(),
        projection_rule_version=policy.projection_rule_version, source_artifact_id=evidence.reference.artifact_id)
    with database.transaction() as tx:
        previous = prior(tx)
        if previous is not None:
            return previous
        if barrier(tx) != basis:
            raise AdmissionDenied(prefix + "_BASIS_CHANGED")
        now, message_id = _stamp(scheduler.clock()), "message_" + uuid4().hex
        registry.register(tx, evidence, kind="run_terminal_evidence", created_at=now)
        registry.register(tx, projection, kind="run_result", created_at=now)
        tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (identity.run_id,))
        run = basis["run"]
        origin = run["status"]
        intermediate = "cancelling" if outcome == "cancelled" else "recovering"
        if (outcome == "cancelled" and origin != intermediate) or (outcome == "failed" and origin == "recovery_required"):
            tx.execute("UPDATE runs SET status=? WHERE id=?", (intermediate, identity.run_id))
            _event(tx, identity.run_id, "run.status_changed", {"from": origin, "to": intermediate}, now)
            origin = intermediate
        apply_dispositions(tx, identity, basis["dispositions"], evidence.reference.artifact_id, now, reason=reason)
        tx.execute("UPDATE runs SET status=?,finished_at=?,validation_status=?,recovery_reason=NULL WHERE id=?",
                   (outcome, now, validation_status, identity.run_id))
        messages.create(tx, {"id": message_id, "session_id": run["session_id"], "run_id": identity.run_id,
            "role": "assistant", "status": "final", "version": 1, "content_ref": projection.reference.artifact_id,
            "content_hash": hashlib.sha256(summary.encode()).hexdigest(), "content_offset": len(summary),
            "created_at": now, "source_model_step_id": None, "source_attempt_id": None,
            "source_input_entry_id": None, "based_input_seq": run["applied_input_seq"],
            "context_revision": run["context_revision"], "usage_class": "run_result", "superseded_reason": None})
        tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, identity.run_id))
        if terminal_graph:
            assert coordinator is not None
            coordinator.record_terminal_retirement(tx, identity, evidence.reference.artifact_id, message_id, now)
        _event(tx, identity.run_id, "run.status_changed", {"from": origin, "to": outcome}, now)
        _event(tx, identity.run_id, "run.finished", {"status": outcome, "validation_status": validation_status,
            "finished_at": now, "result_message_id": message_id}, now)
        if tx.execute("DELETE FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                      (identity.run_id, run["workspace_id"])).rowcount != 1:
            raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
        response = {"run_id": identity.run_id, "status": outcome, "result_message_id": message_id,
                    "evidence_ref": evidence.reference.artifact_id}
        tx.store_receipt(outcome + ":" + identity.run_id, identity.run_id, {"identity": asdict(identity)}, 200, response, now)
        tx.commit()
    if scheduler.protection is not None:
        scheduler.protection.prune(run["workspace_id"])
    return response
