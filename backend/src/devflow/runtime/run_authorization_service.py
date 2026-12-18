"""Withdraw one consumed native authorization and persist its original cancellation."""

from __future__ import annotations

import sqlite3
from typing import Any

from contracts.validation import validate
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import run_revocations, runs
from devflow.infrastructure.sqlite.database import request_digest
from devflow.runtime.cancellation import RunCancellationService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.runs.queued_cancellation import cancel_queued
from devflow.infrastructure.sqlite.repositories.run_cancellation import SqliteQueuedCancellationLedger
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.snapshots import encode_snapshot as _encode, snapshot_hash as _hash
from devflow.application.common.time import utc_timestamp
from devflow.application.runs.revocations import verify_revocation_receipt
from devflow.application.runs.cancel import TERMINAL as _TERMINAL


def _revocation_receipt(tx: SqliteUnitOfWork, prior: sqlite3.Row, intent: sqlite3.Row) -> dict[str, Any]:
    receipt = None
    if prior["cancellation_key"] is not None:
        receipt = run_revocations.cancellation_receipt(tx, intent["run_id"], prior["cancellation_key"])
    return verify_revocation_receipt(prior, intent, receipt)


class RunAuthorizationService:
    """Trusted native caller only; no authority is obtained from an HTTP body.

    Composition supplies the original cancellation service and native scope.
    A repeated command reads its original response and re-signals the same
    execution. Receipt replay never creates or starts another Run.
    """

    def __init__(self, intents: RunCreationIntentService, cancellation: RunCancellationService) -> None:
        if (cancellation.scheduler.owner is not intents.owner or cancellation.database is not intents.database
                or cancellation.scheduler.health is not intents.runs.health):
            raise ValueError("Authorization requires the original creation and execution owners")
        self.intents, self.cancellation = intents, cancellation
        self.scheduler, self.database = cancellation.scheduler, intents.database

    def revoke(self, intent_id: str, *, digest: str, confirmation_scope: str,
               expected_run_version: int, idempotency_key: str) -> dict[str, Any]:
        validate("api.schema.json", {"expected_run_version": expected_run_version}, "VersionRequest", version=2)
        if type(idempotency_key) is not str or not 1 <= len(idempotency_key) <= 128:
            raise ValueError("A bounded original command key is required")
        request = {"intent_id": intent_id, "digest": digest, "confirmation_scope": confirmation_scope,
                   "expected_run_version": expected_run_version}
        identity = None
        with self.scheduler.health.lifecycle.operation():
            try:
                with self.database.transaction() as tx:
                    intent, document = self.intents.load_verified(tx, intent_id, digest=digest,
                        confirmation_scope=confirmation_scope)
                    if intent["status"] != "consumed":
                        raise AdmissionDenied("RUN_AUTHORIZATION_NOT_CONSUMED")
                    self.intents.verified_receipt(tx, intent, document)
                    prior = run_revocations.original(tx, intent_id)
                    if prior is not None:
                        if prior["idempotency_key"] != idempotency_key or prior["request_hash"] != request_digest(request):
                            raise IdempotencyConflict("Authorization already has its original revocation command")
                        response = _revocation_receipt(tx, prior, intent)
                    else:
                        self.scheduler.authorize_run(tx, intent["run_id"], require_native=True)
                        run = runs.run_state(tx, intent["run_id"])
                        assert run is not None
                        if run["version"] != expected_run_version:
                            raise AdmissionDenied("RUN_VERSION_CONFLICT")
                        now = utc_timestamp(self.scheduler.clock())
                        cancellation_key = None
                        if run["status"] == "queued":
                            ledger = SqliteQueuedCancellationLedger(tx, self.cancellation.messages)
                            response = cancel_queued(ledger, run, now)
                        elif run["status"] in _TERMINAL:
                            response = {"run_id": run["id"], "status": run["status"], "run_version": run["version"],
                                        "result_message_id": run["result_message_id"]}
                        else:
                            identity = GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                run["graph_version"], run["state_schema_version"])
                            cancellation_key = "grant_revoke_" + request_digest({"intent": intent_id, "key": idempotency_key})
                            response = self.cancellation.request_cancel_in(tx, identity,
                                expected_run_version=expected_run_version, idempotency_key=cancellation_key)
                        response = response | {"intent_id": intent_id, "authorization": "revoked"}
                        encoded = _encode(response)
                        run_revocations.record(
                            tx, intent_id=intent_id, run_id=intent["run_id"], key=idempotency_key,
                            request_hash=request_digest(request), response=encoded, response_hash=_hash(encoded),
                            cancellation_key=cancellation_key, revoked_at=now,
                        )
                        tx.commit()
                if (response.get("identity") is not None and (intent["worker_id"], intent["instance_id"]) == (
                        self.intents.owner.worker_id, self.intents.owner.instance_id)):
                    identity = GraphIdentity(**response["identity"])
                    if response["status"] == "cancelling":
                        self.cancellation.signal_stop(identity)
                return response
            except IdempotencyConflict:
                raise
            except (StorageError, sqlite3.DatabaseError):
                if self.scheduler.health.snapshot().status != "storage_fault":
                    self.scheduler.health.storage_fault("RUN_AUTHORIZATION_STORAGE_UNAVAILABLE")
                raise
