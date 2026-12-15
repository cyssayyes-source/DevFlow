"""Workspace identity and validation-policy projections for memory use cases."""

from typing import Protocol
import sqlite3

from devflow.application.memory.models import WorkspaceBinding
from devflow.application.memory.policy import MemoryScopeError

class SqlReader(Protocol):
    def execute(self, sql: str, parameters: tuple[object, ...], /) -> sqlite3.Cursor: ...

def binding(reader: SqlReader, workspace_id: str) -> WorkspaceBinding:
    row = reader.execute(
        """SELECT w.canonical_root, w.root_identity, p.version, p.policy_hash
           FROM workspaces w
           LEFT JOIN workspace_validation_policies p ON p.workspace_id=w.id AND p.version=(
               SELECT max(version) FROM workspace_validation_policies WHERE workspace_id=w.id
           )
           WHERE w.id=?""", (workspace_id,),
    ).fetchone()
    if row is None:
        raise MemoryScopeError("Memory workspace is unavailable")
    return WorkspaceBinding(workspace_id, row["canonical_root"], row["root_identity"], row["version"], row["policy_hash"])
