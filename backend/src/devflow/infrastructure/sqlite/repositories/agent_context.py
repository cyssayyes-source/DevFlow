"""Transactional reads for Agent context evidence."""

from dataclasses import asdict
import sqlite3

from devflow.agent.decisions import PlanDocument
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.ports import GraphIdentity
from devflow.context.ports import Role
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.tools.validation import canonical_bytes


def role_candidates(tx: SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT c.*,s.basis AS step_basis,s.accepted_attempt_id,s.status AS step_status,"
        "a.status AS attempt_status,a.local_retirement_ref FROM role_candidates c "
        "JOIN model_steps s ON s.id=c.model_step_id JOIN model_attempts a ON a.id=c.attempt_id "
        "WHERE c.run_id=? AND c.kind='step_candidate' ORDER BY c.model_step_id",
        (run_id,),
    ).fetchall()


def step_acceptances(tx: SqliteUnitOfWork, plan: PlanDocument, limit: int) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT a.id,a.step_id,a.basis FROM agent_step_acceptances a "
        "WHERE a.run_id=? AND a.plan_id=? AND a.plan_version=? "
        "AND NOT EXISTS (SELECT 1 FROM agent_acceptance_invalidations i WHERE i.acceptance_id=a.id) "
        "ORDER BY a.rowid LIMIT ?",
        (plan.basis.run_id, plan.pointer.plan_id, plan.pointer.version, limit),
    ).fetchall()


def adopted_actor_read_target(
    tx: SqliteUnitOfWork, run_id: str, execution_epoch: int, based_input_seq: int,
    context_revision: str, plan_step_id: str,
) -> str | None:
    row = tx.execute(
        "SELECT json_extract(c.request, '$.arguments.path') "
        "FROM tool_calls c "
        "JOIN role_tool_mappings m ON m.call_id=c.id AND m.run_id=c.run_id "
        "JOIN model_steps s ON s.id=m.model_step_id AND s.run_id=c.run_id AND s.accepted_attempt_id=m.attempt_id "
        "JOIN model_replay_sources r ON r.run_id=s.run_id AND r.model_step_id=s.id AND r.group_ref=m.group_ref "
        "JOIN agent_plan_heads p ON p.run_id=c.run_id "
        "WHERE c.run_id=? AND c.execution_epoch=? AND c.based_input_seq=? AND c.context_revision=? "
        "AND s.role='actor' AND c.tool_id='native.read_file' AND c.operation='read_file' "
        "AND c.status='succeeded' AND c.adopted=1 "
        "AND json_extract(s.basis, '$.value.step_id')=? "
        "AND json_extract(s.basis, '$.value.plan.plan_id')=p.plan_id "
        "AND json_extract(s.basis, '$.value.plan.version')=p.plan_version "
        "ORDER BY c.rowid DESC LIMIT 1",
        (run_id, execution_epoch, based_input_seq, context_revision, plan_step_id),
    ).fetchone()
    return row[0] if row is not None and isinstance(row[0], str) else None


def has_snapshot(tx: SqliteUnitOfWork, run_id: str, source_ref: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM agent_context_snapshots WHERE source_ref=? AND run_id=?", (source_ref, run_id)
        ).fetchone()
        is not None
    )


def snapshot(tx: SqliteUnitOfWork, run_id: str, source_ref: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM agent_context_snapshots WHERE source_ref=? AND run_id=?", (source_ref, run_id)
    ).fetchone()
    return row


def existing_binding(tx: SqliteUnitOfWork, assembly_id: str) -> tuple[str, str] | None:
    row = tx.execute(
        "SELECT source_ref,basis FROM agent_context_bindings WHERE assembly_id=?", (assembly_id,)
    ).fetchone()
    return None if row is None else (row["source_ref"], row["basis"])


def insert_binding(tx: SqliteUnitOfWork, assembly_id: str, run_id: str, source_ref: str, basis: str, now: str) -> None:
    tx.execute("INSERT INTO agent_context_bindings VALUES (?,?,?,?,?)", (assembly_id, source_ref, run_id, basis, now))


def binding(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT source_ref,basis FROM agent_context_bindings WHERE assembly_id=? AND run_id=?", (assembly_id, run_id)
    ).fetchone()
    return row


def latest_binding(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT basis FROM agent_context_bindings WHERE run_id=? ORDER BY rowid DESC LIMIT 1", (run_id,)
    ).fetchone()
    return row


