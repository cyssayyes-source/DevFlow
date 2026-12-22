"""Business SQLite reads for formal-history compaction."""

from dataclasses import dataclass
import sqlite3
from typing import Any

from devflow.application.common.ports import CommandReceipt

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.agent_roles import role_request as role_request


def has_unsettled_history(tx: SqliteUnitOfWork, run_id: str) -> bool:
    return bool(
        tx.execute("SELECT 1 FROM graph_segments WHERE run_id=? AND status<>'settled' LIMIT 1", (run_id,)).fetchone()
        or tx.execute(
            "SELECT 1 FROM model_attempts a LEFT JOIN model_retirements r "
            "ON r.id=a.local_retirement_ref WHERE a.run_id=? AND (a.status IN ('reserved','requesting') "
            "OR r.attempt_id IS NULL OR r.attempt_id<>a.id OR r.execution_epoch<>a.execution_epoch "
            "OR r.worker_id<>a.worker_id OR r.request_task_done<>1 OR r.provider_closed<>1) LIMIT 1",
            (run_id,),
        ).fetchone()
        or tx.execute(
            "SELECT 1 FROM tool_calls WHERE run_id=? AND (status IN ('planned','started','unknown')) LIMIT 1", (run_id,)
        ).fetchone()
        or tx.execute(
            "SELECT 1 FROM role_tool_groups g LEFT JOIN tool_group_results r "
            "ON r.group_ref=g.group_ref AND r.run_id=g.run_id WHERE g.run_id=? "
            "AND r.group_ref IS NULL LIMIT 1",
            (run_id,),
        ).fetchone()
    )


def context_assembly(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM generic_context_assemblies WHERE run_id=? AND assembly_id=?", (run_id, assembly_id)
    ).fetchone()
    return row


@dataclass(frozen=True, slots=True)
class SelectionReceipts:
    tx: SqliteUnitOfWork
    run_id: str
    request_id: str
    command: dict[str, Any]

    def find(self) -> CommandReceipt | None:
        return self.tx.find_receipt("compaction_selection:" + self.run_id, self.request_id, self.command)

    def store(self, response: dict[str, Any], now: str) -> None:
        self.tx.store_receipt("compaction_selection:" + self.run_id, self.request_id, self.command, 201, response, now)


def model_request(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT request,identity FROM compaction_model_requests WHERE id=? AND run_id=?", (request_id, run_id)
    ).fetchone()
    return row


