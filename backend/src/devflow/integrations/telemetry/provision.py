"""One-time explicit import; normal startup never searches for API key files."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import sys
from uuid import uuid4

from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.integrations.telemetry.local_credentials import TelemetryCredentialStore, WindowsTelemetryCredentials
from devflow.integrations.telemetry.settings import TelemetrySettings, TelemetrySettingsFile, _signature
from devflow.integrations.telemetry.worker import TelemetryBinding
from devflow.application.common.credentials import CredentialBindingRejected, CredentialUnavailable, SecretValue


SETTINGS_NAME = "telemetry-settings.json"


def _explicit_secret(path: Path) -> SecretValue:
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            or getattr(before, "st_file_attributes", 0) & 0x400 or not 1 <= before.st_size <= 16384):
        raise CredentialUnavailable("TELEMETRY_IMPORT_FILE_INVALID")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if _signature(before) != _signature(opened):
            raise CredentialUnavailable("TELEMETRY_IMPORT_FILE_CHANGED")
        document = stream.read(16385)
        after = os.fstat(stream.fileno())
    if _signature(before) != _signature(after) or _signature(after) != _signature(path.lstat()):
        raise CredentialUnavailable("TELEMETRY_IMPORT_FILE_CHANGED")
    try:
        text = document.decode("utf-8-sig")
        secrets = re.findall(r"(?<![A-Za-z0-9_-])sk-lf-[A-Za-z0-9_-]{1,500}(?![A-Za-z0-9_-])", text, re.ASCII)
        if len(secrets) != 1:
            raise ValueError("Ambiguous explicit import")
        return SecretValue(secrets[0])
    except Exception:
        raise CredentialUnavailable("TELEMETRY_IMPORT_FILE_INVALID") from None


def _publish_settings(path: Path, settings: TelemetrySettings) -> None:
    temporary = path.with_name(".telemetry-settings-" + uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            os.chmod(temporary, 0o600)
            stream.write(json.dumps(settings.document(), ensure_ascii=True, separators=(",", ":")).encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def provision_local_telemetry(data_directory: Path, *, endpoint: str, public_key: str,
        project_id: str, secret_file: Path, expected_version: int | None = None,
        credential_store: TelemetryCredentialStore | None = None) -> TelemetryBinding:
    """Import exactly the named file into the current user's system credential store.

    Requires the original exclusive backend directory lease. No network request
    occurs, and an existing configuration needs its exact expected version.
    A failed settings publication removes only this import's new credential.
    """
    if not data_directory.is_absolute() or not secret_file.is_absolute():
        raise ValueError("Explicit absolute telemetry provisioning paths are required")
    if expected_version is not None and (type(expected_version) is not int or expected_version < 1):
        raise ValueError("Invalid expected telemetry version")
    path = data_directory / SETTINGS_NAME
    if path == secret_file:
        raise ValueError("Telemetry settings cannot be the import source")
    if re.fullmatch(r"pk-lf-[A-Za-z0-9_-]{1,500}", public_key, re.ASCII) is None:
        raise ValueError("An explicit Langfuse project public key is required")
    with DataDirectoryLease(data_directory) as lease:
        original = TelemetrySettingsFile(path)
        previous = original.snapshot() if path.exists() or path.is_symlink() else TelemetrySettings()
        current = previous.binding
        if (None if current is None else current.config_version) != expected_version:
            raise CredentialBindingRejected("TELEMETRY_CONFIG_VERSION_CONFLICT")
        binding = TelemetryBinding("desktop-telemetry", 1 if current is None else current.config_version + 1,
            endpoint, public_key, "windows-credential:DevFlow/telemetry/" + uuid4().hex,
            project_id, enabled=True)
        secret = _explicit_secret(secret_file)
        store = WindowsTelemetryCredentials() if credential_store is None else credential_store
        store.write(binding, secret)
        try:
            lease.require_held()
            if (original.snapshot() if path.exists() or path.is_symlink() else TelemetrySettings()) != previous:
                raise CredentialBindingRejected("TELEMETRY_CONFIG_VERSION_CONFLICT")
            _publish_settings(path, TelemetrySettings(binding))
        except BaseException:
            store.delete(binding)
            raise
        # The prior immutable reference is deliberately retained for an explicit
        # administrator cleanup; it is never selected by the new current binding.
        return binding


@dataclass(frozen=True, slots=True)
class LocalTelemetryConfiguration:
    settings: TelemetrySettings
    _source: TelemetrySettingsFile
    _factory: Callable[[], TelemetryCredentialStore] = WindowsTelemetryCredentials

    def resolve(self, binding: TelemetryBinding) -> SecretValue:
        if self.settings.binding != binding or not binding.enabled:
            raise CredentialBindingRejected("TELEMETRY_BINDING_REJECTED")
        return self._source.resolve(binding, secret_reader=self._factory().resolve)


def load_local_telemetry(data_directory: Path, *,
        credential_store_factory: Callable[[], TelemetryCredentialStore] = WindowsTelemetryCredentials
        ) -> LocalTelemetryConfiguration:
    """Read the fixed nonsecret file inside the original selected backend directory."""
    if not data_directory.is_absolute():
        raise ValueError("The original absolute backend data directory is required")
    source = TelemetrySettingsFile(data_directory / SETTINGS_NAME)
    try:
        settings = source.snapshot()
    except FileNotFoundError:
        settings = TelemetrySettings()
    return LocalTelemetryConfiguration(settings, source, credential_store_factory)


def main(argv: list[str] | None = None) -> int:
    """Explicit offline CLI entry; accepts a file path, never a command-line secret."""
    parser = argparse.ArgumentParser(description="Provision an existing Langfuse project for this local backend")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--secret-file", type=Path, required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--public-key", required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--expected-version", type=int)
    arguments = parser.parse_args(argv)
    try:
        provision_local_telemetry(arguments.data_dir, endpoint=arguments.endpoint, public_key=arguments.public_key,
            project_id=arguments.project_id, secret_file=arguments.secret_file, expected_version=arguments.expected_version)
    except KeyboardInterrupt:
        return 130
    except Exception:
        sys.stderr.write("DEVFLOW_TELEMETRY_PROVISION_FAILED\n")
        return 1
    sys.stdout.write("DEVFLOW_TELEMETRY_PROVISIONED\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
