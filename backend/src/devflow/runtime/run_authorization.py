"""Original native confirmation facts, shared by creation and execution fences."""

from __future__ import annotations

from dataclasses import asdict
import sqlite3
from typing import Any, cast

from contracts.validation import loads
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.database import request_digest
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.application.runs.snapshots import encode_snapshot as _encode, snapshot_hash as _hash
from devflow.application.common.errors import RunCreationError


def creation_document(row: sqlite3.Row) -> dict[str, Any]:
    try:
        if (len(row["document"].encode("utf-8")) > 8 * 1024 * 1024
                or _hash(row["document"]) != row["document_hash"]):
            raise ValueError("Stored intent bytes differ")
        document = loads(row["document"])
        if (not isinstance(document, dict) or _encode(document) != row["document"]
                or document["version"] != "devflow.run-creation-intent.v1"
                or any(not isinstance(document.get(key), dict) for key in (
                    "backend_identity", "storage_binding", "configuration", "request"))
                or any(document[key] != row[key] for key in (
                    "id", "session_id", "idempotency_key", "worker_id", "instance_id",
                    "confirmation_scope", "created_at", "expires_at"))):
            raise ValueError("Stored intent binding differs")
        return cast(dict[str, Any], document)
    except (ValueError, KeyError, TypeError, AttributeError, RunCreationError) as error:
        raise StorageError("RUN_CREATION_INTENT_CORRUPT") from error


def creation_receipt(reader: SqliteUnitOfWork | sqlite3.Connection, row: sqlite3.Row,
                     document: dict[str, Any]) -> dict[str, Any]:
    receipt = reader.execute("SELECT * FROM command_receipts WHERE scope=? AND idempotency_key=?",
        ("create_run:" + row["session_id"], row["idempotency_key"])).fetchone()
    config = reader.execute("SELECT * FROM run_configurations WHERE run_id=?", (row["run_id"],)).fetchone()
    inputs = reader.execute("SELECT * FROM run_inputs WHERE run_id=?", (row["run_id"],)).fetchone()
    try:
        if (receipt is None or config is None or inputs is None
                or receipt["response_status"] != 201 or receipt["request_hash"] != request_digest(document["request"])
                or _hash(receipt["response_body"]) != row["receipt_hash"]
                or _hash(config["config_snapshot"]) != config["config_hash"]
                or _hash(inputs["input_snapshot"]) != inputs["input_hash"]):
            raise ValueError("Original receipt bytes differ")
        original, configuration, source = (loads(receipt["response_body"]),
            loads(config["config_snapshot"]), loads(inputs["input_snapshot"]))
        if (original.get("id") != row["run_id"] or original.get("session_id") != row["session_id"]
                or configuration.get("creation_intent_id") != row["id"]
                or configuration.get("creation_intent_hash") != row["document_hash"]
                or any(_encode(configuration.get(key)) != _encode(value)
                       for key, value in document["configuration"].items())
                or _encode(source.get("source_messages")) != _encode(document["sources"])
                or _encode(loads(inputs["source_message_ids"])) != _encode([item["id"] for item in document["sources"]])
                or source.get("trigger_message", {}).get("content") != document["request"]["text"]
                or source.get("config_hash") != config["config_hash"]):
            raise ValueError("Original creation facts differ")
        return cast(dict[str, Any], original)
    except (ValueError, KeyError, TypeError, AttributeError, RunCreationError) as error:
        raise StorageError("RUN_CREATION_RECEIPT_CORRUPT") from error


def require_run_authorization(tx: SqliteUnitOfWork, run_id: str, *, owner: BackendOwner | None,
                              require_native: bool = False, allow_revoked: bool = False) -> None:
    """Check marked Runs even at internal entry points; never infer a native grant.

    Completely unmarked historical/internal Runs remain internal capabilities.
    The native-only entry point rejects them. Intent expiry limits confirmation,
    not the lifetime of an already consumed Run.
    """
    row = tx.execute("SELECT r.session_id,r.worker_id,r.execution_epoch,c.config_snapshot,c.config_hash "
        "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,)).fetchone()
    if row is None:
        raise AdmissionDenied("RUN_CONFIGURATION_UNAVAILABLE")
    try:
        if _hash(row["config_snapshot"]) != row["config_hash"]:
            raise ValueError("Run configuration hash differs")
        config = loads(row["config_snapshot"])
        if not isinstance(config, dict):
            raise ValueError("Run configuration is not an object")
    except (ValueError, TypeError) as error:
        raise StorageError("RUN_AUTHORIZATION_CONFIGURATION_CORRUPT") from error
    intent = tx.execute("SELECT * FROM run_creation_intents WHERE run_id=?", (run_id,)).fetchone()
    markers = {"creation_intent_id", "creation_intent_hash"} & config.keys()
    if intent is None and not markers:
        if require_native:
            raise AdmissionDenied("RUN_NATIVE_CONFIRMATION_REQUIRED")
        return
    if (intent is None or len(markers) != 2 or intent["status"] != "consumed"
            or intent["id"] != config["creation_intent_id"] or intent["document_hash"] != config["creation_intent_hash"]
            or intent["session_id"] != row["session_id"]):
        raise StorageError("RUN_AUTHORIZATION_BINDING_CORRUPT")
    document = creation_document(intent)
    creation_receipt(tx, intent, document)
    if owner is None:
        raise AdmissionDenied("RUN_AUTHORIZATION_OWNER_REQUIRED")
    try:
        owner.require_current(tx)
    except OSError as error:
        raise StorageError("RUN_AUTHORIZATION_OWNER_STORAGE_UNAVAILABLE") from error
    if ((intent["worker_id"], intent["instance_id"]) != (owner.worker_id, owner.instance_id)
            or document["backend_identity"] != asdict(owner.identity)
            or document["storage_binding"] != owner.storage_binding
            or (row["execution_epoch"] > 0 and row["worker_id"] != owner.worker_id)):
        raise AdmissionDenied("RUN_AUTHORIZATION_OWNER_CHANGED")
    if not allow_revoked and tx.execute("SELECT 1 FROM run_authorization_revocations WHERE run_id=?", (run_id,)).fetchone():
        raise AdmissionDenied("RUN_AUTHORIZATION_REVOKED")
