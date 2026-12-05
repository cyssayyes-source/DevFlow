"""Conservative capacity estimates over the fixed Provider's actual JSON request.

The caller preloads authorized continuation artifacts before constructing a meter.
No credentials, artifact reads, model calls, or runtime decisions occur here.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Any, Protocol

from contracts.modules_v2 import SCHEMA, validate_model_input
from contracts.validation import ContractError, loads, validate
from devflow.context.builder import ContextError, canonical_bytes, freeze_tool_exposure
from devflow.infrastructure.models.request_projection import project_wire_request
from devflow.runtime.ports.context import InputMeasurement, ToolExposureSnapshot


_HASH = re.compile(r"[0-9a-f]{64}\Z")
_MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
_MAX_PRELOADED_BYTES = 32 * 1024 * 1024
_MAX_REQUEST_BYTES = 8 * 1024 * 1024


class RequestProjector(Protocol):
    def project_request(
        self, bundle: dict[str, Any], *, artifacts: Mapping[str, bytes],
        tools: tuple[dict[str, Any], ...], max_output_tokens: int,
    ) -> dict[str, Any]:
        """Use the Provider's pure mapping with supplied evidence and local schemas."""
        ...


def _integer(value: int, *, minimum: int = 0, maximum: int = 9_007_199_254_740_991) -> bool:
    return type(value) is int and minimum <= value <= maximum


@dataclass(frozen=True, slots=True)
class ByteEstimatePolicy:
    """Explicit, reviewed estimate parameters for one immutable model profile.

    Counting every transmitted UTF-8 byte avoids a characters-per-token shortcut.
    Provider framing allowances are additive and supplied by trusted configuration.
    These values are estimates, not a tokenizer or a provider-guaranteed bound.
    """

    profile_sha256: str
    version: str
    tokens_per_byte: int
    request_overhead_tokens: int
    message_overhead_tokens: int
    tool_overhead_tokens: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.profile_sha256, str) or not _HASH.fullmatch(self.profile_sha256)
            or not isinstance(self.version, str) or not self.version.strip() or len(self.version) > 128
            or not _integer(self.tokens_per_byte, minimum=1, maximum=1024)
            or any(not _integer(value, minimum=1, maximum=1_048_576) for value in (
                self.request_overhead_tokens, self.message_overhead_tokens,
                self.tool_overhead_tokens,
            ))
        ):
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Invalid fixed byte-estimate policy")


