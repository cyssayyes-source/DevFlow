"""Workspace checkpoints and evidence-based, owner-initiated rollback."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from devflow.application.common.errors import ArtifactError
from devflow.application.common.ports import ArtifactRegistry, InternalArtifactReader
from devflow.application.workspace_protection.errors import protection_error
from devflow.application.workspace_protection.rollback import (
    checkpoint_file_state,
    classify_unattributed_file,
    reverse_file,
    identity_key,
)
from devflow.application.workspace_protection.retention import (
    WorkspaceProtectionRetention, require_checkpoint_capacity, require_separate_cache,
)
from devflow.application.workspace_protection.ports import (
    ProtectionObjectStore,
    ProtectionTransactionFactory,
    ShadowGitCheckpoints,
    WorkspaceFactory,
    WorkspaceManifestScanner,
    WorkspaceProtectionRepository,
    WorkspaceProtectionWorkspace,
)
from devflow.workspaces.models import WorkspaceError


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
        self.retention = WorkspaceProtectionRetention(
            transactions, objects, shadow_git, repository, retain_tasks=retain_tasks,
        )

    def _workspace(self, row: Any) -> WorkspaceProtectionWorkspace:
        root = Path(row["canonical_root"])
        require_separate_cache(root, self.objects.root)
        workspace = self.workspace_factory(root)
        if identity_key(workspace.root_identity) != row["root_identity"]:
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
        """Automatic maintenance runs after the terminal transaction has committed."""
        try:
            self.retention.prune(workspace_id)
        except WorkspaceError as error:
            logging.getLogger(__name__).warning(
                "Workspace checkpoint cleanup failed",
                extra={"workspace_id": workspace_id, "error_code": error.code},
            )

    def _capture(self, run_id: str, row: Any, phase: str, call_id: str | None = None, *,
                 paths: tuple[str, ...] = ()) -> str:
        position = self.repository.checkpoint_position(run_id, phase, call_id)
        previous, ordinal = position.existing_id, position.next_ordinal
        if previous is not None and phase != "rollback":
            return previous
        require_checkpoint_capacity(phase, ordinal, self.max_checkpoints)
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
            require_checkpoint_capacity("rollback", state.checkpoint_count, self.max_checkpoints)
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
                        disposition = reverse_file(
                            workspace, run_id, steps, artifact=self._artifact, workspace_factory=self.workspace_factory,
                        )
                    else:
                        before = target_files.get(path_key)
                        after = last_files.get(path_key)
                        target_state = checkpoint_file_state(before)
                        latest_state = checkpoint_file_state(after)
                        live = workspace.inspect_file(path).snapshot
                        disposition = classify_unattributed_file(target_state, latest_state, live)
                except (OSError, ArtifactError, WorkspaceError, ValueError, KeyError, TypeError):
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

