"""Workspace checkpoints and evidence-based, owner-initiated rollback."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import stat
from time import monotonic
from typing import Any
from uuid import uuid4

from contracts.execution_v2 import execution_from_wire
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.protection_store import ProtectionObjects, protection_error
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.artifacts import ArtifactError, ArtifactRef
from devflow.runtime.ports.workspace import FileIdentity, FileSnapshot, FileWritePlan, WorkspaceError
from devflow.workspaces.policy import is_permitted_workspace_path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _key(identity: FileIdentity | None) -> str | None:
    return None if identity is None else f"{identity.volume}:{identity.file_id}"


def _state(snapshot: FileSnapshot) -> tuple[str | None, str | None, str | None]:
    return snapshot.sha256, _key(snapshot.identity), _key(snapshot.parent_identity)


def _wire_state(item: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    def identity(name: str) -> str | None:
        value = item[name]
        return _key(FileIdentity(**value)) if value is not None else None
    return item["sha256"], identity("identity"), identity("parent_identity")


class _RollbackGuard:
    def __init__(self, plan: FileWritePlan) -> None:
        self.plan = plan
        self.used = False

    def verify(self, plan: FileWritePlan) -> None:
        if self.used or plan != self.plan:
            raise protection_error("PROTECTION_ROLLBACK_PLAN_CHANGED")
        self.used = True


class WorkspaceProtectionService:
    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore, objects: ProtectionObjects, *,
                 retain_tasks: int = 10, max_checkpoints: int = 100,
                 exclude_directories: tuple[str, ...] = ("node_modules", "dist", "build", ".venv", "__pycache__")) -> None:
        if not 1 <= retain_tasks <= 100 or not 4 <= max_checkpoints <= 100:
            raise ValueError("Invalid workspace checkpoint retention")
        self.database, self.store, self.objects = database, store, objects
        self.registry = SqliteArtifactRegistry(database)
        self.retain_tasks, self.max_checkpoints = retain_tasks, max_checkpoints
        self.exclude_directories = frozenset(name.casefold() for name in exclude_directories)

    def _workspace(self, row: Any) -> WindowsWorkspace:
        root = Path(row["canonical_root"])
        cache = self.objects.root
        if cache == root or cache in root.parents or root in cache.parents:
            raise protection_error("PROTECTION_STORE_OVERLAP")
        workspace = WindowsWorkspace(root)
        if _key(workspace.root_identity) != row["root_identity"]:
            raise protection_error("WORKSPACE_IDENTITY_CHANGED")
        return workspace

    def _scan(self, workspace: WindowsWorkspace, directory: Path) -> tuple[list[tuple[Any, ...]], dict[str, str]]:
        files: list[tuple[Any, ...]] = []
        exclusions: dict[str, str] = {}
        pending = ["."]
        count = size = 0
        deadline = monotonic() + 15
        while pending:
            parent = pending.pop()
            with workspace.scandir(parent) as entries:
                for name in entries:
                    count += 1
                    if count > 20000 or monotonic() > deadline:
                        raise protection_error("PROTECTION_SCAN_LIMIT")
                    path = name if parent == "." else parent + "/" + name
                    if not is_permitted_workspace_path(path):
                        exclusions[path] = "protected"
                        continue
                    info = entries.stat(name)
                    if getattr(info, "st_file_attributes", 0) & 0x400:
                        exclusions[path] = "reparse_point"
                    elif stat.S_ISDIR(info.st_mode):
                        if name.casefold() in self.exclude_directories:
                            exclusions[path] = "generated"
                        else:
                            with workspace.scandir(path) as children:
                                nested = any(child.casefold() == ".git" for child in children)
                            if nested:
                                exclusions[path] = "nested_repository"
                            else:
                                pending.append(path)
                    elif stat.S_ISREG(info.st_mode):
                        if info.st_nlink != 1:
                            exclusions[path] = "hard_link"
                            continue
                        item = workspace.inspect_file(path)
                        snapshot = item.snapshot
                        if item.content is None or snapshot.sha256 is None:
                            raise protection_error("PROTECTION_WORKSPACE_CHANGED")
                        size += len(item.content)
                        if size > 128 * 1024 * 1024:
                            raise protection_error("PROTECTION_SCAN_LIMIT")
                        self.objects.put(directory, snapshot.sha256, item.content)
                        files.append((path, snapshot.sha256, snapshot.size, snapshot.sha256,
                                      _key(snapshot.identity), _key(snapshot.parent_identity)))
                    else:
                        exclusions[path] = "unsupported_type"
        return sorted(files), exclusions

    def _run(self, run_id: str) -> Any:
        with self.database.snapshot() as db:
            return db.execute(
                "SELECT w.id AS workspace_id,w.canonical_root,w.root_identity,r.status,c.config_snapshot "
                "FROM runs r JOIN workspaces w ON w.id=r.workspace_id "
                "JOIN run_configurations c ON c.run_id=r.id JOIN workspace_claims l ON l.run_id=r.id "
                "WHERE r.id=?", (run_id,)).fetchone()

    def baseline(self, run_id: str) -> None:
        row = self._run(run_id)
        if row is None or not {"workspace_write", "process_execute"}.intersection(
                json.loads(row["config_snapshot"])["capabilities"]):
            return
        with self.database.transaction() as tx:
            tx.execute("INSERT OR IGNORE INTO protection_repositories VALUES (?,?,1)",
                       (row["workspace_id"], row["root_identity"]))
            repository = tx.execute("SELECT root_identity FROM protection_repositories WHERE workspace_id=?",
                                    (row["workspace_id"],)).fetchone()
            tx.execute("INSERT OR IGNORE INTO protection_tasks VALUES (?,?,?,NULL)",
                       (run_id, row["workspace_id"], _now()))
            if repository is None or repository[0] != row["root_identity"]:
                tx.execute("UPDATE protection_tasks SET protection_error='WORKSPACE_IDENTITY_CHANGED' WHERE run_id=?",
                           (run_id,))
                tx.commit()
                return
            tx.commit()
        self._capture_run(run_id, row, "baseline")

    def _record_error(self, run_id: str, code: str) -> None:
        with self.database.transaction() as tx:
            tx.execute("UPDATE protection_tasks SET protection_error=? WHERE run_id=?", (code, run_id))
            tx.commit()

    def _capture_run(self, run_id: str, row: Any, phase: str, call_id: str | None = None,
                     paths: tuple[str, ...] = ()) -> str | None:
        try:
            return self._capture(run_id, row, phase, call_id, paths=paths)
        except (OSError, WorkspaceError) as error:
            self._record_error(run_id, error.code if isinstance(error, WorkspaceError) else "PROTECTION_IO_FAILED")
            if phase in {"before", "after"}:
                raise protection_error(error.code if isinstance(error, WorkspaceError) else "PROTECTION_IO_FAILED") from error
            return None

    def before(self, run_id: str, call_id: str, paths: tuple[str, ...]) -> None:
        row = self._run(run_id)
        with self.database.snapshot() as db:
            task = db.execute("SELECT protection_error FROM protection_tasks WHERE run_id=?", (run_id,)).fetchone()
            baseline = db.execute("SELECT 1 FROM protection_checkpoints WHERE run_id=? AND phase='baseline'",
                                  (run_id,)).fetchone()
        if row is None or task is None or baseline is None or task[0] is not None:
            raise protection_error("PROTECTION_BASELINE_UNAVAILABLE" if task is None or task[0] is None else task[0])
        self._capture_run(run_id, row, "before", call_id, paths)

    def after(self, run_id: str, call_id: str) -> None:
        row = self._run(run_id)
        if row is None:
            raise protection_error("PROTECTION_CLAIM_LOST")
        self._capture_run(run_id, row, "after", call_id)

    def terminal(self, run_id: str) -> None:
        with self.database.snapshot() as db:
            if not db.execute("SELECT 1 FROM protection_tasks WHERE run_id=?", (run_id,)).fetchone():
                return
        row = self._run(run_id)
        if row is not None:
            self._capture_run(run_id, row, "terminal")

    def prune(self, workspace_id: str) -> None:
        """Retire completed, unclaimed task history beyond configured retention."""
        operation = "cleanup_" + uuid4().hex
        with self.database.transaction() as tx:
            if tx.execute("SELECT 1 FROM workspace_claims WHERE workspace_id=? UNION ALL "
                          "SELECT 1 FROM protection_maintenance WHERE workspace_id=?",
                          (workspace_id, workspace_id)).fetchone():
                return
            tx.execute("INSERT INTO protection_maintenance VALUES (?,?,'cleanup')", (workspace_id, operation))
            stale = tx.execute(
                "SELECT t.run_id FROM protection_tasks t JOIN runs r ON r.id=t.run_id "
                "WHERE t.workspace_id=? AND r.finished_at IS NOT NULL ORDER BY r.finished_at DESC,t.run_id DESC "
                "LIMIT -1 OFFSET ?", (workspace_id, self.retain_tasks)).fetchall()
            stale_ids = [item["run_id"] for item in stale]
            revisions = []
            if stale_ids:
                placeholders = ",".join("?" for _ in stale_ids)
                revisions = [item[0] for item in tx.execute(
                    f"SELECT id FROM protection_checkpoints WHERE run_id IN ({placeholders})", stale_ids).fetchall()]
            for item in stale:
                tx.execute("DELETE FROM protection_tasks WHERE run_id=?", (item["run_id"],))
            referenced = {row[0] for row in tx.execute("SELECT DISTINCT object_id FROM protection_file_states").fetchall()}
            tx.commit()
        try:
            directory = self.objects.directory(workspace_id)
            self.objects.prune_revisions(directory, revisions)
            objects = directory / "objects"
            if objects.exists():
                info = objects.lstat()
                if objects.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise protection_error("PROTECTION_STORE_UNSAFE")
                for path in objects.iterdir():
                    if path.is_file() and re.fullmatch(r"[0-9a-f]{64}", path.name) and path.name not in referenced:
                        path.unlink(missing_ok=True)
        finally:
            with self.database.transaction() as tx:
                tx.execute("DELETE FROM protection_maintenance WHERE workspace_id=? AND operation_id=?",
                           (workspace_id, operation))
                tx.commit()

    def _capture(self, run_id: str, row: Any, phase: str, call_id: str | None = None, *,
                 paths: tuple[str, ...] = ()) -> str:
        with self.database.snapshot() as db:
            previous = db.execute("SELECT id FROM protection_checkpoints WHERE run_id=? AND phase=? AND call_id IS ?",
                                  (run_id, phase, call_id)).fetchone()
            ordinal = db.execute("SELECT coalesce(max(ordinal)+1,0) FROM protection_checkpoints WHERE run_id=?",
                                 (run_id,)).fetchone()[0]
        if previous is not None and phase != "rollback":
            return previous[0]
        reserve = 2 if phase == "before" else 1 if phase == "after" else 0
        if ordinal + reserve >= self.max_checkpoints:
            raise protection_error("PROTECTION_CHECKPOINT_LIMIT")
        workspace = self._workspace(row)
        directory = self.objects.directory(row["workspace_id"])
        files, exclusions = self._scan(workspace, directory)
        excluded = {path.casefold() for path in exclusions}
        for path in paths:
            components = path.casefold().split("/")
            if any("/".join(components[:index]) in excluded for index in range(1, len(components) + 1)):
                raise protection_error("PROTECTION_TARGET_EXCLUDED")
        checkpoint = "checkpoint_" + uuid4().hex
        revision = self.objects.commit(directory, checkpoint, [(p, h, s) for p, h, s, *_ in files])
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO protection_checkpoints VALUES (?,?,?,?,?,?,?,?,?)",
                       (checkpoint, run_id, ordinal, phase, call_id, "git" if revision else "snapshot",
                        revision, _now(), json.dumps(exclusions, sort_keys=True)))
            for item in files:
                tx.execute("INSERT INTO protection_file_states VALUES (?,?,?,?,?,?,?)", (checkpoint, *item))
            tx.commit()
        return checkpoint

    def list_checkpoints(self, workspace_id: str, run_id: str | None = None) -> dict[str, Any]:
        with self.database.snapshot() as db:
            workspace = db.execute("SELECT root_identity FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
            if workspace is None:
                raise protection_error("WORKSPACE_NOT_FOUND")
            tasks = db.execute(
                "SELECT t.run_id,t.created_at,t.protection_error,r.status FROM protection_tasks t "
                "JOIN runs r ON r.id=t.run_id WHERE t.workspace_id=? AND (? IS NULL OR t.run_id=?) "
                "ORDER BY t.created_at DESC,t.run_id DESC LIMIT ?", (workspace_id, run_id, run_id, self.retain_tasks)
            ).fetchall()
            return {"workspace_id": workspace_id, "root_identity": workspace[0], "tasks": [
                {**dict(task), "checkpoints": [dict(item) for item in db.execute(
                    "SELECT id,ordinal,phase,call_id,backend,revision,created_at,json_array_length("
                    "(SELECT json_group_array(key) FROM json_each(exclusions))) AS excluded_count "
                    "FROM protection_checkpoints WHERE run_id=? ORDER BY ordinal", (task["run_id"],))]}
                for task in tasks]}

    def _steps(self, run_id: str, target: int) -> dict[str, list[Any]]:
        with self.database.snapshot() as db:
            rows = db.execute(
                "SELECT f.path,f.plan,f.status,f.evidence_ref,f.before_ref FROM file_changes f "
                "JOIN change_sets s ON s.id=f.change_set_id JOIN protection_checkpoints c ON c.call_id=s.call_id "
                "WHERE s.run_id=? AND c.phase='before' AND c.ordinal>=? "
                "AND f.status IN ('applied','started','unknown') ORDER BY c.ordinal,f.ordinal", (run_id, target)
            ).fetchall()
        steps: dict[str, list[Any]] = defaultdict(list)
        for row in rows:
            steps[row["path"].casefold()].append(row)
        return steps

    def _artifact(self, artifact_id: str, run_id: str) -> bytes:
        item = self.registry.get_artifact(artifact_id)
        if item is None or item.run_id != run_id or item.reference.classification != "restricted_raw":
            raise protection_error("PROTECTION_EVIDENCE_MISSING")
        return self.store.read_internal(item.reference, run_id=run_id)

    def _reverse_file(self, workspace: WindowsWorkspace, run_id: str, steps: list[Any]) -> str:
        if any(step["status"] != "applied" for step in steps):
            return "FILE_WRITE_UNVERIFIED"
        expected_post = None
        for step in steps:
            plan = execution_from_wire("FileWritePlan", json.loads(step["plan"]))
            before = _wire_state(plan["expected"])
            if expected_post is not None and expected_post != before:
                return "INTERVENING_FILE_CHANGE"
            evidence = json.loads(self._artifact(step["evidence_ref"], run_id))
            result = execution_from_wire("FileWriteResult", evidence["result"])
            expected_post = _wire_state(result["observation"]) if result["observation"] is not None else None
            if expected_post[0] != plan["after_sha256"]:
                return "FILE_WRITE_UNVERIFIED"
        path = steps[-1]["path"]
        current = workspace.inspect_file(path).snapshot
        if _state(current) != expected_post:
            return "FILE_PRECONDITION_CHANGED"
        first = steps[0]
        source = first["before_ref"]
        content = None if source is None else self._artifact(source, run_id)
        digest = None if content is None else hashlib.sha256(content).hexdigest()
        before_plan = execution_from_wire("FileWritePlan", json.loads(first["plan"]))
        if digest != before_plan["expected"]["sha256"]:
            return "FILE_WRITE_UNVERIFIED"
        if digest == current.sha256 and content is not None:
            return "unchanged"
        guard = _RollbackGuard(FileWritePlan(current, digest, 0 if content is None else len(content)))
        result = WindowsWorkspace(workspace.root, write_guard=guard).write_file(current, content)
        return "restored" if result.status == "applied" else result.error_code or "FILE_WRITE_UNVERIFIED"

    def rollback(self, workspace_id: str, run_id: str, target: str, root_identity: str, operation: str) -> dict[str, Any]:
        with self.database.transaction() as tx:
            row = tx.execute(
                "SELECT w.id AS workspace_id,w.canonical_root,w.root_identity,r.status,r.finished_at,c.ordinal,c.phase "
                "FROM protection_checkpoints c JOIN protection_tasks t ON t.run_id=c.run_id "
                "JOIN runs r ON r.id=t.run_id JOIN workspaces w ON w.id=t.workspace_id "
                "WHERE w.id=? AND r.id=? AND c.id=?", (workspace_id, run_id, target)).fetchone()
            if row is None:
                raise protection_error("PROTECTION_CHECKPOINT_NOT_FOUND")
            if row["root_identity"] != root_identity:
                raise protection_error("WORKSPACE_IDENTITY_CHANGED")
            previous = tx.execute("SELECT * FROM protection_rollbacks WHERE id=?", (operation,)).fetchone()
            if previous is not None:
                if previous["run_id"] != run_id or previous["target_id"] != target:
                    raise protection_error("PROTECTION_OPERATION_CONFLICT")
                if previous["status"] != "completed":
                    raise protection_error("PROTECTION_ROLLBACK_UNVERIFIED")
                return json.loads(previous["result"])
            if (row["finished_at"] is None or row["phase"] == "rollback" or tx.execute(
                    "SELECT 1 FROM workspace_claims WHERE workspace_id=? UNION ALL "
                    "SELECT 1 FROM protection_maintenance WHERE workspace_id=?", (workspace_id, workspace_id)
            ).fetchone()):
                raise protection_error("WORKSPACE_BUSY")
            if tx.execute("SELECT count(*) FROM protection_checkpoints WHERE run_id=?", (run_id,)).fetchone()[0] >= self.max_checkpoints:
                raise protection_error("PROTECTION_CHECKPOINT_LIMIT")
            tx.execute("INSERT INTO protection_maintenance VALUES (?,?,'rollback')", (workspace_id, operation))
            tx.execute("INSERT INTO protection_rollbacks VALUES (?,?,?,'started',NULL)", (operation, run_id, target))
            tx.commit()
        result: dict[str, Any] = {"operation_id": operation, "status": "completed", "restored": [],
                                  "skipped": [], "conflicts": [], "checkpoint_id": None}
        try:
            workspace = self._workspace(row)
            changed_paths = self._steps(run_id, row["ordinal"])
            target_files = self._checkpoint_files(target)
            last_files = self._latest_files(run_id)
            for path_key in sorted(set(changed_paths) | set(target_files) | set(last_files)):
                steps = changed_paths.get(path_key, [])
                path = steps[-1]["path"] if steps else (last_files.get(path_key) or target_files.get(path_key))["path"]
                try:
                    if steps:
                        disposition = self._reverse_file(workspace, run_id, steps)
                    else:
                        before = target_files.get(path_key)
                        after = last_files.get(path_key)
                        same_checkpoint_state = ((before is None and after is None)
                            or before is not None and after is not None
                            and (before["sha256"], before["size"]) == (after["sha256"], after["size"]))
                        live = workspace.inspect_file(path).snapshot
                        matches_latest = ((after is None and not live.exists)
                            or after is not None and _state(live) == (
                                after["sha256"], after["file_identity"], after["parent_identity"]))
                        disposition = ("unchanged" if same_checkpoint_state and matches_latest
                            else "FILE_PRECONDITION_CHANGED" if same_checkpoint_state
                            else "UNATTRIBUTED_WORKSPACE_CHANGE")
                except (OSError, ArtifactError, WorkspaceError):
                    disposition = "FILE_OR_EVIDENCE_UNAVAILABLE"
                if disposition == "restored":
                    result["restored"].append(path)
                elif disposition == "unchanged":
                    result["skipped"].append(path)
                else:
                    result["conflicts"].append({"path": path, "reason": disposition})
            result["checkpoint_id"] = self._capture(run_id, row, "rollback")
        except (OSError, WorkspaceError):
            result["status"] = "unknown"
        finally:
            with self.database.transaction() as tx:
                tx.execute("UPDATE protection_rollbacks SET status=?,result=? WHERE id=?",
                           (result["status"] if result["checkpoint_id"] else "unknown", json.dumps(result), operation))
                tx.execute("DELETE FROM protection_maintenance WHERE workspace_id=? AND operation_id=?",
                           (workspace_id, operation))
                tx.commit()
        return result

    def _checkpoint_files(self, checkpoint_id: str) -> dict[str, dict[str, Any]]:
        with self.database.snapshot() as db:
            rows = db.execute("SELECT path,sha256,size,object_id,file_identity,parent_identity "
                              "FROM protection_file_states WHERE checkpoint_id=?", (checkpoint_id,)).fetchall()
        return {row["path"].casefold(): dict(row) for row in rows}

    def _latest_files(self, run_id: str) -> dict[str, dict[str, Any]]:
        with self.database.snapshot() as db:
            latest = db.execute("SELECT id FROM protection_checkpoints WHERE run_id=? "
                                "ORDER BY ordinal DESC LIMIT 1", (run_id,)).fetchone()
        return {} if latest is None else self._checkpoint_files(latest[0])

