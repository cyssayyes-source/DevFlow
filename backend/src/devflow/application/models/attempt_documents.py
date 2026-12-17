"""Bind unchanged model.v2 originals to explicit model-attempt.v1 requests.

These checks establish metadata correspondence, not artifact authorization,
business adoption, or permission to dispatch another attempt.
"""

from __future__ import annotations

from contracts.model_attempt_v1 import validate_attempt_request
from contracts.validation import ContractError
from devflow.application.models.ports import JsonObject

from devflow.application.models.documents_v2 import validate_model_document, validate_model_output


_FIELDS = ("model_profile", "role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")


def _require(condition: bool) -> None:
    if not condition:
        raise ContractError("Model attempt artifact rejected", "MODEL_ATTEMPT_ARTIFACT_INVALID")


def validate_attempt_continuation(continuation: JsonObject, *, request: JsonObject) -> None:
    """Verify the exact original continuation without forging an old attempt."""
    validate_attempt_request(request)
    validate_model_document("ContinuationRef", continuation)
    step = request["step"]
    _require(all(continuation[key] == step[key] for key in _FIELDS))
    _require(continuation["source_run_id"] == step["context"]["run_id"])
    _require(continuation["source_model_step_id"] == step["model_step_id"])
    _require(continuation["source_attempt_id"] == request["attempt_id"])


def validate_attempt_output(output: JsonObject, *, request: JsonObject) -> None:
    """Validate retained v2 output/provenance and bind the full new request."""
    validate_attempt_request(request)
    # ModelOutput validation already checks the original continuation reference
    # against the output's source, profile and tool bindings.
    validate_model_output(output)
    step = request["step"]
    _require(all(output[key] == step[key] for key in ("context", "model_step_id", *_FIELDS)))
    _require(output["attempt_id"] == request["attempt_id"])