def has_context(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> bool:
    return (
        tx.execute(
            "SELECT assembly_id FROM compaction_contexts WHERE assembly_id=? AND run_id=?", (assembly_id, run_id)
        ).fetchone()
        is not None
    )


def adopted_successor(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> sqlite3.Row | None:
    successor: sqlite3.Row | None = tx.execute(
        "SELECT s.binding FROM compaction_successors s "
        "JOIN compaction_adoptions a ON a.successor_id=s.id AND a.run_id=s.run_id "
        "WHERE s.original_context_id=? AND s.run_id=?",
        (assembly_id, run_id),
    ).fetchone()
    return successor


def successor_binding(tx: SqliteUnitOfWork, run_id: str, successor_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT binding FROM compaction_successors WHERE id=? AND run_id=?", (successor_id, run_id)
    ).fetchone()
    return row


def original_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.workspace_id,r.session_id,c.config_hash,c.config_snapshot "
        "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (run_id,),
    ).fetchone()
    return row


def summary_context(tx: SqliteUnitOfWork, run_id: str, assembly_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_contexts WHERE assembly_id=? AND run_id=?", (assembly_id, run_id)
    ).fetchone()
    return row


def summary_for_task(tx: SqliteUnitOfWork, run_id: str, task_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_model_requests WHERE run_id=? AND task_request_id=?", (run_id, task_id)
    ).fetchone()
    return row


def summary_request(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_model_requests WHERE id=? AND run_id=?", (request_id, run_id)
    ).fetchone()
    return row


def has_context_id(tx: SqliteUnitOfWork, assembly_id: str) -> bool:
    return tx.execute("SELECT 1 FROM compaction_contexts WHERE assembly_id=?", (assembly_id,)).fetchone() is not None


def context_for_task(tx: SqliteUnitOfWork, run_id: str, task_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_contexts WHERE run_id=? AND task_request_id=?", (run_id, task_id)
    ).fetchone()
    return row


def assembly_by_id(tx: SqliteUnitOfWork, assembly_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM generic_context_assemblies WHERE assembly_id=?", (assembly_id,)
    ).fetchone()
    return row


def insert_context(
    tx: SqliteUnitOfWork,
    *,
    assembly_id: str,
    run_id: str,
    task_request_id: str,
    task_context_id: str,
    instruction_ref: str,
    binding: str,
    binding_hash: str,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO compaction_contexts VALUES(?,?,?,?,?,?,?,?)",
        (assembly_id, run_id, task_request_id, task_context_id, instruction_ref, binding, binding_hash, now),
    )


def insert_request(
    tx: SqliteUnitOfWork,
    *,
    request_id: str,
    run_id: str,
    task_id: str,
    identity: str,
    origin: str,
    request: str,
    binding: str,
    binding_hash: str,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO compaction_model_requests VALUES(?,?,?,?,?,?,?,?,?)",
        (request_id, run_id, task_id, identity, origin, request, binding, binding_hash, now),
    )


def adoption_by_successor(tx: SqliteUnitOfWork, successor_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_adoptions WHERE successor_id=?", (successor_id,)
    ).fetchone()
    return row


def has_receipt(tx: SqliteUnitOfWork, scope: str, key: str) -> bool:
    return (
        tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?", (scope, key)).fetchone()
        is not None
    )


def insert_adoption(
    tx: SqliteUnitOfWork,
    *,
    successor_id: str,
    run_id: str,
    step_id: str,
    segment_id: str,
    link_hash: str,
    encoded: str,
    digest: str,
    command: dict[str, Any],
    response: dict[str, Any],
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO compaction_adoptions VALUES(?,?,?,?,?,?,?,?)",
        (successor_id, run_id, step_id, segment_id, link_hash, encoded, digest, now),
    )
    tx.store_receipt("compaction_adoption:" + run_id, successor_id, command, 201, response, now)


def ready_result(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_ready WHERE id=? AND run_id=?", (request_id, run_id)
    ).fetchone()
    return row


def successor(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_successors WHERE id=? AND run_id=?", (request_id, run_id)
    ).fetchone()
    return row


def successor_for_ready(tx: SqliteUnitOfWork, ready_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM compaction_successors WHERE ready_id=?", (ready_id,)).fetchone()
    return row


def insert_successor(
    tx: SqliteUnitOfWork,
    *,
    successor_id: str,
    run_id: str,
    ready_id: str,
    original_request_id: str,
    original_context_id: str,
    snapshot_id: str,
    replacement_id: str,
    evaluation_id: str,
    input_id: str,
    evidence_id: str,
    binding: str,
    digest: str,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO compaction_successors VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            successor_id,
            run_id,
            ready_id,
            original_request_id,
            original_context_id,
            snapshot_id,
            replacement_id,
            evaluation_id,
            input_id,
            evidence_id,
            binding,
            digest,
            now,
        ),
    )


def failure_fallback(tx: SqliteUnitOfWork, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_failure_fallbacks WHERE id=?", (request_id,)
    ).fetchone()
    return row


def has_ready_result(tx: SqliteUnitOfWork, summary_id: str) -> bool:
    return tx.execute("SELECT 1 FROM compaction_ready WHERE id=?", (summary_id,)).fetchone() is not None


def has_replacement_route(tx: SqliteUnitOfWork, run_id: str, summary_id: str, original_id: str) -> bool:
    return (
        has_ready_result(tx, summary_id)
        or has_receipt(tx, "compaction_replacement:" + run_id, summary_id)
        or has_successor_route(tx, summary_id, original_id)
    )


def has_conflicting_failure_route(
    tx: SqliteUnitOfWork,
    run_id: str,
    summary_id: str,
    original_id: str,
) -> bool:
    if has_replacement_route(tx, run_id, summary_id, original_id):
        return True
    return any(
        tx.execute(f"SELECT 1 FROM {table} WHERE id=? OR original_request_id=?", (summary_id, original_id)).fetchone()
        is not None
        for table in ("compaction_fallbacks", "compaction_candidate_fallbacks")
    )


def insert_failure_fallback(
    tx: SqliteUnitOfWork,
    *,
    summary_id: str,
    run_id: str,
    original_id: str,
    original_input_ref: str,
    attempt_id: str | None,
    retirement_ref: str,
    response_ref: str | None,
    error_code: str,
    evidence_ref: str,
    suppression_key: str,
    suppression: str,
    binding: str,
    digest: str,
    now: str,
    command: dict[str, Any],
    response: dict[str, Any],
) -> None:
    tx.execute(
        "INSERT INTO compaction_failure_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            summary_id,
            run_id,
            original_id,
            original_input_ref,
            attempt_id,
            retirement_ref,
            response_ref,
            error_code,
            evidence_ref,
            suppression_key,
            suppression,
            binding,
            digest,
            now,
        ),
    )
    tx.store_receipt("compaction_fallback:" + run_id, summary_id, command, 201, response, now)


def has_successor_route(tx: SqliteUnitOfWork, summary_id: str, original_id: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM compaction_successors WHERE ready_id=? OR original_request_id=?", (summary_id, original_id)
        ).fetchone()
        is not None
    )


def evaluated_fallback(tx: SqliteUnitOfWork, summary_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM compaction_fallbacks WHERE id=?", (summary_id,)).fetchone()
    return row


def candidate_fallback(tx: SqliteUnitOfWork, summary_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM compaction_candidate_fallbacks WHERE id=?", (summary_id,)
    ).fetchone()
    return row


def has_fallback_for_original(tx: SqliteUnitOfWork, run_id: str, original_id: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM compaction_fallbacks WHERE run_id=? AND original_request_id=? "
            "UNION ALL SELECT 1 FROM compaction_candidate_fallbacks WHERE run_id=? AND original_request_id=? "
            "UNION ALL SELECT 1 FROM compaction_failure_fallbacks WHERE run_id=? AND original_request_id=?",
            (run_id, original_id, run_id, original_id, run_id, original_id),
        ).fetchone()
        is not None
    )


