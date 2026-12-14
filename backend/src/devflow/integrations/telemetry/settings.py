"""Explicit nonsecret telemetry settings from a trusted local configuration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
import os
from pathlib import Path
import stat
from typing import Any

from contracts.validation import loads
from devflow.integrations.telemetry.worker import TelemetryBinding
from devflow.application.common.credentials import CredentialBindingRejected, SecretValue


_LIMIT = 16384


def _signature(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@dataclass(frozen=True, slots=True)
class TelemetrySettings:
    binding: TelemetryBinding | None = None

    def __post_init__(self) -> None:
        if self.binding is not None and type(self.binding) is not TelemetryBinding:
            raise TypeError("An original trusted telemetry binding is required")

    def document(self) -> dict[str, Any]:
        return {"contract_version": "telemetry-settings.v1",
                "binding": None if self.binding is None else asdict(self.binding)}

    @classmethod
    def decode(cls, document: bytes) -> TelemetrySettings:
        if type(document) is not bytes or not 1 <= len(document) <= _LIMIT:
            raise ValueError("Invalid telemetry settings size")
        value = loads(document)
        if (type(value) is not dict or set(value) != {"contract_version", "binding"}
                or value["contract_version"] != "telemetry-settings.v1"):
            raise ValueError("Invalid telemetry settings document")
        binding = value["binding"]
        if binding is None:
            return cls()
        if type(binding) is not dict or set(binding) != {item.name for item in fields(TelemetryBinding)}:
            raise ValueError("Invalid telemetry settings binding")
        return cls(TelemetryBinding(**binding))


class TelemetrySettingsFile:
    """An explicitly selected file; no default path or secret value is read."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).absolute()

    def snapshot(self) -> TelemetrySettings:
        before = self.path.lstat()
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                or getattr(before, "st_file_attributes", 0) & 0x400 or before.st_size > _LIMIT):
            raise ValueError("Telemetry settings must be an ordinary bounded private file")
        with self.path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise ValueError("Telemetry settings file changed")
            document = stream.read(_LIMIT + 1)
            after = os.fstat(stream.fileno())
        current = self.path.lstat()
        if _signature(before) != _signature(after) or _signature(after) != _signature(current):
            raise ValueError("Telemetry settings file changed")
        return TelemetrySettings.decode(document)

    def resolve(self, binding: TelemetryBinding, *,
                secret_reader: Callable[[TelemetryBinding], SecretValue]) -> SecretValue:
        """Recheck the complete original selection around trusted secret I/O."""
        if self.snapshot().binding != binding or not binding.enabled:
            raise CredentialBindingRejected("TELEMETRY_BINDING_REJECTED")
        secret = secret_reader(binding)
        if self.snapshot().binding != binding or type(secret) is not SecretValue:
            raise CredentialBindingRejected("TELEMETRY_BINDING_REJECTED")
        return secret
