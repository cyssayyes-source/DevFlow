"""Original native confirmation facts, shared by creation and execution fences."""

from __future__ import annotations

from dataclasses import asdict
import sqlite3
from typing import Any

from contracts.validation import loads
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import run_revocations
from devflow.infrastructure.sqlite.repositories import run_intents
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.application.runs.snapshots import snapshot_hash as _hash
from devflow.application.runs.intent_documents import creation_document
from devflow.application.runs.intent_receipts import verify_creation_receipt


def creation_receipt(reader: SqliteUnitOfWork | sqlite3.Connection, row: sqlite3.Row,
                     document: dict[str, Any]) -> dict[str, Any]:
    receipt, config, inputs = run_intents.receipt_facts(reader, row)
    return verify_creation_receipt(row, document, receipt, config, inputs)


def require_run_authorization(tx: SqliteUnitOfWork, run_id: str, *, owner: BackendOwner | None,
                              require_native: bool = False, allow_revoked: bool = False) -> None:
    """Check marked Runs even at internal entry points; never infer a native grant.

    Completely unmarked historical/internal Runs remain internal capabilities.
    The native-only entry point rejects them. Intent expiry limits confirmation,
    not the lifetime of an already consumed Run.
    """
    row = run_intents.authorization(tx, run_id)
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
    intent = run_intents.for_run(tx, run_id)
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
    if not allow_revoked and run_revocations.revoked(tx, run_id):
        raise AdmissionDenied("RUN_AUTHORIZATION_REVOKED")
