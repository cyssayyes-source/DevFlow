"""Desktop execution identities and operations available to authenticated adapters."""

from __future__ import annotations

from asyncio import Task
from collections.abc import Callable, Coroutine
from typing import Any, Protocol

from devflow.application.common.credentials import SecretValue
from devflow.application.common.health import HealthCapability
from devflow.application.models.protocol import ModelProtocol


class SchedulerIdentity(Protocol):
    @property
    def database(self) -> object: ...

    @property
    def health(self) -> HealthCapability: ...

    @property
    def lease(self) -> object: ...

    @property
    def owner(self) -> object: ...


class ModelIdentity(Protocol):
    @property
    def protocol(self) -> ModelProtocol: ...


class ExecutionOwner(Protocol):
    @property
    def scheduler(self) -> SchedulerIdentity: ...

    @property
    def store(self) -> object: ...

    @property
    def runs(self) -> object: ...

    @property
    def models(self) -> ModelIdentity: ...

    def spawn_control[T](self, factory: Callable[[], Coroutine[Any, Any, T]]) -> Task[T]: ...


class ShutdownBinding(Protocol):
    @property
    def owner(self) -> ExecutionOwner: ...


class ControlsPort(Protocol):
    @property
    def owner(self) -> ExecutionOwner: ...

    @property
    def shutdown(self) -> ShutdownBinding: ...

    async def execute(
        self, operation_id: str, resource_id: str, body: dict[str, Any], *, idempotency_key: str
    ) -> tuple[int, dict[str, Any]]: ...


class GenerationPort(Protocol):
    @property
    def owner(self) -> ExecutionOwner: ...

    @property
    def shutdown(self) -> ShutdownBinding: ...

    @property
    def instance_id(self) -> str: ...

    @property
    def contract_version(self) -> str: ...

    async def prepare(self, request: dict[str, Any], *, automatic_history: bool = False) -> dict[str, Any]: ...

    async def confirm(
        self, reference: dict[str, Any], *, confirmation_id: str, secret: SecretValue
    ) -> dict[str, Any]: ...

    async def revoke(
        self, reference: dict[str, Any], *, expected_run_version: int | None, idempotency_key: str
    ) -> dict[str, Any]: ...

    def resolve(self, reference: dict[str, Any]) -> dict[str, Any]: ...
