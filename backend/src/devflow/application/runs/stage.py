"""Stage one Run and its immutable inputs. The caller owns commit and rollback."""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol, cast
from uuid import uuid4

from contracts.logical_run_v1 import CONTRACT_VERSION as LOGICAL_RUN_CONTRACT
from contracts.validation import loads
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import RunCreationError
from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.runs import history
from devflow.application.runs.create import PreparedRun, require_creation_intent, require_preflight, validate_creation
from devflow.application.runs.events import event_request
from devflow.application.runs.ports import RunRow
from devflow.application.runs.projections import run_projection
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


class CreationLedger(Protocol):
    @property
    def tx(self) -> BusinessUnitOfWork: ...

    @property
    def history(self) -> history.HistoryReader: ...

    def intent(self, session_id: str, key: str) -> tuple[str, str] | None: ...

    def has_receipt(self, scope: str, key: str) -> bool: ...

    def has_active_run(self, session_id: str) -> bool: ...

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
    ) -> None: ...

    def create_message(self, message: dict[str, Any]) -> dict[str, Any]: ...

    def insert_input(
        self,
        run_id: str,
        message_id: str,
        source_ids: str,
        input_json: str,
        input_hash: str,
        sources: list[dict[str, Any]],
    ) -> None: ...

    def run(self, run_id: str) -> RunRow: ...


def stage_creation(
    ledger: CreationLedger,
    session_id: str,
    request: dict[str, Any],
    *,
    idempotency_key: str,
    prepared: PreparedRun | None,
    issuer: object,
    creation_intent_id: str | None,
    expected_sources: str | None,
    require_ready: Callable[[], None],
    recheck: Callable[[dict[str, Any], ProviderBinding], None],
) -> dict[str, Any]:
    tx = ledger.tx
    validate_creation(session_id, request, idempotency_key)
    encoded_request = encode_snapshot(request)
    request = loads(encoded_request)
    scope = "create_run:" + session_id
    require_creation_intent(ledger.intent(session_id, idempotency_key), creation_intent_id)
    if creation_intent_id is not None and ledger.has_receipt(scope, idempotency_key):
        raise RunCreationError("RUN_CREATION_RECEIPT_CONFLICT")
    receipt = tx.find_receipt(scope, idempotency_key, request)
    if receipt is not None:
        return cast(dict[str, Any], receipt.response_body)
    require_ready()
    prepared = require_preflight(prepared, issuer, session_id, encoded_request)
    configuration = loads(prepared.configuration)
    recheck(configuration, prepared.binding)
    if ledger.has_active_run(session_id):
        raise RunCreationError("SESSION_HAS_ACTIVE_RUN")
    strategy = configuration.get("context_selection")
    selection_version = history.selection_version(request, strategy)
    if expected_sources is not None and request.get("history_selection") == "automatic.v1":
        frozen = loads(expected_sources)
        sources = history.source_messages(
            ledger.history, session_id, [item["id"] for item in frozen],
            include_applied=selection_version == history.HISTORY_V2,
        )
    else:
        sources = history.selected_sources(ledger.history, session_id, request, context_selection=strategy)
    if expected_sources is not None and encode_snapshot(sources) != expected_sources:
        raise RunCreationError("RUN_CREATION_SOURCES_CHANGED")
    now = datetime.now(timezone.utc)
    deadline_at = None
    logical = request.get("contract_version") == LOGICAL_RUN_CONTRACT
    if not logical:
        try:
            deadline = now + timedelta(seconds=request["budget"]["deadline_seconds"])
        except OverflowError:
            raise RunCreationError("BUDGET_LIMIT_UNSUPPORTED") from None
        deadline_at = deadline.isoformat().replace("+00:00", "Z")
    created_at = now.isoformat().replace("+00:00", "Z")
    run_id, message_id = "run_" + uuid4().hex, "message_" + uuid4().hex
    configuration.update(run_id=run_id, deadline_at=deadline_at)
    policy = {
        "schema_version": 2 if logical else 1,
        "run_id": run_id,
        "workspace_id": configuration["workspace_id"],
        "root_identity": configuration["root_identity"],
        "canonical_root": configuration["canonical_root"],
        "preset": "ask",
        "rule_version": (
            "approved-process-v1"
            if configuration.get("process_tools")
            else "approved-patch-v1"
            if configuration.get("patch_tools")
            else "readonly-v1"
        ),
        "execution_mode": "controlled_local",
        "catalog": configuration["catalog"],
        "tools": configuration["tools"],
        "capabilities": configuration["capabilities"],
        "network": "unrestricted_local" if configuration.get("process_tools") else "none",
        "environment": "minimal.v1" if configuration.get("process_tools") else "none",
        "sensitive_files": "file_tools_denied_process_unisolated" if configuration.get("process_tools") else "denied",
        "side_effects": "approval_required"
        if configuration.get("patch_tools") or configuration.get("process_tools")
        else "unavailable",
        **({"execution_limits": configuration["execution_limits"]} if logical else {"budget": configuration["budget"]}),
    }
    configuration["execution_policy"] = policy
    configuration["execution_policy_digest"] = snapshot_hash(encode_snapshot(policy))
    config_json = encode_snapshot(configuration)
    config_hash = snapshot_hash(config_json)
    ledger.insert_run(
        run_id,
        session_id,
        created_at,
        prepared.binding,
        request["model"]["model_id"],
        configuration,
        config_json,
        config_hash,
        None if logical else encode_snapshot(request["budget"]),
    )
    tx.append_events(
        event_request(
            tx.transaction_id,
            run_id,
            version=1,
            last_seq=0,
            kind="run.created",
            occurred_at=created_at,
            payload={
                "session_id": session_id,
                "workspace_id": configuration["workspace_id"],
                "status": "queued",
                "execution_mode": "controlled_local",
                "provider_id": prepared.binding.provider_id,
                "model_id": request["model"]["model_id"],
                "api_profile": prepared.binding.api_profile,
            },
        )
    )
    message = ledger.create_message(
        {
            "id": message_id,
            "session_id": session_id,
            "run_id": run_id,
            "role": "user",
            "status": "final",
            "version": 1,
            "content": request["text"],
            "content_offset": len(request["text"]),
            "content_hash": snapshot_hash(request["text"]),
            "created_at": created_at,
            "source_model_step_id": None,
            "source_attempt_id": None,
            "source_input_entry_id": None,
            "based_input_seq": 0,
            "context_revision": 0,
            "usage_class": "process",
            "superseded_reason": None,
        }
    )
    input_json = encode_snapshot(
        {
            "schema_version": 1,
            "run_id": run_id,
            "trigger_message": message,
            "source_messages": sources,
            "selection_version": selection_version,
            "config_hash": config_hash,
        }
    )
    ledger.insert_input(
        run_id,
        message_id,
        encode_snapshot([source["id"] for source in sources]),
        input_json,
        snapshot_hash(input_json),
        sources,
    )
    row = ledger.run(run_id)
    result = run_projection(row, configuration)
    tx.store_receipt(scope, idempotency_key, request, 201, result, created_at)
    require_ready()
    return result
