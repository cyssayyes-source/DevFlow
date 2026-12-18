"""Secretless confirmation receipts and one-shot generation execution."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import sqlite3
from typing import Any, Protocol

from contracts.validation import loads
from devflow.application.common.credentials import CredentialError, SecretValue
from devflow.application.common.errors import (
    AdmissionDenied,
    ArtifactError,
    IdempotencyConflict,
    RunCreationError,
    StorageError,
)
from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.common.serialization import request_digest
from devflow.application.common.time import utc_timestamp
from devflow.application.common.workers import run_joined_worker
from devflow.application.runs.creation_intents import validate_intent_identifier
from devflow.application.runs.ports import RunRow
from devflow.application.runs.snapshots import encode_snapshot


class ConfirmationIntents(Protocol):
    def confirm(
        self, intent_id: str, *, digest: str, confirmation_scope: str, confirmation_id: str
    ) -> dict[str, Any]: ...


class ConfirmationCredentials(Protocol):
    def install(
        self, intent_id: str, *, digest: str, confirmation_scope: str, confirmation_id: str, secret: SecretValue
    ) -> str: ...


def receipt_request(reference: dict[str, Any], confirmation_id: str) -> dict[str, Any]:
    return {"intent": reference, "confirmation_id": confirmation_id}


def stage_receipt(
    tx: BusinessUnitOfWork,
    reference: dict[str, Any],
    confirmation_id: str,
    instance_id: str,
    now: datetime,
) -> None:
    """The caller must verify the original unused intent and commit in this same transaction."""
    tx.store_receipt(
        "generation_confirm:" + reference["intent_id"],
        "receive",
        receipt_request(reference, confirmation_id),
        202,
        {
            "version": "devflow.generation-received.v1",
            "intent": reference,
            "confirmation_id": confirmation_id,
            "instance_id": instance_id,
        },
        utc_timestamp(now),
    )


def verified_receipt(receipt: RunRow | None, reference: dict[str, Any]) -> dict[str, Any] | None:
    if receipt is None:
        return None
    try:
        value = loads(receipt["response_body"])
        if (
            type(value) is not dict
            or set(value) != {"version", "intent", "confirmation_id", "instance_id"}
            or value["version"] != "devflow.generation-received.v1"
            or encode_snapshot(value["intent"]) != encode_snapshot(reference)
            or encode_snapshot(value) != receipt["response_body"]
            or receipt["response_status"] != 202
        ):
            raise ValueError("Original confirmation receipt differs")
        validate_intent_identifier(value["confirmation_id"])
        validate_intent_identifier(value["instance_id"])
        if receipt["request_hash"] != request_digest(receipt_request(reference, value["confirmation_id"])):
            raise ValueError("Original confirmation request differs")
        return value
    except (ValueError, TypeError, KeyError, RunCreationError) as error:
        raise StorageError("GENERATION_RECEIPT_CORRUPT") from error


@dataclass(slots=True)
class Confirmation:
    confirmation_id: str
    running: bool = True
    execution: str = "not_started"
    error_code: str | None = None


def failure_code(error: Exception) -> str:
    # Expose categories only, never provider/body/path text from exceptions.
    if isinstance(error, IdempotencyConflict):
        return "GENERATION_CONFLICT"
    if isinstance(error, CredentialError):
        return "GENERATION_CREDENTIAL_UNAVAILABLE"
    if isinstance(error, RunCreationError):
        return "GENERATION_CREATION_REFUSED"
    return "GENERATION_ADMISSION_REFUSED"


async def execute_confirmation(
    reference: dict[str, Any],
    record: Confirmation,
    secret: SecretValue,
    *,
    accept: Callable[[dict[str, Any], str], None],
    intents: ConfirmationIntents,
    credentials: ConfirmationCredentials,
    start_confirmed: Callable[[str], object],
    confirmations: dict[str, Confirmation],
    storage_fault: Callable[[], None],
) -> None:
    """Persist acceptance before confirming the Run or installing its credential."""
    intent_id = reference["intent_id"]
    confirmation_id = record.confirmation_id
    accepted = False
    try:
        accept(reference, confirmation_id)
        accepted = True
        if len(confirmations) >= 64:
            # Completed observations may expire; durable receive receipts never do.
            oldest = next(key for key, value in confirmations.items() if not value.running)
            del confirmations[oldest]
        confirmations[intent_id] = record
        run = await run_joined_worker(
            lambda: intents.confirm(
                intent_id,
                digest=reference["sha256"],
                confirmation_scope=reference["confirmation_scope"],
                confirmation_id=confirmation_id,
            )
        )
        credentials.install(
            intent_id,
            digest=reference["sha256"],
            confirmation_scope=reference["confirmation_scope"],
            confirmation_id=confirmation_id,
            secret=secret,
        )
        record.execution = "starting"
        start_confirmed(run["id"])
        record.execution = "started"
    except asyncio.CancelledError:
        record.error_code = "GENERATION_OPERATION_INTERRUPTED"
        raise
    except (AdmissionDenied, RunCreationError, IdempotencyConflict, CredentialError) as error:
        if not accepted:
            raise
        record.error_code = failure_code(error)
        if record.execution == "starting":
            record.execution = "failed"
    except (StorageError, sqlite3.DatabaseError, ArtifactError):
        record.error_code = "GENERATION_STORAGE_UNAVAILABLE"
        storage_fault()
        raise
    except Exception:
        record.error_code = "GENERATION_OPERATION_FAILED"
        if record.execution == "starting":
            record.execution = "failed"
    finally:
        del secret
        record.running = False
