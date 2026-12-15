"""Re-observe the bounded workspace inputs a user selected for an experience."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from devflow.infrastructure.sqlite import SqliteDatabase, request_digest
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.policy import validate_relative_path
from devflow.application.memory.policy import MemoryConflict, MemoryScopeError
from devflow.infrastructure.sqlite.repositories.memory import SqlReader as _SqlReader
from devflow.workspaces.models import WorkspaceError


@dataclass(frozen=True, slots=True)
class WorkspaceBinding:
    workspace_id: str
    root: str
    root_identity: str
    policy_version: int | None
    policy_hash: str | None


@dataclass(frozen=True, slots=True)
class WorkspaceVersion:
    binding: WorkspaceBinding
    paths: tuple[str, ...]
    sha256: str


def workspace_binding(reader: _SqlReader, workspace_id: str) -> WorkspaceBinding:
    row = reader.execute(
        """SELECT w.canonical_root, w.root_identity, p.version, p.policy_hash
           FROM workspaces w
           LEFT JOIN workspace_validation_policies p ON p.workspace_id=w.id AND p.version=(
               SELECT max(version) FROM workspace_validation_policies WHERE workspace_id=w.id
           )
           WHERE w.id=?""",
        (workspace_id,),
    ).fetchone()
    if row is None:
        raise MemoryScopeError("Memory workspace is unavailable")
    return WorkspaceBinding(workspace_id, row["canonical_root"], row["root_identity"], row["version"], row["policy_hash"])


class WorkspaceMemoryVersions:
    """Hash files through the same rooted Windows handle checks as workspace reads."""

    def __init__(self, database: SqliteDatabase, *, permitted: Callable[[str], bool]) -> None:
        self._database, self._permitted = database, permitted

    def capture(self, workspace_id: str, source_paths: Sequence[str]) -> WorkspaceVersion:
        with self._database.snapshot() as reader:
            binding = workspace_binding(reader, workspace_id)
        return self.observe(binding, source_paths)

    def observe(self, binding: WorkspaceBinding, source_paths: Sequence[str]) -> WorkspaceVersion:
        """Recheck the files against a workspace binding obtained by the caller."""
        if not 1 <= len(source_paths) <= 8:
            raise ValueError("Select between one and eight workspace files")
        rules = {"AGENTS.md"}
        unique: set[str] = set()
        for path in source_paths:
            try:
                parts = validate_relative_path(path)
                permitted = self._permitted(path)
            except WorkspaceError:
                raise ValueError("Invalid memory source file path") from None
            if not permitted or len(parts) > 8 or len(path) > 240 or path.casefold() in unique:
                raise ValueError("Invalid memory source file path")
            unique.add(path.casefold())
            for depth in range(1, len(parts)):
                rules.add("/".join((*parts[:depth], "AGENTS.md")))

        paths = tuple(sorted(source_paths, key=str.casefold))
        try:
            files = self._inspect(binding, paths, rules)
        except (WorkspaceError, OSError):
            raise MemoryConflict("Workspace files could not be reverified") from None
        sha256 = request_digest({
            "version": 1, "workspace_id": binding.workspace_id, "root_identity": binding.root_identity,
            "policy_version": binding.policy_version, "policy_hash": binding.policy_hash,
            "selected_paths": list(paths), "files": files,
        })
        return WorkspaceVersion(binding, paths, sha256)

    @staticmethod
    def _inspect(binding: WorkspaceBinding, paths: tuple[str, ...], rules: set[str]) -> dict[str, str | None]:
        workspace = WindowsWorkspace(binding.root, max_file_bytes=1024 * 1024)
        identity = workspace.root_identity
        if f"{identity.volume}:{identity.file_id}" != binding.root_identity:
            raise MemoryConflict("Registered workspace root has changed")
        required = {path.casefold(): path for path in paths}
        selected = {path.casefold(): path for path in sorted(rules)} | required
        files: dict[str, str | None] = {}
        total = 0
        for key, path in sorted(selected.items()):
            snapshot = workspace.inspect_file(path).snapshot
            if not snapshot.exists and key in required:
                raise MemoryConflict("A selected workspace file is missing")
            total += snapshot.size
            if total > 8 * 1024 * 1024:
                raise MemoryConflict("Selected workspace files exceed the byte budget")
            files[path] = snapshot.sha256
        return files