class FrozenV2RequestMeter:
    """Measure the frozen six-tool boundary; generic exposure is not supported.

    The projector must be the same fixed Provider instance used for dispatch. Its
    schema resolver must expose immutable, already-loaded definitions. Parameter
    policy approval and model capacity validation belong to trusted configuration.
    """

    def __init__(
        self, projector: RequestProjector, *, model_profile: Mapping[str, Any],
        tools: tuple[Mapping[str, Any], ...], max_output_tokens: int,
        streaming: bool, artifacts: Mapping[str, bytes], policy: ByteEstimatePolicy,
    ) -> None:
        profile = loads(canonical_bytes(dict(model_profile)))
        validate(SCHEMA, profile, "ModelProfile")
        profile_hash = sha256(canonical_bytes(profile)).hexdigest()
        if (
            not isinstance(policy, ByteEstimatePolicy) or policy.profile_sha256 != profile_hash
            or not _integer(max_output_tokens, minimum=1, maximum=1_048_576)
            or type(streaming) is not bool or not callable(getattr(projector, "project_request", None))
            or not isinstance(tools, tuple)
        ):
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Meter configuration does not match the fixed profile")
        frozen_tools = loads(canonical_bytes(list(tools)))
        validate("modules.schema.json#/$defs/ModelStepRequest/properties/tools", frozen_tools)
        if len({(tool["name"], tool["version"]) for tool in frozen_tools}) != len(frozen_tools):
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Duplicate frozen tool identity")
        if not isinstance(artifacts, Mapping) or len(artifacts) > 512:
            raise ContextError("CONTEXT_INVALID", "Preloaded artifact set exceeds its limit")
        total_bytes = 0
        for identifier, content in artifacts.items():
            if (
                not isinstance(identifier, str) or not identifier or len(identifier) > 256
                or type(content) is not bytes or len(content) > _MAX_ARTIFACT_BYTES
            ):
                raise ContextError("CONTEXT_INVALID", "Invalid preloaded artifact")
            total_bytes += len(content)
        if total_bytes > _MAX_PRELOADED_BYTES:
            raise ContextError("CONTEXT_INVALID", "Preloaded artifact bytes exceed their limit")
        self._projector = projector
        self._profile, self._profile_hash = profile, profile_hash
        self._tools = tuple(frozen_tools)
        self._max_output_tokens, self._streaming = max_output_tokens, streaming
        self._artifacts, self._policy = dict(artifacts), policy
        policy_hash = sha256(canonical_bytes({
            "profile_sha256": policy.profile_sha256, "version": policy.version,
            "tokens_per_byte": policy.tokens_per_byte,
            "request_overhead_tokens": policy.request_overhead_tokens,
            "message_overhead_tokens": policy.message_overhead_tokens,
            "tool_overhead_tokens": policy.tool_overhead_tokens,
            "tools": frozen_tools, "max_output_tokens": max_output_tokens,
            "streaming": streaming,
        })).hexdigest()
        self._counter_version = f"utf8-request.v1:{policy.version}:{policy_hash}"

    def measure(
        self, bundle: Mapping[str, Any], exposure: ToolExposureSnapshot,
    ) -> InputMeasurement:
        document = loads(canonical_bytes(dict(bundle)))
        validate_model_input(document)
        if document["model_profile"] != self._profile:
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Model profile changed after meter creation")
        projection = self._validate_exposure(exposure)
        if projection["role"] != "actor" and self._tools:
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Only actor may expose frozen execution tools")
        payload = self._projector.project_request(
            document, artifacts=dict(self._artifacts), tools=deepcopy(self._tools),
            max_output_tokens=self._max_output_tokens,
        )
        body = project_wire_request(payload, streaming=self._streaming)
        try:
            # The pinned httpx transport uses these exact JSON serialization options.
            wire = json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise ContextError("CONTEXT_INVALID", "Projected request is not finite UTF-8 JSON") from None
        if len(wire) > _MAX_REQUEST_BYTES:
            raise ContextError("CONTEXT_LIMIT_EXCEEDED", "Projected request exceeds the hard byte limit")
        loads(wire)
        history = body.get("input") if self._profile["api_profile"] == "openai.responses.v1" else body.get("messages")
        if not isinstance(history, list):
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Provider request has no projected history")
        policy = self._policy
        estimate = (
            len(wire) * policy.tokens_per_byte + policy.request_overhead_tokens
            + len(history) * policy.message_overhead_tokens
            + len(self._tools) * policy.tool_overhead_tokens
        )
        return InputMeasurement(
            estimate, "estimated", self._counter_version, self._profile_hash, len(wire),
        )

    def _validate_exposure(self, snapshot: ToolExposureSnapshot) -> dict[str, Any]:
        if (
            not isinstance(snapshot, ToolExposureSnapshot) or type(snapshot.document_bytes) is not bytes
            or len(snapshot.document_bytes) > 262_144
            or sha256(snapshot.document_bytes).hexdigest() != snapshot.sha256
        ):
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Tool exposure bytes differ from their digest")
        try:
            document = loads(snapshot.document_bytes)
            if not isinstance(document, dict):
                raise ContextError("CONTEXT_EXPOSURE_INVALID", "Tool exposure must be an object")
            frozen = freeze_tool_exposure(
                role=document["role"], catalog=document["catalog"],
                profile_sha256=document["profile_digest"], entries=tuple(document["entries"]),
            )
        except (ContractError, KeyError, TypeError, UnicodeError):
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Malformed tool exposure snapshot") from None
        if frozen != snapshot or document["profile_digest"] != self._profile_hash:
            raise ContextError("CONTEXT_EXPOSURE_INVALID", "Tool exposure belongs to another profile")
        if document["entries"]:
            raise ContextError("CONTEXT_CAPABILITY_UNAVAILABLE", "Generic tool projection requires its published Provider contract")
        return document
