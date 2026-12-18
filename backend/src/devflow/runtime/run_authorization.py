"""Original native confirmation facts, shared by creation and execution fences."""

from __future__ import annotations

from dataclasses import asdict
import sqlite3
from typing import Any

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import run_intents
from devflow.infrastructure.sqlite.repositories.run_authorization_reader import SqliteRunAuthorizationReader
from devflow.runtime.owners import BackendOwner
from devflow.application.runs.intent_receipts import verify_creation_receipt
from devflow.application.runs.authorization import AuthorizationOwner, require_run_authorization as authorize_run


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
    authorization_owner = None if owner is None else AuthorizationOwner(
        owner.worker_id, owner.instance_id, asdict(owner.identity), owner.storage_binding,
    )
    authorize_run(
        SqliteRunAuthorizationReader(tx),
        run_id,
        owner=authorization_owner,
        require_native=require_native,
        allow_revoked=allow_revoked,
        require_current_owner=None if owner is None else lambda: owner.require_current(tx),
    )
