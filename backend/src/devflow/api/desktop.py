"""Trusted desktop binding and lifecycle boundary, independent of HTTP transport."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import hmac
import json
import re
from threading import RLock
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import uuid4

from contracts.desktop_v1 import desktop_from_json, validate_desktop
from contracts import desktop_v2
from devflow.api.owner import OwnerWatch
from devflow.application.common.health import HealthCapability


MAX_HANDSHAKE_BYTES = 16384
_TOKEN = re.compile(r"Bearer ([0-9a-f]{64})\Z")
_PROOF_DOMAIN = b"devflow-desktop-listening-v1\0"


class DesktopProtocolError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class HandshakeDecoder:
    """Decode exactly one bounded frame from a dedicated inherited pipe.

    The host owns the pipe handle and deadline. No blocking reads occur here;
    EOF, timeout or cancellation must close the pipe and discard this decoder.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._done = False

    def feed(self, chunk: bytes) -> bytes | None:
        if self._done or type(chunk) is not bytes:
            raise DesktopProtocolError("HANDSHAKE_CLOSED")
        if len(chunk) + len(self._buffer) > MAX_HANDSHAKE_BYTES + 4:
            self._done = True
            self._buffer.clear()
            raise DesktopProtocolError("HANDSHAKE_TOO_LARGE")
        self._buffer.extend(chunk)
        if len(self._buffer) < 4:
            return None
        length = int.from_bytes(self._buffer[:4], "big")
        if not 1 <= length <= MAX_HANDSHAKE_BYTES or len(self._buffer) > length + 4:
            self._done = True
            self._buffer.clear()
            raise DesktopProtocolError("INVALID_HANDSHAKE_FRAME")
        if len(self._buffer) != length + 4:
            return None
        result = bytes(self._buffer[4:])
        self._buffer.clear()
        self._done = True
        return result

    def finish(self) -> None:
        if not self._done:
            self._buffer.clear()
            self._done = True
            raise DesktopProtocolError("INCOMPLETE_HANDSHAKE")


def encode_handshake(kind: Literal["StartupRequest", "Listening"], value: Any, *, protocol_version: int = 1) -> bytes:
    payload = handshake_codec(protocol_version).desktop_to_json(kind, value)
    if len(payload) > MAX_HANDSHAKE_BYTES:
        raise DesktopProtocolError("HANDSHAKE_TOO_LARGE")
    return len(payload).to_bytes(4, "big") + payload


class _HandshakeCodec(Protocol):
    def desktop_to_json(self, kind: str, value: Any) -> bytes: ...
    def desktop_from_json(self, kind: str, document: bytes) -> Any: ...
    def validate_desktop(self, kind: str, value: Any) -> None: ...


def handshake_codec(protocol_version: int) -> _HandshakeCodec:
    if type(protocol_version) is not int or protocol_version not in (1, 2):
        raise DesktopProtocolError("UNSUPPORTED_HANDSHAKE_VERSION")
    if protocol_version == 2:
        return desktop_v2
    from contracts import desktop_v1
    return desktop_v1


def _proof(token: bytes, response: dict[str, Any], *, protocol_version: int = 1) -> str:
    unsigned = {key: value for key, value in response.items() if key != "proof"}
    encoded = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    domain = _PROOF_DOMAIN if protocol_version == 1 else b"devflow-desktop-listening-v2\0"
    return hmac.new(token, domain + encoded, hashlib.sha256).hexdigest()


@dataclass(frozen=True, slots=True)
class BackendBinding:
    host: str
    port: int
    instance_id: str
    compatible: bool
    token: str = field(repr=False)


def verify_listening(request_document: bytes, response_document: bytes, *, protocol_version: int = 1) -> BackendBinding:
    """Consumer reference: also verify the inherited pipe's process in main."""
    codec = handshake_codec(protocol_version)
    request = codec.desktop_from_json("StartupRequest", request_document)
    response = codec.desktop_from_json("Listening", response_document)
    compatible = all(response["versions"][key] in values for key, values in request["supported_versions"].items())
    compatible = compatible and set(request["required_capabilities"]).issubset(response["capabilities"])
    if (request["launch_id"] != response["launch_id"] or response["compatible"] != compatible
            or not hmac.compare_digest(response["proof"], _proof(bytes.fromhex(request["token"]), response, protocol_version=protocol_version))):
        raise DesktopProtocolError("HANDSHAKE_BINDING_MISMATCH")
    return BackendBinding(response["host"], response["port"], response["instance_id"], compatible, request["token"])


