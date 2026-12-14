"""Trusted paired generic request measurement and Provider construction."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any, TYPE_CHECKING, cast

import httpx

from contracts import model_attempt_v1
from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.documents import encode_context_document
from devflow.context.meter import ByteEstimatePolicy
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.models.documents import validate_model_binding
from devflow.infrastructure.models.documents_v2 import validate_model_document
from devflow.infrastructure.models.generic_providers import GenericDeepSeekProvider, GenericOpenAIProvider
from devflow.infrastructure.models.attempt_providers import (
    ADAPTER_VERSION as ATTEMPT_ADAPTER_VERSION, AttemptDeepSeekProvider, AttemptLangChainTransport,
    AttemptOpenAIProvider, create_attempt_provider,
)
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.infrastructure.models.langchain_provider import create_langchain_provider
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy, InputMeasurement, Role, ToolExposureSnapshot
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelArtifacts, ModelBinding, ModelCredentials, ModelProvider
from devflow.tools.validation import validate_harness

if TYPE_CHECKING:
    from .agent_sources import AgentSourceService
    from .scheduler import RunScheduler
    from .sources_v2 import GenericContextSourceService


@dataclass(frozen=True, slots=True)
class FrozenModelDispatchSpec:
    """Canonical immutable trusted configuration; contains references, no secrets."""

    content: bytes

    @classmethod
    def create(cls, *, run_id: str, provider_binding: ProviderBinding, model_binding: ModelBinding,
               role: Role, tool_catalog: Mapping[str, Any], tool_exposure_ref: Mapping[str, Any],
               max_output_tokens: int, timeout_seconds: int, streaming: bool,
               capacity: CapacityPolicy, estimate_policy: ByteEstimatePolicy) -> FrozenModelDispatchSpec:
        result = cls(canonical_bytes({"version": 1, "run_id": run_id,
            "provider_binding": asdict(provider_binding), "model_binding": asdict(model_binding),
            "role": role, "tool_catalog": dict(tool_catalog), "tool_exposure_ref": dict(tool_exposure_ref),
            "max_output_tokens": max_output_tokens, "timeout_seconds": timeout_seconds, "streaming": streaming,
            "capacity": asdict(capacity), "estimate_policy": asdict(estimate_policy)}))
        result.document()
        return result

    def document(self) -> dict[str, Any]:
        try:
            value = loads(self.content)
            compaction = type(value.get("version")) is int and value["version"] == 2
            if (type(self.content) is not bytes or canonical_bytes(value) != self.content or set(value) != {
                    "version", "run_id", "provider_binding", "model_binding", "role", "tool_catalog", "tool_exposure_ref",
                    "max_output_tokens", "timeout_seconds", "streaming", "capacity", "estimate_policy"} | (
                        {"instruction_binding"} if compaction else set())
                    or type(value["version"]) is not int or value["version"] not in (1, 2)
                    or type(value["streaming"]) is not bool or type(value["max_output_tokens"]) is not int
                    or not 1 <= value["max_output_tokens"] <= 1_048_576
                    or type(value["timeout_seconds"]) is not int or not 1 <= value["timeout_seconds"] <= 3600
                    or value["role"] not in ({"compactor"} if compaction else {"planner", "actor", "evaluator", "reporter"})):
                raise ValueError("Invalid dispatch fields")
            if compaction and value["instruction_binding"] != self._compaction_instruction():
                raise ValueError("Compaction instruction mismatch")
            binding = ModelBinding(**value["model_binding"])
            validate_model_binding(binding)
            trusted = ProviderBinding(**value["provider_binding"])
            if (trusted.purpose != "generation" or trusted.trusted_local_development
                    or binding.endpoint != trusted.endpoint or binding.credential_ref != trusted.credential_ref
                    or any(binding.profile[key] != getattr(trusted, key) for key in ("provider_id", "api_profile", "config_version"))):
                raise ValueError("Provider configuration mismatch")
            capacity = CapacityPolicy(**value["capacity"])
            encode_context_document("CapacityPolicy", capacity)
            policy = ByteEstimatePolicy(**value["estimate_policy"])
            if (policy.profile_sha256 != sha256(canonical_bytes(binding.profile)).hexdigest()
                    or value["max_output_tokens"] > capacity.max_output_tokens):
                raise ValueError("Dispatch policy mismatch")
            validate_harness("ToolCatalogSnapshot", value["tool_catalog"])
            validate_harness("ArtifactRef", value["tool_exposure_ref"])
            from devflow.application.common.artifacts import validate_artifact_id
            validate_artifact_id(value["run_id"])
            return cast(dict[str, Any], value)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise AdmissionDenied("MODEL_DISPATCH_SPEC_INVALID") from exc

    @property
    def sha256(self) -> str:
        return sha256(self.content).hexdigest()

    @staticmethod
    def _compaction_instruction() -> dict[str, str]:
        from devflow.context.compaction_instruction import compaction_instruction
        instruction = compaction_instruction()
        return {"version": instruction.version, "sha256": instruction.sha256,
                "schema_sha256": sha256(instruction.schema_bytes).hexdigest()}

    @classmethod
    def create_compaction(cls, original: FrozenModelDispatchSpec, *,
                          exposure_ref: Mapping[str, Any]) -> FrozenModelDispatchSpec:
        """Derive preparation-only settings from the exact original task settings."""
        value = original.document()
        original.require_sendable()
        result = cls(canonical_bytes({**value, "version": 2, "role": "compactor",
            "tool_exposure_ref": dict(exposure_ref), "instruction_binding": cls._compaction_instruction()}))
        result.document()
        return result

    def require_sendable(self) -> None:
        if self.document()["version"] != 1:
            raise AdmissionDenied("COMPACTION_DISPATCH_NOT_ENABLED")

    def check_step(self, step: dict[str, Any]) -> None:
        self.require_sendable()
        self.check_prepared_step(step)

    def check_prepared_step(self, step: dict[str, Any]) -> None:
        """Validate immutable input binding without authorizing physical sending."""
        validate_model_document("ModelStepRequest", step)
        value = self.document()
        if (step["context"]["run_id"] != value["run_id"] or step["model_profile"] != value["model_binding"]["profile"]
                or any(step[key] != value[key] for key in ("role", "tool_catalog", "tool_exposure_ref", "max_output_tokens", "timeout_seconds"))):
            raise AdmissionDenied("MODEL_DISPATCH_SPEC_MISMATCH")


class _PreparationPorts:
    async def read(self, reference: dict[str, Any]) -> bytes:
        raise AdmissionDenied("MODEL_PREPARATION_IO_FORBIDDEN")

    async def write(self, content: bytes, *, classification: str) -> dict[str, Any]:
        raise AdmissionDenied("MODEL_PREPARATION_IO_FORBIDDEN")

    async def resolve(self, binding: ModelBinding) -> str:
        raise AdmissionDenied("MODEL_PREPARATION_IO_FORBIDDEN")


GenericProvider = GenericOpenAIProvider | GenericDeepSeekProvider | AttemptOpenAIProvider | AttemptDeepSeekProvider


def validate_dispatch_request(request: dict[str, Any]) -> None:
    """Select an envelope explicitly; the registered profile must agree."""
    if request.get("contract_version") == model_attempt_v1.CONTRACT_VERSION:
        model_attempt_v1.validate_attempt_request(request)
        if request["step"]["model_profile"]["adapter_version"] != ATTEMPT_ADAPTER_VERSION:
            raise AdmissionDenied("MODEL_DISPATCH_PROTOCOL_MISMATCH")
    else:
        validate_model_document("ModelAttemptRequest", request)
        if request["step"]["model_profile"]["adapter_version"] == ATTEMPT_ADAPTER_VERSION:
            raise AdmissionDenied("MODEL_DISPATCH_PROTOCOL_MISMATCH")


def _transport_type(adapter_version: str) -> type[OpenAISDKTransport]:
    if adapter_version == ATTEMPT_ADAPTER_VERSION:
        return AttemptLangChainTransport
    return LangChainTransport if adapter_version == ADAPTER_VERSION else OpenAISDKTransport


def _provider(spec: FrozenModelDispatchSpec, material: Mapping[str, bytes], *, artifacts: ModelArtifacts,
              credentials: ModelCredentials, http_transport: httpx.AsyncBaseTransport | None = None) -> GenericProvider:
    value = spec.document()
    binding = ModelBinding(**value["model_binding"])
    if binding.profile["adapter_version"] == ATTEMPT_ADAPTER_VERSION:
        return create_attempt_provider(binding, artifacts=artifacts, credentials=credentials,
            tool_artifacts=material, http_transport=http_transport, streaming=value["streaming"])
    if binding.profile["adapter_version"] == ADAPTER_VERSION:
        return create_langchain_provider(binding, artifacts=artifacts, credentials=credentials,
            tool_artifacts=material, http_transport=http_transport, streaming=value["streaming"])
    implementation = GenericOpenAIProvider if binding.profile["provider_id"] == "openai" else GenericDeepSeekProvider
    return implementation(binding, artifacts=artifacts, credentials=credentials, tool_artifacts=material,
        transport=OpenAISDKTransport(http_transport=http_transport, streaming=value["streaming"]))


def measure_dispatch(spec: FrozenModelDispatchSpec, bundle: dict[str, Any], material: Mapping[str, bytes], *,
                     provider: GenericProvider | None = None,
                     replay_artifacts: Mapping[str, bytes] | None = None) -> InputMeasurement:
    value = spec.document()
    if (bundle["context"]["run_id"] != value["run_id"] or bundle["model_profile"] != value["model_binding"]["profile"]
            or any(bundle[key] != value[key] for key in ("role", "tool_catalog", "tool_exposure_ref"))):
        raise AdmissionDenied("MODEL_DISPATCH_SPEC_MISMATCH")
    # Constructing the SDK transport allocates no client/socket; preparation can
    # only call the pure projector over preloaded source bytes.
    provider = provider or _provider(spec, material, artifacts=_PreparationPorts(), credentials=_PreparationPorts())
    reference = value["tool_exposure_ref"]
    raw = material[reference["artifact_id"]]
    exposure = ToolExposureSnapshot(raw, sha256(raw).hexdigest())
    meter = GenericRequestMeter(provider, model_profile=value["model_binding"]["profile"], role=value["role"],
        tool_catalog=value["tool_catalog"], tool_exposure_ref=reference, tool_exposure_digest=reference["sha256"],
        max_output_tokens=value["max_output_tokens"], thinking=value["model_binding"]["thinking"], streaming=value["streaming"],
        artifacts={} if replay_artifacts is None else replay_artifacts, policy=ByteEstimatePolicy(**value["estimate_policy"]))
    return meter.measure(bundle, exposure)


async def _join_owned_task(task: asyncio.Task[None]) -> None:
    """Join owned work before propagating cancellation, preserving its failures."""
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    task.result()
    if cancelled:
        raise asyncio.CancelledError


class _OwnedProvider:
    def __init__(self, owner: GenericModelDispatch, provider: GenericProvider, request: bytes,
                 spec: FrozenModelDispatchSpec, bundle: dict[str, Any], material: Mapping[str, bytes],
                 replay_artifacts: Mapping[str, bytes], measurement: InputMeasurement,
                 http_transport: _OwnedHttpTransport | None) -> None:
        self.owner, self.provider, self.original = owner, provider, request
        self.spec, self.bundle, self.material, self.measurement = spec, bundle, material, measurement
        self.replay_artifacts = replay_artifacts
        if not isinstance(provider._transport, OpenAISDKTransport):
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_MISMATCH")
        self.transport = provider._transport
        self.transport_http = self.transport._http_transport
        self.http_transport = http_transport
        self.supplied_http_transport: httpx.AsyncBaseTransport | None = None
        self.binding = canonical_bytes(asdict(provider._binding))
        self.closed = False
        self._checks: set[asyncio.Task[None]] = set()
        self._close_task: asyncio.Task[None] | None = None

    def _check_binding(self, request: dict[str, Any], *,
                       expected_transport: type[OpenAISDKTransport], streaming: bool) -> None:
        if self.closed or canonical_bytes(request) != self.original:
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_MISMATCH")
        if (self.provider._transport is not self.transport or type(self.transport) is not expected_transport
                or self.transport._streaming != streaming
                or self.transport._http_transport is not self.transport_http
                or (self.transport.supplied_http_transport if isinstance(self.transport, LangChainTransport)
                    else self.transport._http_transport) is not self.http_transport
                or (self.http_transport is not None and self.http_transport.inner is not self.supplied_http_transport)
                or canonical_bytes(asdict(self.provider._binding)) != self.binding):
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_MISMATCH")

    def check(self, request: dict[str, Any]) -> None:
        self.owner._check_spec(self.spec, request)
        value = self.spec.document()
        self._check_binding(request,
            expected_transport=_transport_type(value["model_binding"]["profile"]["adapter_version"]),
            streaming=value["streaming"])
        if measure_dispatch(self.spec, self.bundle, self.material, provider=self.provider,
                            replay_artifacts=self.replay_artifacts) != self.measurement:
            raise AdmissionDenied("MODEL_DISPATCH_MEASUREMENT_MISMATCH")

    async def request(self, request: dict[str, Any]) -> dict[str, Any]:
        if self.closed:
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_MISMATCH")
        spec, provider, transport = self.spec, self.provider, self.transport
        expected_transport, streaming = type(transport), transport._streaming
        frozen = cast(dict[str, Any], loads(canonical_bytes(request)))
        check = asyncio.create_task(asyncio.to_thread(self.check, frozen))
        self._checks.add(check)
        try:
            await _join_owned_task(check)
        finally:
            self._checks.discard(check)
        # Full validation ran on this immutable spec. Only live identities and
        # bindings can change across the await; recheck them before Provider I/O.
        if self.spec is not spec or self.provider is not provider or self.transport is not transport:
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_MISMATCH")
        self._check_binding(request, expected_transport=expected_transport, streaming=streaming)
        return await self.provider.request(frozen)

    async def aclose(self) -> None:
        self.closed = True
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await _join_owned_task(self._close_task)

    async def _close(self) -> None:
        if self._checks:
            await asyncio.gather(*tuple(self._checks), return_exceptions=True)
        try:
            await self.provider.aclose()
        finally:
            if self.http_transport is not None:
                await self.http_transport.aclose()


class _OwnedHttpTransport(httpx.AsyncBaseTransport):
    """Close even if admission fails before the SDK opens its HTTP client."""

    def __init__(self) -> None:
        self.inner: httpx.AsyncBaseTransport | None = None
        self._original_inner: httpx.AsyncBaseTransport | None = None
        self._close_task: asyncio.Task[None] | None = None

    def bind(self, inner: httpx.AsyncBaseTransport) -> None:
        if self.inner is not None or self._original_inner is not None or self._close_task is not None:
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_MISMATCH")
        self.inner = self._original_inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._close_task is not None or self._original_inner is None:
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_CLOSED")
        if self.inner is not self._original_inner:
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_MISMATCH")
        return await self._original_inner.handle_async_request(request)

    async def aclose(self) -> None:
        if self._original_inner is None:
            return
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._original_inner.aclose())
        cancelled = False
        while not self._close_task.done():
            try:
                await asyncio.shield(self._close_task)
            except asyncio.CancelledError:
                cancelled = True
        self._close_task.result()
        if cancelled:
            raise asyncio.CancelledError


class GenericModelDispatch:
    """Pair these factory/check methods in one generic ModelGateway instance."""

    def __init__(self, sources: GenericContextSourceService, *,
                 artifacts_factory: Callable[[FrozenModelDispatchSpec], ModelArtifacts],
                 credentials_factory: Callable[[FrozenModelDispatchSpec], ModelCredentials],
                 http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None = None) -> None:
        self.sources = sources
        self.artifacts_factory, self.credentials_factory = artifacts_factory, credentials_factory
        self.http_transport_factory = http_transport_factory

    def factory(self, request: dict[str, Any]) -> ModelProvider:
        spec, bundle, material, replay, measurement = self._load(request)
        self._check_spec(spec, request)
        transport = _OwnedHttpTransport() if self.http_transport_factory is not None else None
        provider = _provider(spec, material, artifacts=self.artifacts_factory(spec),
            credentials=self.credentials_factory(spec), http_transport=transport)
        result = _OwnedProvider(self, provider, canonical_bytes(request), spec, bundle, material, replay, measurement, transport)
        result.check(request)
        # Allocate external HTTP resources only after construction and every
        # pure check have succeeded; the returned wrapper owns their closure.
        if self.http_transport_factory is not None and transport is not None:
            transport.bind(self.http_transport_factory(spec))
            result.supplied_http_transport = transport.inner
        return result

    def _load(self, request: dict[str, Any]) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
        return self.sources.load_dispatch(request)

    def _check_spec(self, spec: FrozenModelDispatchSpec, request: dict[str, Any]) -> None:
        spec.require_sendable()
        validate_dispatch_request(request)
        spec.check_step(request["step"])

    def check(self, request: dict[str, Any], provider: ModelProvider) -> None:
        if type(provider) is not _OwnedProvider or provider.owner is not self:
            raise AdmissionDenied("MODEL_DISPATCH_PROVIDER_MISMATCH")
        provider.check(request)


class CompactionModelDispatch(GenericModelDispatch):
    """Explicit summary-only construction, paired with the original source owner."""

    def __init__(self, sources: GenericContextSourceService, *, scheduler: RunScheduler,
                 artifacts_factory: Callable[[FrozenModelDispatchSpec], ModelArtifacts],
                 credentials_factory: Callable[[FrozenModelDispatchSpec], ModelCredentials],
                 http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None = None) -> None:
        super().__init__(sources, artifacts_factory=artifacts_factory, credentials_factory=credentials_factory,
                         http_transport_factory=http_transport_factory)
        self.scheduler = scheduler

    def _load(self, request: dict[str, Any]) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
        return self.sources.load_compaction_dispatch(request, scheduler=self.scheduler)

    def _check_spec(self, spec: FrozenModelDispatchSpec, request: dict[str, Any]) -> None:
        validate_dispatch_request(request)
        value = spec.document()
        if (value["version"] != 2 or value["role"] != "compactor"
                or request["contract_version"] != model_attempt_v1.CONTRACT_VERSION
                or value["model_binding"]["profile"]["adapter_version"] != ATTEMPT_ADAPTER_VERSION):
            raise AdmissionDenied("COMPACTION_DISPATCH_PROTOCOL_MISMATCH")
        spec.check_prepared_step(request["step"])


class SuccessorModelDispatch(GenericModelDispatch):
    """Send only an adopted successor through its original task Provider."""

    def __init__(self, sources: AgentSourceService, *, scheduler: RunScheduler,
                 artifacts_factory: Callable[[FrozenModelDispatchSpec], ModelArtifacts],
                 credentials_factory: Callable[[FrozenModelDispatchSpec], ModelCredentials],
                 http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None = None) -> None:
        super().__init__(sources, artifacts_factory=artifacts_factory, credentials_factory=credentials_factory,
                         http_transport_factory=http_transport_factory)
        self.agent_sources, self.scheduler = sources, scheduler

    def _load(self, request: dict[str, Any]) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
        from devflow.runtime.compaction_successor_dispatch import load_successor_dispatch

        return load_successor_dispatch(self.agent_sources, self.scheduler, request)

    def _check_spec(self, spec: FrozenModelDispatchSpec, request: dict[str, Any]) -> None:
        super()._check_spec(spec, request)
        value = spec.document()
        if (value["version"] != 1 or value["role"] not in {"planner", "actor", "evaluator", "reporter"}
                or request["contract_version"] != model_attempt_v1.CONTRACT_VERSION
                or value["model_binding"]["profile"]["adapter_version"] != ATTEMPT_ADAPTER_VERSION):
            raise AdmissionDenied("COMPACTION_SUCCESSOR_PROTOCOL_MISMATCH")


class FallbackModelDispatch(GenericModelDispatch):
    """Use the original ordinary input only under its explicit fallback owner."""

    def __init__(self, sources: AgentSourceService, *, scheduler: RunScheduler,
                 artifacts_factory: Callable[[FrozenModelDispatchSpec], ModelArtifacts],
                 credentials_factory: Callable[[FrozenModelDispatchSpec], ModelCredentials],
                 http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None = None) -> None:
        super().__init__(sources, artifacts_factory=artifacts_factory, credentials_factory=credentials_factory,
                         http_transport_factory=http_transport_factory)
        self.scheduler = scheduler

    def _load(self, request: dict[str, Any]) -> tuple[FrozenModelDispatchSpec, dict[str, Any], Mapping[str, bytes], Mapping[str, bytes], InputMeasurement]:
        return self.sources.load_fallback_dispatch(request, scheduler=self.scheduler)

    def _check_spec(self, spec: FrozenModelDispatchSpec, request: dict[str, Any]) -> None:
        super()._check_spec(spec, request)
        value = spec.document()
        if (value["version"] != 1 or value["role"] not in {"planner", "actor", "evaluator", "reporter"}
                or request["contract_version"] != model_attempt_v1.CONTRACT_VERSION
                or value["model_binding"]["profile"]["adapter_version"] != ATTEMPT_ADAPTER_VERSION):
            raise AdmissionDenied("COMPACTION_FALLBACK_PROTOCOL_MISMATCH")