def fallback_ids(tx: SqliteUnitOfWork, run_id: str) -> list[str]:
    rows = tx.execute(
        "SELECT id FROM compaction_fallbacks WHERE run_id=? UNION "
        "SELECT id FROM compaction_candidate_fallbacks WHERE run_id=? UNION "
        "SELECT id FROM compaction_failure_fallbacks WHERE run_id=? ORDER BY id",
        (run_id, run_id, run_id),
    ).fetchall()
    return [row["id"] for row in rows]


@dataclass(frozen=True, slots=True)
class FallbackWrite:
    summary_id: str
    run_id: str
    original_id: str
    original_input_ref: str
    suppression_key: str
    suppression: str
    binding: str
    digest: str
    now: str

    def store_receipt(self, tx: SqliteUnitOfWork, command: dict[str, Any], response: dict[str, Any]) -> None:
        tx.store_receipt("compaction_fallback:" + self.run_id, self.summary_id, command, 201, response, self.now)

    def insert_evaluated(self, tx: SqliteUnitOfWork, evaluation_ref: str) -> None:
        tx.execute(
            "INSERT INTO compaction_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.summary_id,
                self.run_id,
                self.summary_id,
                self.original_id,
                self.original_input_ref,
                evaluation_ref,
                self.suppression_key,
                self.suppression,
                self.binding,
                self.digest,
                self.now,
            ),
        )

    def insert_candidate(
        self,
        tx: SqliteUnitOfWork,
        response_ref: str,
        error_code: str,
        evidence_ref: str,
    ) -> None:
        tx.execute(
            "INSERT INTO compaction_candidate_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.summary_id,
                self.run_id,
                self.original_id,
                self.original_input_ref,
                response_ref,
                error_code,
                evidence_ref,
                self.suppression_key,
                self.suppression,
                self.binding,
                self.digest,
                self.now,
            ),
        )


def ready_by_id(tx: SqliteUnitOfWork, summary_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM compaction_ready WHERE id=?", (summary_id,)).fetchone()
    return row


def insert_ready(
    tx: SqliteUnitOfWork,
    *,
    summary_id: str,
    run_id: str,
    step_id: str,
    attempt_id: str | None,
    retirement_id: str,
    artifacts: tuple[str, str, str],
    binding: str,
    digest: str,
    now: str,
    command: dict[str, Any],
    response: dict[str, Any],
) -> None:
    tx.execute(
        "INSERT INTO compaction_ready VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (summary_id, run_id, step_id, attempt_id, retirement_id, *artifacts, binding, digest, now),
    )
    tx.store_receipt("compaction_ready:" + run_id, summary_id, command, 201, response, now)


def successors_for_ready(tx: SqliteUnitOfWork, run_id: str, ready_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT id FROM compaction_successors WHERE run_id=? AND ready_id=?", (run_id, ready_id)
    ).fetchall()


def adopted_turns(tx: SqliteUnitOfWork, session_id: str, workspace_id: str,
                  successor_id: str | None = None) -> list[sqlite3.Row]:
    """Metadata index only. Every chosen view still needs an adoption receipt and current sources."""
    rows: list[sqlite3.Row] = tx.execute(
        "SELECT s.id,s.run_id,json_extract(s.binding,'$.request') AS request,"
        "json_extract(c.binding,'$.original.identity') AS identity,"
        "json_extract(c.binding,'$.original.units') AS units,"
        "json_extract(c.binding,'$.instruction') AS instruction,"
        "json_extract(g.dispatch_spec,'$.model_binding') AS model_binding,"
        "json_extract(g.dispatch_spec,'$.provider_binding') AS provider_binding,"
        "json_extract(h.binding,'$.history_ref.size_bytes') AS size_bytes "
        "FROM compaction_adoptions a JOIN compaction_successors s ON s.id=a.successor_id AND s.run_id=a.run_id "
        "JOIN runs r ON r.id=s.run_id JOIN compaction_ready h ON h.id=s.ready_id AND h.run_id=r.id "
        "JOIN compaction_contexts c ON c.assembly_id=s.ready_id AND c.run_id=r.id "
        "JOIN generic_context_assemblies g ON g.assembly_id=c.assembly_id AND g.run_id=r.id "
        "WHERE r.session_id=? AND r.workspace_id=? AND (? IS NULL OR s.id=?) "
        "AND json_extract(c.binding,'$.original.policy_id')='closed-turn-source-selection.v2' "
        "ORDER BY a.rowid DESC LIMIT 100", (session_id, workspace_id, successor_id, successor_id),
    ).fetchall()
    return rows