def bound_snapshot_for_request(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT s.document,s.source_ref,b.assembly_id FROM agent_context_snapshots s "
        "LEFT JOIN agent_context_bindings b ON b.source_ref=s.source_ref "
        "WHERE s.run_id=? AND s.request_id=?",
        (run_id, request_id),
    ).fetchone()
    return row


def snapshot_for_request(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT source_ref,document FROM agent_context_snapshots WHERE run_id=? AND request_id=?", (run_id, request_id)
    ).fetchone()
    return row


def unit_artifact(tx: SqliteUnitOfWork, run_id: str, source_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT a.kind,s.document,c.artifact_id AS skill_catalog_ref FROM artifacts a "
        "LEFT JOIN agent_context_snapshots s ON s.source_ref=a.id AND s.run_id=a.run_id "
        "LEFT JOIN run_skill_catalogs c ON c.artifact_id=a.id AND c.run_id=a.run_id "
        "WHERE a.id=? AND a.run_id=?",
        (source_id, run_id),
    ).fetchone()
    return row


def insert_snapshot(
    tx: SqliteUnitOfWork,
    identity: GraphIdentity,
    request_id: str,
    role: Role,
    content: bytes,
    artifact: ArtifactRef,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO agent_context_snapshots VALUES (?,?,?,?,?,?,?,?)",
        (
            artifact.artifact_id,
            identity.run_id,
            request_id,
            canonical_bytes(asdict(identity)).decode(),
            role,
            content.decode(),
            artifact.sha256,
            now,
        ),
    )


def plan_requirements(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT requirements FROM agent_configurations WHERE run_id=?", (run_id,)
    ).fetchone()
    return row


def plan_head(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT p.document FROM agent_plan_heads h LEFT JOIN agent_plans p "
        "ON p.run_id=h.run_id AND p.plan_id=h.plan_id AND p.version=h.plan_version "
        "WHERE h.run_id=?",
        (run_id,),
    ).fetchone()
    return row


def latest_plan_version(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    previous: sqlite3.Row | None = tx.execute(
        "SELECT plan_id,version FROM agent_plans WHERE run_id=? ORDER BY version DESC LIMIT 1", (run_id,)
    ).fetchone()
    return previous


def trigger_message(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    trigger: sqlite3.Row | None = tx.execute(
        "SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (run_id,)
    ).fetchone()
    return trigger


def applied_messages(tx: SqliteUnitOfWork, run_id: str, applied_seq: int) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT message_id FROM run_input_entries WHERE run_id=? AND status='applied' "
        "AND input_seq<=? ORDER BY input_seq",
        (run_id, applied_seq),
    ).fetchall()


def workspace_artifacts(
    tx: SqliteUnitOfWork, run_id: str, kinds: tuple[str, str], source_ids: list[str]
) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT id,kind FROM artifacts WHERE run_id=? AND kind IN (?,?) AND id IN (SELECT value FROM json_each(?))",
        (run_id, *kinds, canonical_bytes(source_ids).decode()),
    ).fetchall()


def artifact_kind(tx: SqliteUnitOfWork, run_id: str, source_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT kind FROM artifacts WHERE id=? AND run_id=?", (source_id, run_id)
    ).fetchone()
    return row


def assembly_role(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> sqlite3.Row | None:
    assembly: sqlite3.Row | None = tx.execute(
        "SELECT json_extract(manifest,'$.role') FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
        (assembly_id, run_id),
    ).fetchone()
    return assembly


def artifact_reference(tx: SqliteUnitOfWork, run_id: str, artifact_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT id,content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?", (artifact_id, run_id)
    ).fetchone()
    return row


def tool_exposure(tx: SqliteUnitOfWork, run_id: str, exposure_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM context_tool_exposures WHERE exposure_id=? AND run_id=?", (exposure_id, run_id)
    ).fetchone()
    return row


def registered_artifact(tx: SqliteUnitOfWork, run_id: str, artifact_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM artifacts WHERE id=? AND run_id=?", (artifact_id, run_id)
    ).fetchone()
    return row


def snapshot_for_assembly(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT s.* FROM agent_context_snapshots s JOIN agent_context_bindings b "
        "ON b.source_ref=s.source_ref AND b.run_id=s.run_id WHERE b.assembly_id=? AND b.run_id=?",
        (assembly_id, run_id),
    ).fetchone()
    return row
