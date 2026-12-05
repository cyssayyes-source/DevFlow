"""Non-secret trusted configuration and a narrowly scoped credential capability."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import re
from typing import Literal, Never, Protocol, SupportsIndex
from urllib.parse import urlsplit, urlunsplit


_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,255}")
_PROFILES = {
    "openai": "openai.responses.v1",
    "deepseek": "deepseek.chat-completions.v1",
}


class CredentialError(RuntimeError):
    """A credential cannot be resolved for the supplied trusted binding."""


class CredentialBindingRejected(CredentialError):
    """The binding is unknown, revoked, stale or has been substituted."""


class CredentialUnavailable(CredentialError):
    """The trusted secret source could not supply a usable secret."""


def canonicalize_endpoint(endpoint: str, *, trusted_local_development: bool = False) -> str:
    """Validate an SDK base URL without resolving DNS or contacting its host."""
    if type(trusted_local_development) is not bool:
        raise ValueError("Invalid local development policy")
    if not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 2048:
        raise ValueError("Invalid provider endpoint")
    if any(ord(char) <= 32 or ord(char) >= 127 for char in endpoint):
        raise ValueError("Invalid provider endpoint characters")
    if any(char in endpoint for char in ("\\", "?", "#", "%")):
        raise ValueError("Provider endpoint contains forbidden URL components")
    try:
        parsed = urlsplit(endpoint)
        hostname, port = parsed.hostname, parsed.port
    except ValueError:
        raise ValueError("Malformed provider endpoint") from None
    if not hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("Provider endpoint requires a host without user information")
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Unsupported provider endpoint scheme")
    if parsed.netloc.endswith(":") or port == 0:
        raise ValueError("Invalid provider endpoint port")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
        labels = hostname.split(".")
        if len(hostname) > 253 or any(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) is None
            for label in labels
        ) or all(re.fullmatch(r"[0-9]+", label) for label in labels):
            raise ValueError("Invalid provider endpoint host") from None
        if re.fullmatch(r"0x[0-9a-f]+", hostname):
            raise ValueError("Ambiguous provider endpoint host") from None
        normalized_host = hostname
    else:
        assert address is not None
        normalized_host = f"[{address.compressed}]" if address.version == 6 else str(address)
    authority_pattern = (
        r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?"
        if address is not None and address.version == 6
        else r"[A-Za-z0-9.-]+(?::[0-9]+)?"
    )
    if re.fullmatch(authority_pattern, parsed.netloc) is None:
        raise ValueError("Malformed provider endpoint authority")
    local = hostname == "localhost" or (address is not None and address.is_loopback)
    if parsed.scheme == "http" and not (trusted_local_development and local):
        raise ValueError("Provider endpoint requires HTTPS")
    path = parsed.path
    if re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)*/?", path) is None:
        raise ValueError("Invalid provider endpoint path")
    if any(segment in (".", "..") for segment in path.split("/")):
        raise ValueError("Provider endpoint path cannot contain dot segments")
    if port is not None and port != (443 if parsed.scheme == "https" else 80):
        normalized_host += f":{port}"
    return urlunsplit((parsed.scheme, normalized_host, path.rstrip("/"), "", ""))


@dataclass(frozen=True, slots=True)
class ProviderBinding:
    """Trusted control-plane configuration; this is not Run authorization."""

    config_id: str
    config_version: int
    provider_id: Literal["openai", "deepseek"]
    api_profile: str
    endpoint: str
    credential_ref: str
    purpose: Literal["generation"] = "generation"
    trusted_local_development: bool = False

    def __post_init__(self) -> None:
        for value in (self.config_id, self.credential_ref):
            if not isinstance(value, str) or _IDENTITY.fullmatch(value) is None:
                raise ValueError("Invalid configuration or credential reference")
        if type(self.config_version) is not int or not 1 <= self.config_version <= 9007199254740991:
            raise ValueError("Invalid provider configuration version")
        if not isinstance(self.provider_id, str) or _PROFILES.get(self.provider_id) != self.api_profile:
            raise ValueError("Provider and API profile do not match")
        if self.purpose != "generation":
            raise ValueError("A probe binding cannot authorize generation credentials")
        canonical = canonicalize_endpoint(
            self.endpoint, trusted_local_development=self.trusted_local_development,
        )
        object.__setattr__(self, "endpoint", canonical)


class SecretValue:
    """Redacted in repr/str; explicit access is restricted to the bound transport."""

    __slots__ = ("__value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str) or not value or len(value) > 65536:
            raise CredentialUnavailable("CREDENTIAL_UNAVAILABLE")
        if any(ord(char) < 33 or ord(char) > 126 for char in value):
            raise CredentialUnavailable("CREDENTIAL_UNAVAILABLE")
        self.__value = value

    def reveal(self) -> str:
        return self.__value

    def __repr__(self) -> str:
        return "SecretValue(<redacted>)"

    def __str__(self) -> str:
        return "<redacted>"

    def __reduce_ex__(self, protocol: SupportsIndex) -> Never:
        raise TypeError("Credential secrets cannot be serialized")


class CredentialResolver(Protocol):
    def resolve(self, binding: ProviderBinding) -> SecretValue:
        """Recheck the complete trusted binding before reading its secret."""
        ...
