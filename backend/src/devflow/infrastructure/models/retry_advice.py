"""Pure bounded Retry-After parsing and request-bound immutable evidence codec."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from hashlib import sha256
import json
import math
from typing import NoReturn

from contracts.modules_v2 import validate_module_request, validate_module_response
from contracts import model_attempt_v1
from contracts.validation import ContractError, loads, validate
from devflow.application.models.ports import JsonObject
from devflow.runtime.ports.model_retry import RetryAfter

from .documents_v2 import validate_model_document


MAX_ADVICE_BYTES = 4096
RETRY_SCHEMA_URI = "https://schemas.devflow.invalid/model-retry/v1/retry.schema.json"
RETRY_CODEC = "devflow.model-retry.v1"


def _reject() -> NoReturn:
    raise ContractError("Model retry advice rejected", "MODEL_RETRY_ADVICE_INVALID")


def _stamp(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        _reject()
    return value.astimezone(timezone.utc).isoformat()


def _code(status: int) -> str:
    if type(status) is not int or (status != 429 and not 500 <= status <= 599):
        _reject()
    return "MODEL_RATE_LIMITED" if status == 429 else "MODEL_SERVICE_ERROR"


def parse_retry_after(values: tuple[str, ...], *, status_code: int, received_at: datetime) -> RetryAfter | None:
    """Accept one delta-seconds or canonical IMF-fixdate using local receive time.

    Invalid, duplicate, expired and over-60-second values provide no advice.
    Header text is never retained. Invalid trusted clock configuration is an error.
    """
    _stamp(received_at)
    if type(status_code) is not int or (status_code != 429 and not 500 <= status_code <= 599):
        return None
    if type(values) is not tuple or len(values) != 1 or type(values[0]) is not str or len(values[0]) > 128:
        return None
    value = values[0].strip(" \t")
    if not value or any(ord(char) < 32 or ord(char) > 126 for char in value):
        return None
    if value.isascii() and value.isdecimal():
        if len(value) > 3:
            return None
        seconds = int(value)
    else:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None or date.utcoffset() is None or format_datetime(date, usegmt=True) != value:
                return None
            difference = (date - received_at).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
        if not 0 <= difference <= 60:
            return None
        seconds = math.ceil(difference)
    if not 0 <= seconds <= 60:
        return None
    return RetryAfter(status_code, received_at.astimezone(timezone.utc), seconds)


def _canonical(value: JsonObject) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _binding(request: JsonObject, result: JsonObject) -> JsonObject:
    if request.get("contract_version") == model_attempt_v1.CONTRACT_VERSION:
        model_attempt_v1.validate_attempt_request(request)
        model_attempt_v1.validate_attempt_result(result, request=request)
    elif request.get("contract_version") == "model.v2":
        validate_model_document("ModelAttemptRequest", request)
        validate_model_document("ModelAttemptResult", result, request=request)
    else:
        validate_module_request("model.request", request)
        validate_module_response("model.request", result, request=request)
    if (result["status"] != "failed" or result["response_complete"] is not False
            or result["finish_reason"] != "error" or result["continuation_ref"] is not None
            or result["error_code"] not in {"MODEL_RATE_LIMITED", "MODEL_SERVICE_ERROR"}):
        _reject()
    step = request["step"]
    return {"schema_version": 1, "codec": RETRY_CODEC,
        "request_sha256": sha256(_canonical(request)).hexdigest(), "run_id": step["context"]["run_id"],
        "model_step_id": step["model_step_id"], "attempt_id": request["attempt_id"],
        "request_id": request["request_id"], "execution_epoch": request["execution_epoch"],
        "model_profile": step["model_profile"], "error_code": result["error_code"]}


def encode_retry_advice(advice: RetryAfter, *, request: JsonObject, result: JsonObject) -> bytes:
    """Encode only a failed original request; Provider publishes these raw bytes."""
    if type(advice) is not RetryAfter or type(advice.delay_seconds) is not int or not 0 <= advice.delay_seconds <= 60:
        _reject()
    if _code(advice.status_code) != result.get("error_code"):
        _reject()
    document = {**_binding(request, result), "status_code": advice.status_code,
        "received_at": _stamp(advice.received_at), "delay_seconds": advice.delay_seconds}
    validate(RETRY_SCHEMA_URI, document)
    content = _canonical(document)
    if len(content) > MAX_ADVICE_BYTES:
        _reject()
    return content


def decode_retry_advice(content: bytes, *, request: JsonObject, result: JsonObject) -> RetryAfter:
    """Verify exact result bytes and original request; runtime checks registration.

    This strict decoder accepts only this codec. It does not treat ordinary
    response evidence as advice or authorize another attempt.
    """
    if type(content) is not bytes or not 0 < len(content) <= MAX_ADVICE_BYTES:
        _reject()
    try:
        binding = _binding(request, result)
        reference = result["response_ref"]
        if (type(reference) is not dict or reference["classification"] != "restricted_raw"
                or type(reference["size_bytes"]) is not int or len(content) != reference["size_bytes"]
                or sha256(content).hexdigest() != reference["sha256"]):
            _reject()
        document = loads(content)
        validate(RETRY_SCHEMA_URI, document)
        if (_canonical(document) != content
                or type(document["schema_version"]) is not int or type(document["execution_epoch"]) is not int
                or type(document["delay_seconds"]) is not int
                or any(document[key] != value for key, value in binding.items())
                or _code(document["status_code"]) != document["error_code"]):
            _reject()
        received = datetime.fromisoformat(document["received_at"])
        if _stamp(received) != document["received_at"]:
            _reject()
        return RetryAfter(document["status_code"], received, document["delay_seconds"])
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        _reject()
