"""Read bounded workbench rows with the latest Run and its original model configuration."""

from collections.abc import Sequence

from devflow.application.runs.ports import RunRow
from devflow.application.workbench.queries import Collection
from devflow.infrastructure.sqlite import SqliteDatabase


SESSION_QUERY = """SELECT s.rowid AS ordinal, s.id AS session_id_value,
    s.workspace_id AS session_workspace_id, s.title, s.created_at AS session_created_at,
    s.archived_at, r.*, c.run_id AS configuration_run_id,
    json_extract(c.config_snapshot,'$.execution_mode') AS configured_execution_mode,
    json_extract(c.config_snapshot,'$.model.provider_id') AS configured_provider_id,
    json_extract(c.config_snapshot,'$.model.model_id') AS configured_model_id,
    json_extract(c.config_snapshot,'$.model.api_profile') AS configured_api_profile
    FROM sessions AS s
    LEFT JOIN runs AS r ON r.rowid=(SELECT max(previous.rowid) FROM runs AS previous WHERE previous.session_id=s.id)
    LEFT JOIN run_configurations AS c ON c.run_id=r.id
    WHERE s.rowid>? AND s.rowid<=? ORDER BY s.rowid LIMIT ?"""


_WORKSPACE_QUERY = """SELECT rowid AS ordinal,id,name,canonical_root,created_at FROM workspaces
    WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT ?"""


class SqliteWorkbenchStore:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    def page(self, collection: Collection, position: tuple[int, int] | None,
             count: int) -> tuple[int, Sequence[RunRow]]:
        if collection == "sessions":
            ceiling = "SELECT coalesce(max(rowid),0) FROM sessions"
            query = SESSION_QUERY
        elif collection == "workspaces":
            ceiling = "SELECT coalesce(max(rowid),0) FROM workspaces"
            query = _WORKSPACE_QUERY
        else:
            raise ValueError("Unknown workbench collection")
        with self._database.snapshot() as connection:
            after, upper = position if position is not None else (0, connection.execute(ceiling).fetchone()[0])
            rows = connection.execute(query, (after, upper, count)).fetchall()
            return upper, rows