@dataclass(frozen=True, slots=True)
class StartupEvidence:
    health_revision: int
    lease_held: bool
    storage_initialized: bool
    supervisor_initialized: bool
    reconciled: bool


@dataclass(frozen=True, slots=True)
class ActiveRun:
    run_id: str
    status: str
    pause_status: str


@dataclass(frozen=True, slots=True)
class DrainFacts:
    graph_writers_stopped: bool
    model_requests_stopped: bool
    processes_stopped: bool
    reservations_settled: bool
    business_flushed: bool
    checkpoint_flushed: bool
    artifacts_flushed: bool


@dataclass(frozen=True, slots=True)
class ShutdownEvidence:
    request_id: str
    active_runs: tuple[ActiveRun, ...]
    drain: DrainFacts
    evidence_refs: tuple[str, ...]


class DesktopLease(Protocol):
    @property
    def directory(self) -> Path: ...

    def require_held(self) -> None: ...


class DesktopRuntime(Protocol):
    """Internal coordinator capability; never supplied by a client or graph."""

    @property
    def database(self) -> object: ...

    @property
    def health(self) -> HealthCapability: ...

    @property
    def lease(self) -> DesktopLease: ...

    @property
    def execution(self) -> object | None: ...

    def startup_evidence(self) -> StartupEvidence:
        """Observe actual startup completion, held lease and current health revision."""
        ...

    def request_shutdown(self, request_id: str) -> None:
        """Idempotently request cancellation for every nonterminal Run, including holds.

        Persisting a request is not drain completion. The coordinator must fence
        new work, supervise outstanding work and collect the separate evidence.
        """
        ...

    def shutdown_evidence(self, request_id: str) -> ShutdownEvidence:
        """Return complete current active membership and verified drain facts."""
        ...


