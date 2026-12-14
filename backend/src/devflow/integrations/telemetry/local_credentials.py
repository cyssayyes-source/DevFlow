"""Current-user Windows Credential Manager storage for an exact target binding."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import asdict
from hashlib import sha256
import json
import re
import sys
from typing import Any, Protocol

from contracts.validation import loads
from devflow.integrations.telemetry.worker import TelemetryBinding
from devflow.application.common.credentials import CredentialBindingRejected, CredentialUnavailable, SecretValue


_REFERENCE = re.compile(r"windows-credential:DevFlow/telemetry/[a-f0-9]{32}\Z", re.ASCII)
_MAX_BLOB = 2560


class TelemetryCredentialStore(Protocol):
    def write(self, binding: TelemetryBinding, secret: SecretValue) -> None: ...
    def resolve(self, binding: TelemetryBinding) -> SecretValue: ...
    def delete(self, binding: TelemetryBinding) -> None: ...


def _target(binding: TelemetryBinding) -> str:
    if type(binding) is not TelemetryBinding or _REFERENCE.fullmatch(binding.credential_ref) is None:
        raise CredentialBindingRejected("TELEMETRY_CREDENTIAL_SCOPE_REJECTED")
    return binding.credential_ref.removeprefix("windows-credential:")


def _binding_digest(binding: TelemetryBinding) -> str:
    _target(binding)
    return sha256(json.dumps(asdict(binding), sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, allow_nan=False).encode("ascii")).hexdigest()


def _document(binding: TelemetryBinding, secret: SecretValue) -> bytes:
    if type(secret) is not SecretValue:
        raise CredentialUnavailable("TELEMETRY_CREDENTIAL_UNAVAILABLE")
    value = secret.reveal()
    if not re.fullmatch(r"sk-lf-[A-Za-z0-9_-]{1,500}", value, re.ASCII):
        raise CredentialUnavailable("TELEMETRY_CREDENTIAL_UNAVAILABLE")
    document = json.dumps({"version": 1, "binding_sha256": _binding_digest(binding), "secret": value},
                          separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(document) > _MAX_BLOB:
        raise CredentialUnavailable("TELEMETRY_CREDENTIAL_UNAVAILABLE")
    return document


def _secret(binding: TelemetryBinding, document: bytes) -> SecretValue:
    if not 1 <= len(document) <= _MAX_BLOB:
        raise CredentialUnavailable("TELEMETRY_CREDENTIAL_UNAVAILABLE")
    try:
        value = loads(document)
        if (type(value) is not dict or set(value) != {"version", "binding_sha256", "secret"}
                or type(value["version"]) is not int or value["version"] != 1
                or value["binding_sha256"] != _binding_digest(binding)
                or type(value["secret"]) is not str
                or re.fullmatch(r"sk-lf-[A-Za-z0-9_-]{1,500}", value["secret"], re.ASCII) is None):
            raise ValueError("Invalid credential envelope")
        return SecretValue(value["secret"])
    except Exception:
        raise CredentialBindingRejected("TELEMETRY_CREDENTIAL_SCOPE_REJECTED") from None


class _Credential(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


class WindowsTelemetryCredentials:
    """Use only named generic credentials, with no enumeration or plaintext files."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise CredentialUnavailable("TELEMETRY_SYSTEM_CREDENTIALS_UNAVAILABLE")
        self._api: Any = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
        self._api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                       ctypes.POINTER(ctypes.POINTER(_Credential))]
        self._api.CredReadW.restype = wintypes.BOOL
        self._api.CredWriteW.argtypes = [ctypes.POINTER(_Credential), wintypes.DWORD]
        self._api.CredWriteW.restype = wintypes.BOOL
        self._api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self._api.CredDeleteW.restype = wintypes.BOOL
        self._api.CredFree.argtypes = [ctypes.c_void_p]
        self._api.CredFree.restype = None

    def _read(self, target: str) -> bytes | None:
        pointer = ctypes.POINTER(_Credential)()
        if not self._api.CredReadW(target, 1, 0, ctypes.byref(pointer)):
            if ctypes.get_last_error() == 1168:
                return None
            raise CredentialUnavailable("TELEMETRY_SYSTEM_CREDENTIALS_UNAVAILABLE")
        try:
            record = pointer.contents
            if (record.Type != 1 or record.TargetName != target or record.Persist != 2
                    or not 1 <= record.CredentialBlobSize <= _MAX_BLOB or not record.CredentialBlob):
                raise CredentialUnavailable("TELEMETRY_SYSTEM_CREDENTIALS_UNAVAILABLE")
            return ctypes.string_at(record.CredentialBlob, record.CredentialBlobSize)
        finally:
            if pointer.contents.CredentialBlob and 0 < pointer.contents.CredentialBlobSize <= _MAX_BLOB:
                ctypes.memset(pointer.contents.CredentialBlob, 0, pointer.contents.CredentialBlobSize)
            self._api.CredFree(pointer)

    def write(self, binding: TelemetryBinding, secret: SecretValue) -> None:
        target, document = _target(binding), _document(binding, secret)
        if self._read(target) is not None:
            raise CredentialBindingRejected("TELEMETRY_CREDENTIAL_ALREADY_EXISTS")
        buffer = ctypes.create_string_buffer(document)
        record = _Credential(Type=1, TargetName=target, CredentialBlobSize=len(document),
            CredentialBlob=ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)), Persist=2,
            UserName="DevFlow telemetry")
        try:
            if not self._api.CredWriteW(ctypes.byref(record), 0):
                raise CredentialUnavailable("TELEMETRY_SYSTEM_CREDENTIALS_UNAVAILABLE")
        finally:
            ctypes.memset(buffer, 0, len(buffer))

    def resolve(self, binding: TelemetryBinding) -> SecretValue:
        document = self._read(_target(binding))
        if document is None:
            raise CredentialUnavailable("TELEMETRY_CREDENTIAL_UNAVAILABLE")
        return _secret(binding, document)

    def delete(self, binding: TelemetryBinding) -> None:
        if not self._api.CredDeleteW(_target(binding), 1, 0) and ctypes.get_last_error() != 1168:
            raise CredentialUnavailable("TELEMETRY_SYSTEM_CREDENTIALS_UNAVAILABLE")
