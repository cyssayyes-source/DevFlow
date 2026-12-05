"""Exact request bytes and explicit estimates for the generic model.v2 boundary.

Authorized tool material belongs to the fixed Provider projector. The caller
preloads continuation bytes here; measurement performs no capability calls.
"""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
from typing import Any, Protocol

from contracts.tools_v2 import tool_fact_to_json
from contracts.validation import ContractError, loads
from devflow.context.builder import ContextError, canonical_bytes
from devflow.context.documents import ContextDocumentError, encode_context_document
from devflow.context.meter import ByteEstimatePolicy
from devflow.infrastructure.models.documents_v2 import encode_model_document
from devflow.infrastructure.models.request_projection import project_wire_request
from devflow.runtime.ports.context import InputMeasurement, Role, ToolExposureSnapshot


_MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
_MAX_PRELOADED_BYTES = 32 * 1024 * 1024
_MAX_REQUEST_BYTES = 8 * 1024 * 1024
_BOUNDARY_FIELDS = ("role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")


class GenericRequestProjector(Protocol):
    def project_request(
        self, bundle: dict[str, Any], *, artifacts: Mapping[str, bytes],
        max_output_tokens: int,
    ) -> dict[str, Any]:
        """Project using only the fixed Provider's preloaded immutable material."""
        ...