class DesktopSession:
    def __init__(
        self, health: HealthCapability, runtime: DesktopRuntime, *,
        versions: dict[str, int], capabilities: tuple[str, ...],
        owner_watch: OwnerWatch | None = None,
    ) -> None:
        validate_desktop("Versions", versions)
        validate_desktop("Capabilities", list(capabilities))
        self._versions = dict(versions)
        self._capabilities = tuple(capabilities)
        self._owner_watch = owner_watch
        self._protocol_version = 2 if owner_watch is not None else 1
        if owner_watch is None and "desktop.owner_watch" in capabilities:
            raise DesktopProtocolError("OWNER_PIPE_REQUIRED")
        if owner_watch is not None and "desktop.owner_watch" not in capabilities:
            raise DesktopProtocolError("OWNER_PIPE_CAPABILITY_REQUIRED")
        self._health, self._runtime = health, runtime
        self._instance_id = "instance_" + uuid4().hex
        self._lock = RLock()
        self._token: bytes | None = None
        self._startup_consumed = False
        self._compatible = False
        self._shutdown_id: str | None = None

    @property
    def runtime(self) -> DesktopRuntime:
        """Expose the trusted lifecycle capability to API adapters."""
        return self._runtime

    @property
    def health(self) -> HealthCapability:
        """Expose the health capability to API adapters."""
        return self._health

    @property
    def capabilities(self) -> tuple[str, ...]:
        return self._capabilities

    @property
    def instance_id(self) -> str:
        return self._instance_id

    def accept_startup(self, document: bytes, *, host: str, port: int) -> dict[str, Any]:
        """Called once from the trusted private pipe after the actual bind."""
        with self._lock:
            if self._startup_consumed:
                raise DesktopProtocolError("STARTUP_ALREADY_CONSUMED")
            self._startup_consumed = True
            if type(document) is not bytes or len(document) > MAX_HANDSHAKE_BYTES:
                raise DesktopProtocolError("HANDSHAKE_TOO_LARGE")
            codec = handshake_codec(self._protocol_version)
            request = codec.desktop_from_json("StartupRequest", document)
            if self._owner_watch is not None:
                self._owner_watch.require_alive()
            compatible = all(self._versions[key] in values for key, values in request["supported_versions"].items())
            compatible = compatible and set(request["required_capabilities"]).issubset(self._capabilities)
            token = bytes.fromhex(request["token"])
            response: dict[str, Any] = {
                "protocol_version": self._protocol_version, "launch_id": request["launch_id"], "instance_id": self._instance_id,
                "host": host, "port": port, "phase": "listening", "versions": dict(self._versions),
                "capabilities": list(self._capabilities), "compatible": compatible, "proof": "0" * 64,
            }
            if self._owner_watch is not None:
                response["owner_watch"] = {"transport": "inherited_pipe", "descriptor": 3, "verified": True}
            codec.validate_desktop("Listening", response)
            response["proof"] = _proof(token, response, protocol_version=self._protocol_version)
            self._token = token
            self._compatible = compatible
            return response

    def authenticate(self, authorization: str | None) -> None:
        # Keep both comparison operands fixed size and never echo credentials.
        candidate = _TOKEN.fullmatch(authorization) if isinstance(authorization, str) and len(authorization) == 71 else None
        supplied = bytes.fromhex(candidate[1]) if candidate is not None else bytes(32)
        with self._lock:
            expected = self._token or bytes(32)
            valid = hmac.compare_digest(expected, supplied)
            if not valid or candidate is None or self._token is None:
                raise DesktopProtocolError("AUTHENTICATION_REQUIRED")

    def revoke(self) -> None:
        with self._lock:
            self._token = None

    def owner_lost(self) -> None:
        """Trusted composition signal; preserve any already-issued shutdown ID."""
        with self._lock:
            self._health.hold("desktop_owner_lost")
            if self._shutdown_id is None:
                self._shutdown_id = "owner_" + uuid4().hex
            self._runtime.request_shutdown(self._shutdown_id)

    def readiness(self, authorization: str | None) -> dict[str, Any]:
        with self._lock:
            self.authenticate(authorization)
            evidence = self._runtime.startup_evidence()
            current = self._health.snapshot()
            startup = (type(evidence.health_revision) is int and evidence.health_revision == current.revision
                       and all(value is True for value in (evidence.lease_held, evidence.storage_initialized,
                                                          evidence.supervisor_initialized, evidence.reconciled)))
            ready = startup and self._compatible and current.status == "healthy" and not current.maintenance_reasons and self._shutdown_id is None
            phase = "stopping" if self._shutdown_id is not None else ("ready" if ready else "reconciling")
            reason = None if ready else ("SHUTDOWN_REQUESTED" if self._shutdown_id is not None else
                     "PROTOCOL_INCOMPATIBLE" if not self._compatible else "BACKEND_NOT_READY")
            result = {"protocol_version": 1, "instance_id": self._instance_id, "phase": phase,
                      "health": current.status, "health_revision": current.revision,
                      "compatible": self._compatible, "admission_open": ready, "reason_code": reason}
            validate_desktop("Readiness", result)
            return result

    def request_shutdown(self, authorization: str | None, document: bytes) -> dict[str, Any]:
        self.authenticate(authorization)
        request = desktop_from_json("ShutdownRequest", document)
        with self._lock:
            self.authenticate(authorization)
            if self._shutdown_id is not None and self._shutdown_id != request["request_id"]:
                raise DesktopProtocolError("SHUTDOWN_ALREADY_REQUESTED")
            self._health.hold("desktop_shutdown")
            self._shutdown_id = request["request_id"]
            self._runtime.request_shutdown(self._shutdown_id)
            return self.shutdown_status(authorization)

    def shutdown_status(self, authorization: str | None) -> dict[str, Any]:
        with self._lock:
            self.authenticate(authorization)
            if self._shutdown_id is None:
                raise DesktopProtocolError("SHUTDOWN_NOT_REQUESTED")
            evidence = self._runtime.shutdown_evidence(self._shutdown_id)
            if evidence.request_id != self._shutdown_id:
                raise DesktopProtocolError("SHUTDOWN_EVIDENCE_MISMATCH")
            drain = asdict(evidence.drain)
            safe = not evidence.active_runs and all(value is True for value in drain.values()) and bool(evidence.evidence_refs)
            result = {"protocol_version": 1, "instance_id": self._instance_id, "request_id": self._shutdown_id,
                      "phase": "safe_to_exit" if safe else "draining", "safe_to_exit": safe,
                      "active_runs": [asdict(item) for item in evidence.active_runs], "drain": drain,
                      "evidence_refs": list(evidence.evidence_refs)}
            validate_desktop("ShutdownStatus", result)
            return result
