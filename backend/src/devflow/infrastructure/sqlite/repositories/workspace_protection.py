"""Persistence operations for workspace checkpoint metadata."""

from __future__ import annotations

import json
from typing import Any

from devflow.application.workspace_protection.models import (
    WorkspaceCheckpointPosition,
    WorkspaceProtectionCleanup,
    WorkspaceProtectionRollback,
)
from devflow.application.workspace_protection.ports import ProtectionTransaction
from devflow.infrastructure.sqlite import SqliteDatabase


class SqliteWorkspaceProtectionRepository:
    """Keep checkpoint SQL in one repository while callers own transactions."""

    def __init__(self, database: SqliteDatabase) -> None:
        self.database = database

    def run(self, run_id: str) -> Any:
        with self.database.snapshot() as db:
            return db.execute(
                "SELECT w.id AS workspace_id,w.canonical_root,w.root_identity,r.status,c.config_snapshot "
                "FROM runs r JOIN workspaces w ON w.id=r.workspace_id "
                "JOIN run_configurations c ON c.run_id=r.id JOIN workspace_claims l ON l.run_id=r.id "
                "WHERE r.id=?", (run_id,)
            ).fetchone()

    @staticmethod
    def register_task(
        transaction: ProtectionTransaction,
        *,
        workspace_id: str,
        root_identity: str,
        run_id: str,
        created_at: str,
    ) -> bool:
        transaction.execute(
            "INSERT OR IGNORE INTO protection_repositories VALUES (?,?,1)",
            (workspace_id, root_identity),
        )
        repository = transaction.execute(
            "SELECT root_identity FROM protection_repositories WHERE workspace_id=?", (workspace_id,)
        ).fetchone()
        transaction.execute(
            "INSERT OR IGNORE INTO protection_tasks VALUES (?,?,?,NULL)",
            (run_id, workspace_id, created_at),
        )
        if repository is not None and repository[0] == root_identity:
            return True
        transaction.execute(
            "UPDATE protection_tasks SET protection_error='WORKSPACE_IDENTITY_CHANGED' WHERE run_id=?",
            (run_id,),
        )
        return False

    @staticmethod
    def record_error(transaction: ProtectionTransaction, run_id: str, code: str) -> None:
        transaction.execute("UPDATE protection_tasks SET protection_error=? WHERE run_id=?", (code, run_id))

    def task_and_baseline(self, run_id: str) -> tuple[Any, Any]:
        with self.database.snapshot() as db:
            task = db.execute(
                "SELECT protection_error FROM protection_tasks WHERE run_id=?", (run_id,)
            ).fetchone()
            baseline = db.execute(
                "SELECT 1 FROM protection_checkpoints WHERE run_id=? AND phase='baseline'", (run_id,)
            ).fetchone()
        return task, baseline

    def has_task(self, run_id: str) -> bool:
        with self.database.snapshot() as db:
            return db.execute(
                "SELECT 1 FROM protection_tasks WHERE run_id=?", (run_id,)
            ).fetchone() is not None

    def checkpoint_position(self, run_id: str, phase: str, call_id: str | None) -> WorkspaceCheckpointPosition:
        with self.database.snapshot() as db:
            previous = db.execute(
                "SELECT id FROM protection_checkpoints WHERE run_id=? AND phase=? AND call_id IS ?",
                (run_id, phase, call_id),
            ).fetchone()
            ordinal = db.execute(
                "SELECT coalesce(max(ordinal)+1,0) FROM protection_checkpoints WHERE run_id=?", (run_id,)
            ).fetchone()[0]
        return WorkspaceCheckpointPosition(None if previous is None else previous[0], ordinal)

    @staticmethod
    def insert_checkpoint(
        transaction: ProtectionTransaction,
        *,
        checkpoint_id: str,
        run_id: str,
        ordinal: int,
        phase: str,
        call_id: str | None,
        backend: str,
        revision: str | None,
        created_at: str,
        exclusions: dict[str, str],
        files: list[tuple[Any, ...]],
    ) -> None:
        transaction.execute(
            "INSERT INTO protection_checkpoints VALUES (?,?,?,?,?,?,?,?,?)",
            (checkpoint_id, run_id, ordinal, phase, call_id, backend, revision, created_at,
             json.dumps(exclusions, sort_keys=True)),
        )
        for item in files:
            transaction.execute(
                "INSERT INTO protection_file_states VALUES (?,?,?,?,?,?,?)", (checkpoint_id, *item)
            )

    def checkpoint_files(self, checkpoint_id: str) -> dict[str, dict[str, Any]]:
        with self.database.snapshot() as db:
            rows = db.execute(
                "SELECT path,sha256,size,object_id,file_identity,parent_identity "
                "FROM protection_file_states WHERE checkpoint_id=?", (checkpoint_id,)
            ).fetchall()
        return {row["path"].casefold(): dict(row) for row in rows}

    def latest_files(self, run_id: str) -> dict[str, dict[str, Any]]:
        with self.database.snapshot() as db:
            latest = db.execute(
                "SELECT id FROM protection_checkpoints WHERE run_id=? ORDER BY ordinal DESC LIMIT 1", (run_id,)
            ).fetchone()
        return {} if latest is None else self.checkpoint_files(latest[0])

    def list_checkpoints(self, workspace_id: str, run_id: str | None, limit: int) -> tuple[Any, list[Any]]:
        with self.database.snapshot() as db:
            workspace = db.execute("SELECT root_identity FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
            tasks = db.execute(
                "SELECT t.run_id,t.created_at,t.protection_error,r.status FROM protection_tasks t "
                "JOIN runs r ON r.id=t.run_id WHERE t.workspace_id=? AND (? IS NULL OR t.run_id=?) "
                "ORDER BY t.created_at DESC,t.run_id DESC LIMIT ?",
                (workspace_id, run_id, run_id, limit),
            ).fetchall()
            checkpoint_rows = {
                task["run_id"]: [dict(item) for item in db.execute(
                    "SELECT id,ordinal,phase,call_id,backend,revision,created_at,json_array_length("
                    "(SELECT json_group_array(key) FROM json_each(exclusions))) AS excluded_count "
                    "FROM protection_checkpoints WHERE run_id=? ORDER BY ordinal", (task["run_id"],)
                )]
                for task in tasks
            }
        return workspace, [{**dict(task), "checkpoints": checkpoint_rows[task["run_id"]]} for task in tasks]

    @staticmethod
    def cleanup_context(
        transaction: ProtectionTransaction, workspace_id: str, operation_id: str,
    ) -> tuple[str | None, str | None, Any]:
        workspace = transaction.execute(
            "SELECT root_identity,canonical_root FROM workspaces WHERE id=?", (workspace_id,),
        ).fetchone()
        previous = transaction.execute(
            "SELECT workspace_id,status,error_code FROM protection_cleanups WHERE operation_id=?", (operation_id,),
        ).fetchone()
        if workspace is None:
            return None, None, previous
        return workspace[0], workspace[1], previous

    @staticmethod
    def begin_cleanup(
        transaction: ProtectionTransaction,
        *,
        workspace_id: str,
        operation_id: str,
        retain_tasks: int,
    ) -> WorkspaceProtectionCleanup | None:
        if transaction.execute(
            "SELECT 1 FROM workspace_claims WHERE workspace_id=? UNION ALL "
            "SELECT 1 FROM protection_maintenance WHERE workspace_id=?",
            (workspace_id, workspace_id),
        ).fetchone():
            return None
        transaction.execute(
            "INSERT INTO protection_maintenance VALUES (?,?,'cleanup')", (workspace_id, operation_id)
        )
        transaction.execute(
            "INSERT INTO protection_cleanups(operation_id,workspace_id) VALUES (?,?)", (operation_id, workspace_id)
        )
        stale = transaction.execute(
            "SELECT t.run_id FROM protection_tasks t JOIN runs r ON r.id=t.run_id "
            "WHERE t.workspace_id=? AND r.finished_at IS NOT NULL "
            "ORDER BY r.finished_at DESC,t.run_id DESC LIMIT -1 OFFSET ?",
            (workspace_id, retain_tasks),
        ).fetchall()
        for task in stale:
            run_id = task["run_id"]
            transaction.execute(
                "INSERT INTO protection_pending_refs SELECT ?,id FROM protection_checkpoints "
                "WHERE run_id=? AND backend='git'", (workspace_id, run_id),
            )
            transaction.execute("DELETE FROM protection_tasks WHERE run_id=?", (run_id,))
        revisions = transaction.execute(
            "SELECT checkpoint_id FROM protection_pending_refs WHERE workspace_id=? ORDER BY checkpoint_id",
            (workspace_id,),
        ).fetchall()
        referenced = frozenset(
            item[0] for item in transaction.execute(
                "SELECT DISTINCT f.object_id FROM protection_tasks t "
                "JOIN protection_checkpoints c ON c.run_id=t.run_id "
                "JOIN protection_file_states f ON f.checkpoint_id=c.id WHERE t.workspace_id=?", (workspace_id,),
            ).fetchall()
        )
        return WorkspaceProtectionCleanup(tuple(item[0] for item in revisions), referenced)

    @staticmethod
    def finish_maintenance(transaction: ProtectionTransaction, workspace_id: str, operation_id: str,
                           error_code: str | None = None) -> None:
        if transaction.execute(
            "SELECT 1 FROM protection_maintenance WHERE workspace_id=? AND operation_id=? AND kind='cleanup'",
            (workspace_id, operation_id),
        ).fetchone() is None:
            return
        transaction.execute(
            "UPDATE protection_cleanups SET finished_at=CURRENT_TIMESTAMP,status=?,error_code=? "
            "WHERE operation_id=? AND workspace_id=? AND status='started'",
            ("completed" if error_code is None else "failed", error_code, operation_id, workspace_id),
        )
        if error_code is None:
            transaction.execute("DELETE FROM protection_pending_refs WHERE workspace_id=?", (workspace_id,))
        transaction.execute(
            "DELETE FROM protection_maintenance WHERE workspace_id=? AND operation_id=?",
            (workspace_id, operation_id),
        )

    @staticmethod
    def rollback_context(
        transaction: ProtectionTransaction,
        *,
        workspace_id: str,
        run_id: str,
        target_id: str,
        operation_id: str,
    ) -> WorkspaceProtectionRollback:
        checkpoint = transaction.execute(
            "SELECT w.id AS workspace_id,w.canonical_root,w.root_identity,r.status,r.finished_at,c.ordinal,c.phase "
            "FROM protection_checkpoints c JOIN protection_tasks t ON t.run_id=c.run_id "
            "JOIN runs r ON r.id=t.run_id JOIN workspaces w ON w.id=t.workspace_id "
            "WHERE w.id=? AND r.id=? AND c.id=?", (workspace_id, run_id, target_id),
        ).fetchone()
        previous = transaction.execute(
            "SELECT * FROM protection_rollbacks WHERE id=?", (operation_id,)
        ).fetchone()
        busy = transaction.execute(
            "SELECT 1 FROM workspace_claims WHERE workspace_id=? UNION ALL "
            "SELECT 1 FROM protection_maintenance WHERE workspace_id=?", (workspace_id, workspace_id)
        ).fetchone() is not None
        checkpoint_count = transaction.execute(
            "SELECT count(*) FROM protection_checkpoints WHERE run_id=?", (run_id,)
        ).fetchone()[0]
        return WorkspaceProtectionRollback(checkpoint, previous, busy, checkpoint_count)

    @staticmethod
    def start_rollback(
        transaction: ProtectionTransaction,
        *,
        workspace_id: str,
        run_id: str,
        target_id: str,
        operation_id: str,
    ) -> None:
        transaction.execute(
            "INSERT INTO protection_maintenance VALUES (?,?,'rollback')", (workspace_id, operation_id)
        )
        transaction.execute(
            "INSERT INTO protection_rollbacks VALUES (?,?,?,'started',NULL)",
            (operation_id, run_id, target_id),
        )

    @staticmethod
    def finish_rollback(
        transaction: ProtectionTransaction,
        *,
        workspace_id: str,
        operation_id: str,
        status: str,
        result: dict[str, Any],
    ) -> None:
        transaction.execute(
            "UPDATE protection_rollbacks SET status=?,result=? WHERE id=?",
            (status, json.dumps(result), operation_id),
        )
        transaction.execute(
            "DELETE FROM protection_maintenance WHERE workspace_id=? AND operation_id=?",
            (workspace_id, operation_id),
        )

    def rollback_steps(self, run_id: str, target_ordinal: int) -> list[Any]:
        with self.database.snapshot() as db:
            return db.execute(
                "SELECT f.id,f.path,f.plan,f.status,f.evidence_ref,f.before_ref FROM file_changes f "
                "JOIN change_sets s ON s.id=f.change_set_id JOIN protection_checkpoints c ON c.call_id=s.call_id AND c.run_id=s.run_id "
                "WHERE s.run_id=? AND c.phase='before' AND c.ordinal>=? "
                "AND f.status IN ('applied','started','unknown') ORDER BY c.ordinal,f.ordinal",
                (run_id, target_ordinal),
            ).fetchall()
