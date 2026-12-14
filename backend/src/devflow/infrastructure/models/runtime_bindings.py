"""Narrow bridges to A's trusted artifact and credential ports.

Bootstrap binds a Run, immutable profile and pre-authorized capabilities once.
No bridge obtains a business connection or constructs a binding from a request.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import asdict
from typing import TypeVar

from contracts.validation import validate
from devflow.application.common.artifacts import (
    ArtifactAccessDenied, ArtifactRecord, ArtifactRef, ArtifactWriter,
    InternalArtifactReader, validate_artifact_id,
)
from devflow.application.common.credentials import (
    CredentialBindingRejected, CredentialResolver, ProviderBinding,
    canonicalize_endpoint,
)
from devflow.application.models.ports import JsonObject, ModelBinding


T = TypeVar("T")


async def _joined(operation: Awaitable[T]) -> T:
    """Cancellation must not abandon an OS thread or registration callback."""
    async def perform() -> T:
        return await operation

    task: asyncio.Task[T] = asyncio.create_task(perform())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


class RunModelArtifacts:
    def __init__(
        self, run_id: str, *, reader: InternalArtifactReader, writer: ArtifactWriter,
        register: Callable[[ArtifactRecord], Awaitable[None]],
    ) -> None:
        validate_artifact_id(run_id)
        if not callable(register):
            raise TypeError("Runtime artifact registration is required")
        self._run_id, self._reader, self._writer, self._register = run_id, reader, writer, register

    async def read(self, reference: JsonObject) -> bytes:
        validate("tools.schema.json", reference, "ArtifactRef")
        ref = ArtifactRef(**reference)
        if ref.classification != "restricted_raw":
            raise ArtifactAccessDenied("Model replay requires authorized raw evidence")
        return await _joined(asyncio.to_thread(self._reader.read_internal, ref, run_id=self._run_id))

    async def write(self, content: bytes, *, classification: str) -> JsonObject:
        if classification != "restricted_raw":
            raise ArtifactAccessDenied("Model adapter cannot publish display projections")
        if type(content) is not bytes or len(content) > 8 * 1024 * 1024:
            raise ValueError("Model artifact must be bounded immutable bytes")

        async def publish() -> JsonObject:
            record = await asyncio.to_thread(self._writer.publish_raw, self._run_id, content)
            if record.run_id != self._run_id or record.reference.classification != "restricted_raw":
                raise ArtifactAccessDenied("Artifact writer returned a different scope")
            await self._register(record)
            # A successful callback alone is not proof of readable registration.
            actual = await asyncio.to_thread(self._reader.read_internal, record.reference, run_id=self._run_id)
            if actual != content:
                raise ArtifactAccessDenied("Published artifact differs from model evidence")
            return asdict(record.reference)

        return await _joined(publish())


class BoundModelCredentials:
    def __init__(self, trusted: ProviderBinding, model: ModelBinding, resolver: CredentialResolver) -> None:
        validate("https://schemas.devflow.invalid/v2/modules.schema.json", model.profile, "ModelProfile")
        if (
            trusted.purpose != "generation" or trusted.trusted_local_development
            or canonicalize_endpoint(model.endpoint) != trusted.endpoint
            or model.credential_ref != trusted.credential_ref
            or model.profile["config_version"] != trusted.config_version
            or model.profile["provider_id"] != trusted.provider_id
            or model.profile["api_profile"] != trusted.api_profile
        ):
            raise CredentialBindingRejected("CREDENTIAL_BINDING_MISMATCH")
        self._trusted, self._model, self._resolver = trusted, deepcopy(model), resolver

    async def resolve(self, binding: ModelBinding) -> str:
        if binding != self._model:
            raise CredentialBindingRejected("CREDENTIAL_BINDING_MISMATCH")
        secret = await _joined(asyncio.to_thread(self._resolver.resolve, self._trusted))
        return secret.reveal()
