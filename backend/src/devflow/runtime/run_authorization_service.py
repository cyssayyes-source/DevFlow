"""Withdraw one consumed native authorization and persist its original cancellation."""

from __future__ import annotations

import sqlite3
from typing import Any, cast

from contracts.validation import loads, validate
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.database import request_digest
from devflow.runtime.cancellation import RunCancellationService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.queued_cancellation import cancel_never_started_in
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.snapshots import encode_snapshot as _encode, snapshot_hash as _hash
from devflow.application.common.time import utc_timestamp


_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


def _revocation_receipt(tx: SqliteUnitOfWork, prior: sqlite3.Row, intent: sqlite3.Row) -> dict[str, Any]:
    try:
        response = loads(prior["response"])
        if (not isinstance(response, dict) or _hash(prior["response"]) != prior["response_hash"]
                or _encode(response) != prior["response"] or prior["run_id"] != intent["run_id"]
                or response.get("intent_id") != intent["id"] or response.get("run_id") != intent["run_id"]
                or response.get("authorization") != "revoked"
                or type(response.get("run_version")) is not int or response["run_version"] < 1):
            raise ValueError("Original revocation response differs")
        if prior["cancellation_key"] is not None:
            receipt = tx.execute("SELECT response_body,response_status FROM command_receipts WHERE scope=? "
                "AND idempotency_key=?", ("cancel:" + intent["run_id"], prior["cancellation_key"])).fetchone()
            body = loads(receipt["response_body"]) if receipt is not None else None
            if (not isinstance(body, dict) or receipt is None or receipt["response_status"] != 202
                    or body.get("status") != "cancelling" or body.get("command_id") != prior["cancellation_key"]
                    or not isinstance(body.get("identity"), dict)
                    or body["identity"].get("run_id") != intent["run_id"]
                    or _encode(body | {"intent_id": intent["id"], "authorization": "revoked"}) != prior["response"]):
                raise ValueError("Original cancellation response differs")
        elif (response.get("status") not in _TERMINAL or type(response.get("result_message_id")) is not str
                or not response["result_message_id"] or "identity" in response or "command_id" in response):
            raise ValueError("Original terminal response differs")
        return cast(dict[str, Any], response)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise StorageError("RUN_AUTHORIZATION_RECEIPT_CORRUPT") from error


class RunAuthorizationService:
    """Trusted native caller only; no authority is obtained from an HTTP body.

    Composition supplies the original cancellation service and native scope.
    A repeated command reads its original response and re-signals the same
    execution. Receipt replay never creates or starts another Run.
    """

    def __init__(self, intents: RunCreationIntentService, cancellation: RunCancellationService) -> None:
        if (cancellation.scheduler.owner is not intents.owner or cancellation.database is not intents.database
                or cancellation.scheduler.health is not intents.runs._health):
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
                    intent, document = self.intents._load(tx, intent_id, digest=digest,
                        confirmation_scope=confirmation_scope)
                    if intent["status"] != "consumed":
                        raise AdmissionDenied("RUN_AUTHORIZATION_NOT_CONSUMED")
                    self.intents._receipt(tx, intent, document)
                    prior = tx.execute("SELECT * FROM run_authorization_revocations WHERE intent_id=?",
                                       (intent_id,)).fetchone()
                    if prior is not None:
                        if prior["idempotency_key"] != idempotency_key or prior["request_hash"] != request_digest(request):
                            raise IdempotencyConflict("Authorization already has its original revocation command")
                        response = _revocation_receipt(tx, prior, intent)
                    else:
                        self.scheduler._authorize_run(tx, intent["run_id"], require_native=True)
                        run = tx.execute("SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
                            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (intent["run_id"],)).fetchone()
                        assert run is not None
                        if run["version"] != expected_run_version:
                            raise AdmissionDenied("RUN_VERSION_CONFLICT")
                        now = utc_timestamp(self.scheduler.clock())
                        cancellation_key = None
                        if run["status"] == "queued":
                            response = cancel_never_started_in(tx, run, now=now, messages=self.cancellation.messages)
                        elif run["status"] in _TERMINAL:
                            response = {"run_id": run["id"], "status": run["status"], "run_version": run["version"],
                                        "result_message_id": run["result_message_id"]}
                        else:
                            identity = GraphIdentity(run["id"], run["graph_thread_id"], run["execution_epoch"],
                                run["graph_version"], run["state_schema_version"])
                            cancellation_key = "grant_revoke_" + request_digest({"intent": intent_id, "key": idempotency_key})
                            response = self.cancellation._request_cancel_in(tx, identity,
                                expected_run_version=expected_run_version, idempotency_key=cancellation_key)
                        response = response | {"intent_id": intent_id, "authorization": "revoked"}
                        encoded = _encode(response)
                        tx.execute("INSERT INTO run_authorization_revocations VALUES(?,?,?,?,?,?,?,?)",
                            (intent_id, intent["run_id"], idempotency_key, request_digest(request), encoded,
                             _hash(encoded), cancellation_key, now))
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
