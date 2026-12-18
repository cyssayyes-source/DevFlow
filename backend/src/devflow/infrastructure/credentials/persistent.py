"""Durable, non-secret provider bindings managed only by the trusted control plane."""

from collections.abc import Callable
from datetime import datetime, timezone
import sqlite3
from typing import cast, Literal

from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.application.common.credentials import (
    CredentialBindingRejected, CredentialUnavailable, ProviderBinding, SecretValue,
)
from devflow.application.common.errors import StorageError


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _binding(row: sqlite3.Row) -> ProviderBinding:
    return ProviderBinding(
        config_id=row["config_id"], config_version=row["config_version"],
        provider_id=cast(Literal["openai", "deepseek"], row["provider_id"]),
        api_profile=row["api_profile"], endpoint=row["endpoint"],
        credential_ref=row["credential_ref"], purpose=row["purpose"],
        trusted_local_development=bool(row["trusted_local_development"]),
    )


def _validate_expected_version(expected_version: int) -> None:
    if type(expected_version) is not int or not 1 <= expected_version <= 9007199254740991:
        raise CredentialBindingRejected("CREDENTIAL_CONFIG_VERSION_CONFLICT")


def _validate_registration(binding: ProviderBinding, expected_version: int | None) -> None:
    if not isinstance(binding, ProviderBinding):
        raise CredentialBindingRejected("CREDENTIAL_BINDING_INVALID")
    if expected_version is not None:
        _validate_expected_version(expected_version)


class SqliteProviderConfigurations:
    """Immutable versions plus a CAS-controlled current and revocation pointer.

    Management methods require a trusted caller; this object must never be
    injected into a renderer, graph or provider. No secret values are accepted.
    """

    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    def uses_database(self, database: SqliteDatabase) -> bool:
        return self._database is database

    def register(self, binding: ProviderBinding, *, expected_version: int | None) -> None:
        _validate_registration(binding, expected_version)
        with self._database.transaction() as tx:
            self.register_in(tx, binding, expected_version=expected_version)
            tx.commit()

    def _require_transaction(self, tx: SqliteUnitOfWork) -> None:
        if (type(tx) is not SqliteUnitOfWork or tx._connect != self._database._connect
                or tx._barrier is not self._database.write_barrier):
            raise StorageError("CREDENTIAL_CONFIGURATION_TRANSACTION_MISMATCH")

    def register_in(self, tx: SqliteUnitOfWork, binding: ProviderBinding, *, expected_version: int | None) -> None:
        """Stage an immutable binding and its head/audit in the caller's original UoW."""
        self._require_transaction(tx)
        _validate_registration(binding, expected_version)
        current = tx.execute(
            "SELECT config_version, revoked_at FROM provider_configuration_heads WHERE config_id=?",
            (binding.config_id,),
        ).fetchone()
        if current is None:
            if expected_version is not None:
                raise CredentialBindingRejected("CREDENTIAL_CONFIG_VERSION_CONFLICT")
        else:
            if expected_version != current["config_version"]:
                raise CredentialBindingRejected("CREDENTIAL_CONFIG_VERSION_CONFLICT")
            if binding.config_version <= current["config_version"]:
                existing = tx.execute(
                    "SELECT * FROM provider_configurations WHERE config_id=? AND config_version=?",
                    (binding.config_id, binding.config_version),
                ).fetchone()
                if (
                    existing is not None and binding.config_version == current["config_version"]
                    and current["revoked_at"] is None and _binding(existing) == binding
                ):
                    return
                raise CredentialBindingRejected("CREDENTIAL_CONFIG_VERSION_CONFLICT")
        now = _timestamp()
        tx.execute(
            """INSERT INTO provider_configurations
            (config_id, config_version, provider_id, api_profile, endpoint, credential_ref,
             purpose, trusted_local_development, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (binding.config_id, binding.config_version, binding.provider_id, binding.api_profile,
             binding.endpoint, binding.credential_ref, binding.purpose,
             int(binding.trusted_local_development), now),
        )
        if current is None:
            tx.execute(
                "INSERT INTO provider_configuration_heads VALUES (?, ?, NULL)",
                (binding.config_id, binding.config_version),
            )
        else:
            tx.execute(
                "UPDATE provider_configuration_heads SET config_version=?, revoked_at=NULL WHERE config_id=?",
                (binding.config_version, binding.config_id),
            )
        tx.execute(
            """INSERT INTO provider_configuration_audit (config_id, config_version, action, occurred_at)
            VALUES (?, ?, 'registered', ?)""", (binding.config_id, binding.config_version, now),
        )

    def revoke(self, config_id: str, *, expected_version: int) -> None:
        _validate_expected_version(expected_version)
        with self._database.transaction() as tx:
            self.revoke_in(tx, config_id, expected_version=expected_version)
            tx.commit()

    def revoke_in(self, tx: SqliteUnitOfWork, config_id: str, *, expected_version: int) -> None:
        """Stage revocation without committing the caller's other durable facts."""
        self._require_transaction(tx)
        _validate_expected_version(expected_version)
        current = tx.execute(
            "SELECT config_version, revoked_at FROM provider_configuration_heads WHERE config_id=?", (config_id,),
        ).fetchone()
        if current is None or current["config_version"] != expected_version:
            raise CredentialBindingRejected("CREDENTIAL_CONFIG_VERSION_CONFLICT")
        if current["revoked_at"] is not None:
            return
        now = _timestamp()
        tx.execute("UPDATE provider_configuration_heads SET revoked_at=? WHERE config_id=?", (now, config_id))
        tx.execute(
            """INSERT INTO provider_configuration_audit (config_id, config_version, action, occurred_at)
            VALUES (?, ?, 'revoked', ?)""", (config_id, expected_version, now),
        )

    def get(self, config_id: str, *, version: int | None = None) -> ProviderBinding | None:
        """Read history explicitly; a historical binding never implies authorization."""
        with self._database.snapshot() as connection:
            if version is None:
                row = connection.execute(
                    """SELECT configuration.* FROM provider_configurations AS configuration
                    JOIN provider_configuration_heads AS head USING (config_id, config_version)
                    WHERE configuration.config_id=? AND head.revoked_at IS NULL""", (config_id,),
                ).fetchone()
            else:
                if type(version) is not int or not 1 <= version <= 9007199254740991:
                    raise CredentialBindingRejected("CREDENTIAL_CONFIG_VERSION_CONFLICT")
                row = connection.execute(
                    "SELECT * FROM provider_configurations WHERE config_id=? AND config_version=?", (config_id, version),
                ).fetchone()
            return None if row is None else _binding(row)

    def require_current(self, binding: ProviderBinding) -> None:
        if not isinstance(binding, ProviderBinding):
            raise CredentialBindingRejected("CREDENTIAL_BINDING_INVALID")
        if self.get(binding.config_id) != binding:
            raise CredentialBindingRejected("CREDENTIAL_BINDING_REJECTED")


class PersistentCredentialResolver:
    """Revalidate committed configuration before and after external secret I/O."""

    def __init__(
        self, configurations: SqliteProviderConfigurations, *, secret_reader: Callable[[str], str],
    ) -> None:
        if not callable(secret_reader):
            raise TypeError("A trusted secret reader is required")
        self._configurations = configurations
        self._secret_reader = secret_reader

    def resolve(self, binding: ProviderBinding) -> SecretValue:
        self._configurations.require_current(binding)
        try:
            value = self._secret_reader(binding.credential_ref)
        except Exception:
            raise CredentialUnavailable("CREDENTIAL_UNAVAILABLE") from None
        self._configurations.require_current(binding)
        return SecretValue(value)