class GenericRequestMeter:
    """Pin the exact model, role, catalog and exposure used by one model step.

    The same Provider instance and transport options must be used for dispatch.
    Estimates use an explicitly reviewed byte policy, not an exact tokenizer or
    a vendor guarantee. Runtime separately reserves capacity and model budget.
    """

    def __init__(
        self, projector: GenericRequestProjector, *, model_profile: Mapping[str, Any],
        role: Role, tool_catalog: Mapping[str, Any], tool_exposure_ref: Mapping[str, Any],
        tool_exposure_digest: str, max_output_tokens: int, thinking: bool,
        streaming: bool, artifacts: Mapping[str, bytes], policy: ByteEstimatePolicy,
    ) -> None:
        profile = loads(encode_model_document("ModelProfile", dict(model_profile)))
        profile_hash = sha256(canonical_bytes(profile)).hexdigest()
        if (
            type(policy) is not ByteEstimatePolicy or policy.profile_sha256 != profile_hash
            or type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 1_048_576
            or type(thinking) is not bool or type(streaming) is not bool
            or (thinking and profile["provider_id"] != "deepseek")
            or not callable(getattr(projector, "project_request", None))
        ):
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Meter configuration does not match its fixed model profile")
        catalog = loads(tool_fact_to_json("ToolCatalogSnapshot", dict(tool_catalog)))
        reference = loads(tool_fact_to_json("ArtifactRef", dict(tool_exposure_ref)))
        if (
            role not in {"planner", "actor", "evaluator", "reporter", "compactor"}
            or type(tool_exposure_digest) is not str or tool_exposure_digest != reference["sha256"]
            or type(catalog["version"]) is not int or type(catalog["manifest_ref"]["size_bytes"]) is not int
            or type(reference["size_bytes"]) is not int or not 0 < reference["size_bytes"] <= 262_144
        ):
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Meter requires a fixed role, catalog and canonical exposure reference")
        if not isinstance(artifacts, Mapping) or len(artifacts) > 512:
            raise ContextError("CONTEXT_INVALID", "Preloaded artifact set exceeds its limit")
        frozen_artifacts: dict[str, bytes] = {}
        total = 0
        for identifier, content in artifacts.items():
            if (
                type(identifier) is not str or not identifier or len(identifier) > 256
                or type(content) is not bytes or len(content) > _MAX_ARTIFACT_BYTES
            ):
                raise ContextError("CONTEXT_INVALID", "Invalid preloaded continuation artifact")
            total += len(content)
            if total > _MAX_PRELOADED_BYTES:
                raise ContextError("CONTEXT_INVALID", "Preloaded artifact bytes exceed their limit")
            frozen_artifacts[identifier] = content
        self._projector = projector
        self._profile, self._profile_hash = profile, profile_hash
        self._boundary = {
            "role": role, "tool_catalog": catalog, "tool_exposure_ref": reference,
            "tool_exposure_digest": tool_exposure_digest,
        }
        self._max_output_tokens, self._thinking, self._streaming = max_output_tokens, thinking, streaming
        self._artifacts, self._policy = frozen_artifacts, policy
        policy_hash = sha256(canonical_bytes({
            "contract_version": "model.v2", "profile_sha256": profile_hash,
            "version": policy.version, "tokens_per_byte": policy.tokens_per_byte,
            "request_overhead_tokens": policy.request_overhead_tokens,
            "message_overhead_tokens": policy.message_overhead_tokens,
            "tool_overhead_tokens": policy.tool_overhead_tokens,
            **self._boundary, "max_output_tokens": max_output_tokens,
            "thinking": thinking, "streaming": streaming,
        })).hexdigest()
        self._counter_version = f"utf8-request.model-v2:{policy.version}:{policy_hash}"

    def measure(
        self, bundle: Mapping[str, Any], exposure: ToolExposureSnapshot,
    ) -> InputMeasurement:
        document = loads(encode_model_document("ModelInputBundle", dict(bundle)))
        if document["model_profile"] != self._profile:
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Model profile changed after meter creation")
        if any(document[field] != self._boundary[field] for field in _BOUNDARY_FIELDS):
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Model step exposure changed after meter creation")
        projection = self._validate_exposure(exposure)
        payload = self._projector.project_request(
            document, artifacts=dict(self._artifacts), max_output_tokens=self._max_output_tokens,
        )
        body = project_wire_request(payload, streaming=self._streaming)
        if self._profile["provider_id"] == "deepseek" and body.get("thinking") != {
            "type": "enabled" if self._thinking else "disabled",
        }:
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Provider thinking mode differs from the fixed measurement policy")
        try:
            # Match httpx JSON options and preserve the Provider's property order.
            encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            wire = bytearray()
            for chunk in encoder.iterencode(body):
                part = chunk.encode("utf-8")
                if len(wire) + len(part) > _MAX_REQUEST_BYTES:
                    raise ContextError("CONTEXT_LIMIT_EXCEEDED", "Projected request exceeds the hard byte limit")
                wire.extend(part)
        except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
            if isinstance(exc, ContextError):
                raise
            raise ContextError("CONTEXT_INVALID", "Projected request is not finite UTF-8 JSON") from None
        loads(bytes(wire))
        history = body.get("input") if self._profile["provider_id"] == "openai" else body.get("messages")
        if type(history) is not list:
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Provider request has no projected history")
        policy = self._policy
        estimate = (
            len(wire) * policy.tokens_per_byte + policy.request_overhead_tokens
            + len(history) * policy.message_overhead_tokens
            + len(projection["entries"]) * policy.tool_overhead_tokens
        )
        return InputMeasurement(estimate, "estimated", self._counter_version, self._profile_hash, len(wire))

    def _validate_exposure(self, snapshot: ToolExposureSnapshot) -> dict[str, Any]:
        reference = self._boundary["tool_exposure_ref"]
        if (
            type(snapshot) is not ToolExposureSnapshot or type(snapshot.document_bytes) is not bytes
            or not 0 < len(snapshot.document_bytes) <= 262_144
            or snapshot.sha256 != self._boundary["tool_exposure_digest"]
            or sha256(snapshot.document_bytes).hexdigest() != snapshot.sha256
            or len(snapshot.document_bytes) != reference["size_bytes"]
        ):
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Exposure bytes do not match the model step reference")
        try:
            document = loads(snapshot.document_bytes)
            encoded = encode_context_document("ModelToolExposure", document)
        except (ContractError, ContextDocumentError, TypeError, KeyError):
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Malformed fixed tool exposure") from None
        if (
            encoded != snapshot.document_bytes or document["profile_digest"] != self._profile_hash
            or document["role"] != self._boundary["role"] or document["catalog"] != self._boundary["tool_catalog"]
        ):
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Exposure belongs to a different role, catalog or profile")
        return dict(document)
