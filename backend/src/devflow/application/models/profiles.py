"""Model registration value objects shared by application and API layers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from contracts.validation import validate
from devflow.application.common.credentials import ProviderBinding


MAX_CONFIG_VERSION = 9_007_199_254_740_991
_PROFILES = {"openai": "openai.responses.v1", "deepseek": "deepseek.chat-completions.v1"}


def validate_config_id(value: str) -> None:
    validate("common.schema.json", value, "Id", version=2)


def validate_config_version(value: int) -> None:
    if type(value) is not int or not 1 <= value <= MAX_CONFIG_VERSION:
        raise ValueError("A positive exact configuration version is required")


@dataclass(frozen=True, slots=True)
class DesktopProfileProposal:
    config_id: str
    expected_version: int | None
    provider_id: Literal["openai", "deepseek"]
    endpoint: str
    credential_ref: str
    model_id: str
    thinking: bool
    streaming: bool

    def __post_init__(self) -> None:
        validate_config_id(self.config_id)
        validate_config_id(self.credential_ref)
        if self.expected_version is not None:
            validate_config_version(self.expected_version)
            if self.expected_version == MAX_CONFIG_VERSION:
                raise ValueError("Configuration version is exhausted")
        if type(self.thinking) is not bool or type(self.streaming) is not bool:
            raise ValueError("Model modes must be exact booleans")
        if type(self.provider_id) is not str or self.provider_id not in _PROFILES or (self.provider_id == "openai" and self.thinking):
            raise ValueError("Unsupported explicit desktop model profile")
        binding = self.binding()
        validate("api.schema.json", {
            "provider_id": binding.provider_id,
            "model_id": self.model_id,
            "api_profile": binding.api_profile,
            "configuration_ref": binding.config_id,
        }, "ModelConfig", version=2)
        object.__setattr__(self, "endpoint", binding.endpoint)

    def binding(self) -> ProviderBinding:
        return ProviderBinding(self.config_id, (self.expected_version or 0) + 1,
            self.provider_id, _PROFILES[self.provider_id], self.endpoint, self.credential_ref)


class FrozenProfile(Protocol):
    @property
    def sha256(self) -> str: ...

    def document(self) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class DesktopProfileRecord[P: FrozenProfile]:
    proposal: DesktopProfileProposal
    profile: P
    created_at: str
    status: Literal["current", "historical", "revoked"]
    revoked_at: str | None


@dataclass(frozen=True, slots=True)
class ProfileMutationReceipt:
    action: Literal["register", "revoke"]
    idempotency_key: str
    config_id: str
    config_version: int
    profile_sha256: str
    completed_at: str
