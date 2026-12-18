"""Run creation contract, trusted preflight proof and intent ownership."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from contracts.logical_run_v1 import encode_logical_request
from contracts.validation import validate
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import RunCreationError


def validate_request(request: dict[str, Any]) -> bool:
    if isinstance(request, dict) and "contract_version" in request:
        # The durable v1 intent format pre-dates the versioned automatic-history wire request.
        # Keep validating its original fields without changing the request or its receipt digest.
        if request.get("history_selection") == "automatic.v1":
            encode_logical_request({key: value for key, value in request.items() if key != "history_selection"})
        else:
            encode_logical_request(request)
        return True
    validate("api.schema.json", request, "CreateRunRequest", version=2)
    return False


@dataclass(frozen=True, slots=True)
class PreparedRun:
    """In-process proof issued after trusted preflight, never accepted from HTTP."""

    session_id: str
    request: str
    binding: ProviderBinding
    configuration: str
    _issuer: object = field(repr=False, compare=False)


def validate_creation(session_id: str, request: dict[str, Any], idempotency_key: str) -> None:
    validate("common.schema.json", session_id, "Id", version=2)
    validate_request(request)
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
        raise RunCreationError("IDEMPOTENCY_KEY_REQUIRED")


def validate_preflight_policy(
    request: dict[str, Any],
    *,
    permission_preset: str,
    logical: bool,
    binding: ProviderBinding,
    graph_version: str,
    state_schema_version: int,
    capabilities: frozenset[str],
    logical_graphs: Mapping[str, int],
) -> None:
    """Validate immutable Run policy inputs before observing external resources."""
    if permission_preset != "ask":
        raise RunCreationError("PERMISSION_PRESET_UNSUPPORTED")
    if request["execution_mode"] != "controlled_local":
        raise RunCreationError("EXECUTION_CAPABILITY_UNAVAILABLE")
    if not isinstance(binding, ProviderBinding):
        raise RunCreationError("PROVIDER_BINDING_REQUIRED")
    model = request["model"]
    if (model["provider_id"] != binding.provider_id
            or model["api_profile"] != binding.api_profile
            or model.get("configuration_ref", binding.config_id) != binding.config_id):
        raise RunCreationError("PROVIDER_BINDING_MISMATCH")
    validate("common.schema.json", graph_version, "Id", version=2)
    validate("common.schema.json", state_schema_version, "Version", version=2)
    if (logical != (graph_version in logical_graphs)
            or logical and (type(state_schema_version) is not int
                            or state_schema_version != logical_graphs.get(graph_version))):
        raise RunCreationError("RUN_PROFILE_LIMIT_MODE_MISMATCH")
    if not isinstance(capabilities, frozenset) or any(
        not isinstance(value, str) or not value or len(value) > 128 for value in capabilities
    ):
        raise RunCreationError("EXECUTION_CAPABILITY_UNAVAILABLE")


def require_creation_intent(
    intent: tuple[str, str] | None, creation_intent_id: str | None,
) -> None:
    if intent is not None and intent[0] != creation_intent_id:
        raise RunCreationError("RUN_CREATION_INTENT_REQUIRED")
    if creation_intent_id is not None and (intent is None or intent[1] != "prepared"):
        raise RunCreationError("RUN_CREATION_INTENT_CONFLICT")


def require_preflight(
    prepared: PreparedRun | None, issuer: object, session_id: str, encoded_request: str,
) -> PreparedRun:
    if (not isinstance(prepared, PreparedRun) or prepared._issuer is not issuer
            or prepared.session_id != session_id or prepared.request != encoded_request):
        raise RunCreationError("RUN_PREFLIGHT_REQUIRED")
    return prepared
