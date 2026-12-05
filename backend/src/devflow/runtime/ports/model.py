"""Candidate model ports; JSON payloads use the frozen modules v2 contract.

The artifact and credential capabilities below are narrow integration proposals
until runtime owns their implementations. They grant no attempt or Run authority.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Protocol, TypeAlias


JsonObject: TypeAlias = dict[str, Any]


class ProviderCancelled(asyncio.CancelledError):
    """Local cleanup finished; result contains partial evidence for the Gateway.

    The Gateway must still retire its reservation and settle usage transactionally.
    This exception neither proves remote cancellation nor permits another attempt.
    """

    def __init__(self, result: JsonObject) -> None:
        super().__init__("Model request cancelled")
        self.result = result


@dataclass(frozen=True)
class ModelBinding:
    """Trusted generation configuration, provided by the composition root."""

    endpoint: str
    credential_ref: str
    profile: JsonObject
    thinking: bool = False


@dataclass(frozen=True)
class ToolSchema:
    name: str
    version: int
    provider_name: str
    description: str
    parameters: JsonObject


class ModelArtifacts(Protocol):
    async def read(self, reference: JsonObject) -> bytes: ...

    async def write(self, content: bytes, *, classification: str) -> JsonObject: ...


class ModelCredentials(Protocol):
    async def resolve(self, binding: ModelBinding) -> str:
        """Recheck the trusted generation binding and resolve only its secret."""
        ...


class ModelToolSchemas(Protocol):
    def resolve(self, name: str, version: int) -> ToolSchema: ...

    def validate_arguments(self, name: str, version: int, arguments: JsonObject) -> None: ...


class ModelProvider(Protocol):
    async def request(self, request: JsonObject) -> JsonObject:
        """Return modules v2 ModelAttemptResult or raise ProviderCancelled."""
        ...

    async def aclose(self) -> None: ...
