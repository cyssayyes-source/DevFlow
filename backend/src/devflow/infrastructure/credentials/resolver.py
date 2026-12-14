"""In-process binding registry for a trusted, injected secret reader."""

from collections.abc import Callable, Iterable
from threading import RLock

from devflow.application.common.credentials import (
    CredentialBindingRejected, CredentialUnavailable, ProviderBinding, SecretValue,
)


class TrustedCredentialResolver:
    """Management methods are only exposed to the trusted composition root.

    The reader runs while holding the registry lock: replacement and revocation
    serialize with reads. A secret already returned cannot be remotely revoked.
    """

    def __init__(
        self, bindings: Iterable[ProviderBinding], *, secret_reader: Callable[[str], str],
    ) -> None:
        if not callable(secret_reader):
            raise TypeError("A trusted secret reader is required")
        self._lock = RLock()
        self._bindings: dict[str, ProviderBinding] = {}
        self._revoked: set[str] = set()
        self._secret_reader = secret_reader
        for binding in bindings:
            self.register(binding)

    def register(self, binding: ProviderBinding) -> None:
        """Register a trusted configuration or replace it with a newer version."""
        if not isinstance(binding, ProviderBinding):
            raise CredentialBindingRejected("CREDENTIAL_BINDING_INVALID")
        with self._lock:
            existing = self._bindings.get(binding.config_id)
            if existing is not None:
                if existing == binding and binding.config_id not in self._revoked:
                    return
                if binding.config_version <= existing.config_version:
                    raise CredentialBindingRejected("CREDENTIAL_CONFIG_VERSION_CONFLICT")
            self._bindings[binding.config_id] = binding
            self._revoked.discard(binding.config_id)

    def revoke(self, config_id: str, *, expected_version: int) -> None:
        with self._lock:
            binding = self._bindings.get(config_id)
            if binding is None or type(expected_version) is not int or binding.config_version != expected_version:
                raise CredentialBindingRejected("CREDENTIAL_CONFIG_VERSION_CONFLICT")
            self._revoked.add(config_id)

    def resolve(self, binding: ProviderBinding) -> SecretValue:
        if not isinstance(binding, ProviderBinding):
            raise CredentialBindingRejected("CREDENTIAL_BINDING_INVALID")
        with self._lock:
            self._require_current(binding)
            try:
                value = self._secret_reader(binding.credential_ref)
            except Exception:
                raise CredentialUnavailable("CREDENTIAL_UNAVAILABLE") from None
            # A reentrant trusted reader must not return credentials after revocation.
            self._require_current(binding)
            return SecretValue(value)

    def _require_current(self, binding: ProviderBinding) -> None:
        if binding.config_id in self._revoked or self._bindings.get(binding.config_id) != binding:
            raise CredentialBindingRejected("CREDENTIAL_BINDING_REJECTED")
