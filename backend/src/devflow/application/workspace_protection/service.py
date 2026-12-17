"""Workspace checkpoints and evidence-based, owner-initiated rollback."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any, cast
from uuid import uuid4

from contracts.execution_v2 import execution_from_wire
from devflow.application.common.errors import ArtifactError
from devflow.application.common.ports import ArtifactRegistry, InternalArtifactReader
from devflow.application.workspace_protection.errors import protection_error
from devflow.application.workspace_protection.ports import (
    ProtectionObjectStore,
    ProtectionTransactionFactory,
    ShadowGitCheckpoints,
    WorkspaceFactory,
    WorkspaceManifestScanner,
    WorkspaceProtectionRepository,
    WorkspaceProtectionWorkspace,
)
from devflow.workspaces.models import FileIdentity, FileSnapshot, FileWritePlan, WorkspaceError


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
    def __init__(self, transactions: ProtectionTransactionFactory, store: InternalArtifactReader,
                 objects: ProtectionObjectStore, shadow_git: ShadowGitCheckpoints,
                 repository: WorkspaceProtectionRepository, registry: ArtifactRegistry,
                 workspace_factory: WorkspaceFactory, scanner: WorkspaceManifestScanner, *,
                 retain_tasks: int = 10, max_checkpoints: int = 100) -> None:
        if not 1 <= retain_tasks <= 100 or not 4 <= max_checkpoints <= 100:
            raise ValueError("Invalid workspace checkpoint retention")
        self.transactions, self.store, self.objects = transactions, store, objects
        self.shadow_git = shadow_git
        self.registry = registry
        self.repository = repository
        self.workspace_factory = workspace_factory
        self.retain_tasks, self.max_checkpoints = retain_tasks, max_checkpoints
        self.scanner = scanner

    def _workspace(self, row: Any) -> WorkspaceProtectionWorkspace:
        root = Path(row["canonical_root"])
        cache = self.objects.root
        if cache == root or cache in root.parents or root in cache.parents:
            raise protection_error("PROTECTION_STORE_OVERLAP")
        workspace = self.workspace_factory(root)
        if _key(workspace.root_identity) != row["root_identity"]:
            raise protection_error("WORKSPACE_IDENTITY_CHANGED")
        return workspace

    def _run(self, run_id: str) -> Any:
        return self.repository.run(run_id)

    def baseline(self, run_id: str) -> None:
        row = self._run(run_id)
        if row is None or not {"workspace_write", "process_execute"}.intersection(
                json.loads(row["config_snapshot"])["capabilities"]):
            return
        with self.transactions.transaction() as tx:
            registered = self.repository.register_task(
                tx,
                workspace_id=row["workspace_id"],
                root_identity=row["root_identity"],
                run_id=run_id,
                created_at=_now(),
            )
            tx.commit()
        if not registered:
            return
        self._capture_run(run_id, row, "baseline")

    def _record_error(self, run_id: str, code: str) -> None:
        with self.transactions.transaction() as tx:
            self.repository.record_error(tx, run_id, code)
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
        task, baseline = self.repository.task_and_baseline(run_id)
        if row is None or task is None or baseline is None or task[0] is not None:
            raise protection_error("PROTECTION_BASELINE_UNAVAILABLE" if task is None or task[0] is None else task[0])
        self._capture_run(run_id, row, "before", call_id, paths)

    def after(self, run_id: str, call_id: str) -> None:
        row = self._run(run_id)
        if row is None:
            raise protection_error("PROTECTION_CLAIM_LOST")
        self._capture_run(run_id, row, "after", call_id)

    def terminal(self, run_id: str) -> None:
        if not self.repository.has_task(run_id):
            return
        row = self._run(run_id)
        if row is not None:
            self._capture_run(run_id, row, "terminal")

    def prune(self, workspace_id: str) -> None:
        """Retire completed, unclaimed task history beyond configured retention."""
        operation = "cleanup_" + uuid4().hex
        with self.transactions.transaction() as tx:
            cleanup = self.repository.begin_cleanup(
                tx,
                workspace_id=workspace_id,
                operation_id=operation,
                retain_tasks=self.retain_tasks,
            )
            if cleanup is None:
                return
            tx.commit()
        try:
            directory = self.objects.directory(workspace_id)
            self.shadow_git.prune_revisions(directory, list(cleanup.revisions))
            objects = directory / "objects"
            if objects.exists():
                info = objects.lstat()
                if objects.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                    raise protection_error("PROTECTION_STORE_UNSAFE")
                for path in objects.iterdir():
                    if (path.is_file() and re.fullmatch(r"[0-9a-f]{64}", path.name)
                            and path.name not in cleanup.referenced_objects):
                        path.unlink(missing_ok=True)
        finally:
            with self.transactions.transaction() as tx:
                self.repository.finish_maintenance(tx, workspace_id, operation)
                tx.commit()

    def _capture(self, run_id: str, row: Any, phase: str, call_id: str | None = None, *,
                 paths: tuple[str, ...] = ()) -> str:
        position = self.repository.checkpoint_position(run_id, phase, call_id)
        previous, ordinal = position.existing_id, position.next_ordinal
        if previous is not None and phase != "rollback":
            return previous
        reserve = 2 if phase == "before" else 1 if phase == "after" else 0
        if ordinal + reserve >= self.max_checkpoints:
            raise protection_error("PROTECTION_CHECKPOINT_LIMIT")
        workspace = self._workspace(row)
        directory = self.objects.directory(row["workspace_id"])
        files, exclusions = self.scanner.scan(workspace, directory)
        excluded = {path.casefold() for path in exclusions}
        for path in paths:
            components = path.casefold().split("/")
            if any("/".join(components[:index]) in excluded for index in range(1, len(components) + 1)):
                raise protection_error("PROTECTION_TARGET_EXCLUDED")
        checkpoint = "checkpoint_" + uuid4().hex
        revision = self.shadow_git.commit(directory, checkpoint, [(p, h, s) for p, h, s, *_ in files])
        with self.transactions.transaction() as tx:
            self.repository.insert_checkpoint(
                tx,
                checkpoint_id=checkpoint,
                run_id=run_id,
                ordinal=ordinal,
                phase=phase,
                call_id=call_id,
                backend="git" if revision else "snapshot",
                revision=revision,
                created_at=_now(),
                exclusions=exclusions,
                files=files,
            )
            tx.commit()
        return checkpoint

    def list_checkpoints(self, workspace_id: str, run_id: str | None = None) -> dict[str, Any]:
        workspace, tasks = self.repository.list_checkpoints(workspace_id, run_id, self.retain_tasks)
        if workspace is None:
            raise protection_error("WORKSPACE_NOT_FOUND")
        return {"workspace_id": workspace_id, "root_identity": workspace[0], "tasks": tasks}

    def _steps(self, run_id: str, target: int) -> dict[str, list[Any]]:
        rows = self.repository.rollback_steps(run_id, target)
        steps: dict[str, list[Any]] = defaultdict(list)
        for row in rows:
            steps[row["path"].casefold()].append(row)
        return steps

    def _artifact(self, artifact_id: str, run_id: str) -> bytes:
        item = self.registry.get_artifact(artifact_id)
        if item is None or item.run_id != run_id or item.reference.classification != "restricted_raw":
            raise protection_error("PROTECTION_EVIDENCE_MISSING")
        return self.store.read_internal(item.reference, run_id=run_id)

    def _reverse_file(self, workspace: WorkspaceProtectionWorkspace, run_id: str, steps: list[Any]) -> str:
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
            if result["observation"] is None:
                return "FILE_WRITE_UNVERIFIED"
            expected_post = _wire_state(result["observation"])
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
        write_result = self.workspace_factory(workspace.root, write_guard=guard).write_file(current, content)
        return "restored" if write_result.status == "applied" else write_result.error_code or "FILE_WRITE_UNVERIFIED"

    def rollback(self, workspace_id: str, run_id: str, target: str, root_identity: str, operation: str) -> dict[str, Any]:
        with self.transactions.transaction() as tx:
            state = self.repository.rollback_context(
                tx,
                workspace_id=workspace_id,
                run_id=run_id,
                target_id=target,
                operation_id=operation,
            )
            row = state.checkpoint
            if row is None:
                raise protection_error("PROTECTION_CHECKPOINT_NOT_FOUND")
            if row["root_identity"] != root_identity:
                raise protection_error("WORKSPACE_IDENTITY_CHANGED")
            previous = state.previous
            if previous is not None:
                if previous["run_id"] != run_id or previous["target_id"] != target:
                    raise protection_error("PROTECTION_OPERATION_CONFLICT")
                if previous["status"] != "completed":
                    raise protection_error("PROTECTION_ROLLBACK_UNVERIFIED")
                return cast(dict[str, Any], json.loads(previous["result"]))
            if row["finished_at"] is None or row["phase"] == "rollback" or state.busy:
                raise protection_error("WORKSPACE_BUSY")
            if state.checkpoint_count >= self.max_checkpoints:
                raise protection_error("PROTECTION_CHECKPOINT_LIMIT")
            self.repository.start_rollback(
                tx,
                workspace_id=workspace_id,
                run_id=run_id,
                target_id=target,
                operation_id=operation,
            )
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
                checkpoint_file = last_files.get(path_key) or target_files.get(path_key)
                if steps:
                    path = steps[-1]["path"]
                else:
                    if checkpoint_file is None:
                        raise protection_error("PROTECTION_CHECKPOINT_NOT_FOUND")
                    path = checkpoint_file["path"]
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
            with self.transactions.transaction() as tx:
                self.repository.finish_rollback(
                    tx,
                    workspace_id=workspace_id,
                    operation_id=operation,
                    status=result["status"] if result["checkpoint_id"] else "unknown",
                    result=result,
                )
                tx.commit()
        return result

    def _checkpoint_files(self, checkpoint_id: str) -> dict[str, dict[str, Any]]:
        return self.repository.checkpoint_files(checkpoint_id)

    def _latest_files(self, run_id: str) -> dict[str, dict[str, Any]]:
        return self.repository.latest_files(run_id)

