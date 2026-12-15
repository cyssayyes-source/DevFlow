"""Run creation persistence bound to the caller's transaction."""

from dataclasses import dataclass
import sqlite3
from typing import Any, cast

from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.sqlite.repositories.run_history import SqliteHistoryReader
from devflow.infrastructure.sqlite.repositories.runs import creation_intent


@dataclass(frozen=True, slots=True)
class SqliteCreationLedger:
    tx: SqliteUnitOfWork
    messages: MessageRepository

    @property
    def history(self) -> SqliteHistoryReader:
        return SqliteHistoryReader(self.tx)

    def intent(self, session_id: str, key: str) -> tuple[str, str] | None:
        return creation_intent(self.tx, session_id, key)

    def has_receipt(self, scope: str, key: str) -> bool:
        return (
            self.tx.execute(
                "SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?", (scope, key)
            ).fetchone()
            is not None
        )

    def has_active_run(self, session_id: str) -> bool:
        return (
            self.tx.execute(
                "SELECT 1 FROM runs WHERE session_id=? AND status NOT IN ('succeeded','failed','cancelled')",
                (session_id,),
            ).fetchone()
            is not None
        )

    def insert_run(
        self,
        run_id: str,
        session_id: str,
        created_at: str,
        binding: ProviderBinding,
        model_id: str,
        config: dict[str, Any],
        config_json: str,
        config_hash: str,
        budget: str | None,
    ) -> None:
        self.tx.execute(
            """INSERT INTO runs (id, session_id, workspace_id, status, graph_thread_id, created_at)
                      VALUES (?, ?, ?, 'queued', ?, ?)""",
            (run_id, session_id, config["workspace_id"], "devflow:run:" + run_id, created_at),
        )
        self.tx.execute(
            "INSERT INTO run_configurations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                binding.config_id,
                binding.config_version,
                binding.provider_id,
                model_id,
                binding.api_profile,
                config["graph_version"],
                config["state_schema_version"],
                "controlled_local",
                "ask",
                config["execution_policy_digest"],
                config["catalog_owner_id"],
                config["catalog"]["manifest_ref"]["artifact_id"],
                config_json,
                config_hash,
                budget,
                config["deadline_at"],
            ),
        )

    def create_message(self, message: dict[str, Any]) -> dict[str, Any]:
        return self.messages.create(self.tx, message)

    def insert_input(
        self,
        run_id: str,
        message_id: str,
        source_ids: str,
        input_json: str,
        input_hash: str,
        sources: list[dict[str, Any]],
    ) -> None:
        self.tx.execute(
            "INSERT INTO run_inputs VALUES (?, ?, ?, ?, ?)", (run_id, message_id, source_ids, input_json, input_hash)
        )
        for ordinal, source in enumerate(sources):
            self.tx.execute(
                "INSERT INTO run_source_messages VALUES (?, ?, ?, ?)",
                (run_id, ordinal, source["id"], source["version"]),
            )

    def run(self, run_id: str) -> sqlite3.Row:
        row = self.history.run(run_id)
        if row is None:
            raise StorageError("Unknown Run")
        return row


@dataclass(frozen=True, slots=True)
class SqlitePreflightReader:
    reader: sqlite3.Connection | SqliteUnitOfWork

    def workspace(self, session_id: str) -> sqlite3.Row | None:
        return cast(
            sqlite3.Row | None,
            self.reader.execute(
                """SELECT w.*, s.archived_at FROM sessions AS s JOIN workspaces AS w
               ON w.id=s.workspace_id WHERE s.id=?""",
                (session_id,),
            ).fetchone(),
        )

    def catalog_owner(self, artifact_id: str) -> str | None:
        row = self.reader.execute("SELECT owner_id FROM catalog_artifacts WHERE id=?", (artifact_id,)).fetchone()
        return None if row is None else str(row["owner_id"])

    def provider(self, config_id: str, version: int) -> sqlite3.Row | None:
        return cast(
            sqlite3.Row | None,
            self.reader.execute(
                """SELECT p.* FROM provider_configurations AS p
               JOIN provider_configuration_heads AS h USING(config_id,config_version)
               WHERE p.config_id=? AND p.config_version=? AND h.revoked_at IS NULL""",
                (config_id, version),
            ).fetchone(),
        )

    def catalog(self, artifact_id: str, owner_id: str) -> sqlite3.Row | None:
        return cast(
            sqlite3.Row | None,
            self.reader.execute(
                "SELECT * FROM catalog_artifacts WHERE id=? AND owner_id=?", (artifact_id, owner_id)
            ).fetchone(),
        )

    def tool(self, tool_id: str, version: int, owner_id: str) -> sqlite3.Row | None:
        return cast(
            sqlite3.Row | None,
            self.reader.execute(
                """SELECT d.tool_ref,d.definition,a.status,a.revision FROM tool_definitions AS d
               JOIN tool_availability AS a USING(tool_id,version,owner_id)
               WHERE d.tool_id=? AND d.version=? AND d.owner_id=?""",
                (tool_id, version, owner_id),
            ).fetchone(),
        )
