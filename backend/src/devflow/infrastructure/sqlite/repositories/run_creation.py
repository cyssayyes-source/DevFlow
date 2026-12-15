"""Run creation persistence bound to the caller's transaction."""

from dataclasses import dataclass
import sqlite3
from typing import Any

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
