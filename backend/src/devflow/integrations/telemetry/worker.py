"""Bounded, lossy export in an owned process with a hard shutdown boundary.

The shared ring follows the tool trace queue's owned-byte snapshot rule. Its
separate closed DTO cannot pass through the frozen ToolTrace validator. A fixed
ring avoids multiprocessing.Queue's feeder thread and unbounded pipe shutdown.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
import ctypes
import math
import multiprocessing
from multiprocessing.context import BaseContext
import os
import re
from threading import Lock, Thread
import time

from devflow.integrations.telemetry.ports import (
    NoopTelemetry, TelemetryEvent, TelemetryLifecycle, TelemetryStats,
)
from devflow.runtime.telemetry import MAX_EVENT_BYTES, decode_event, encode_event, observation_id
from devflow.application.common.credentials import SecretValue, canonicalize_endpoint


@dataclass(frozen=True, slots=True)
class TelemetryBinding:
    """Explicit trusted target selection, separate from model credentials."""

    config_id: str
    config_version: int
    endpoint: str
    public_key: str = field(repr=False)
    credential_ref: str
    project_id: str
    enabled: bool = False
    approved_scope: str = "metadata-v1"
    trusted_local_development: bool = False

    def __post_init__(self) -> None:
        identity = r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,255}"
        for value in (self.config_id, self.credential_ref, self.project_id):
            if type(value) is not str or re.fullmatch(identity, value) is None:
                raise ValueError("Invalid telemetry binding identity")
        if type(self.config_version) is not int or not 1 <= self.config_version <= 9007199254740991:
            raise ValueError("Invalid telemetry binding version")
        if type(self.enabled) is not bool or self.approved_scope != "metadata-v1":
            raise ValueError("Invalid telemetry binding scope")
        if (type(self.public_key) is not str or not 1 <= len(self.public_key) <= 512
                or ":" in self.public_key or any(not 33 <= ord(char) <= 126 for char in self.public_key)):
            raise ValueError("Invalid telemetry public credential")
        object.__setattr__(self, "endpoint", canonicalize_endpoint(
            self.endpoint, trusted_local_development=self.trusted_local_development))


@dataclass(frozen=True, slots=True)
class TelemetryConfig:
    enabled: bool = False
    endpoint: str = ""
    public_key: str = field(default="", repr=False)
    secret_key: str = field(default="", repr=False)
    approved_scope: str = ""
    capacity: int = 256
    request_timeout: float = 1.0
    revision_cache_size: int = 4096
    min_export_interval: float = 1.0

    def validate(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError("Invalid telemetry enable flag")
        if not self.enabled:
            return
        if self.approved_scope != "metadata-v1":
            raise ValueError("Explicit telemetry scope is required")
        if type(self.capacity) is not int or not 1 <= self.capacity <= 4096:
            raise ValueError("Invalid telemetry queue capacity")
        if type(self.revision_cache_size) is not int or not 1 <= self.revision_cache_size <= 16384:
            raise ValueError("Invalid telemetry revision cache capacity")
        if (type(self.min_export_interval) not in (int, float)
                or not math.isfinite(self.min_export_interval)
                or not 0 <= self.min_export_interval <= 60):
            raise ValueError("Invalid telemetry export interval")
        # This module imports no optional SDK, including during validation.
        from .sdk import _validate_configuration
        _validate_configuration(self.endpoint, self.public_key, self.secret_key, self.request_timeout)


class _Ring:
    def __init__(self, context: BaseContext, capacity: int) -> None:
        self.capacity = capacity
        self.data = context.RawArray(ctypes.c_ubyte, capacity * MAX_EVENT_BYTES)
        self.lengths = context.RawArray(ctypes.c_uint32, capacity)
        self.head = context.RawValue(ctypes.c_uint64, 0)
        self.tail = context.RawValue(ctypes.c_uint64, 0)
        self.lock = context.Lock()
        self.stopping = context.RawValue(ctypes.c_uint8, 0)
        self.ready = context.RawValue(ctypes.c_uint8, 0)
        self.exported = context.RawValue(ctypes.c_uint64, 0)
        self.failed = context.RawValue(ctypes.c_uint64, 0)
        self.duplicates = context.RawValue(ctypes.c_uint64, 0)

    def put(self, document: bytes) -> bool:
        if type(document) is not bytes or not 1 <= len(document) <= MAX_EVENT_BYTES:
            return False
        if not self.lock.acquire(False):
            return False
        try:
            if self.stopping.value or self.tail.value - self.head.value >= self.capacity:
                return False
            index = self.tail.value % self.capacity
            start = index * MAX_EVENT_BYTES
            ctypes.memmove(ctypes.addressof(self.data) + start, document, len(document))
            self.lengths[index] = len(document)
            self.tail.value += 1
            return True
        finally:
            self.lock.release()

    def take(self) -> bytes | None:
        if not self.lock.acquire(False):
            return None
        try:
            if self.head.value == self.tail.value:
                return None
            index = self.head.value % self.capacity
            start = index * MAX_EVENT_BYTES
            value = bytes(self.data[start:start + self.lengths[index]])
            self.head.value += 1
            return value
        finally:
            self.lock.release()


async def _export_loop(config: TelemetryConfig, ring: _Ring) -> None:
    from .sdk import LangfuseSdkExporter

    exporter = LangfuseSdkExporter(endpoint=config.endpoint, public_key=config.public_key,
        secret_key=config.secret_key, request_timeout=config.request_timeout)
    ring.ready.value = 1
    seen: OrderedDict[str, tuple[int, bytes, str]] = OrderedDict()
    next_request_at = 0.0
    try:
        while True:
            document = ring.take()
            if document is None:
                if ring.stopping.value:
                    return
                await asyncio.sleep(0.01)
                continue
            try:
                event = decode_event(document)
                key = observation_id(event.run_id, event.kind, event.entity_id)
                previous = seen.get(key)
                if previous is not None:
                    if event.identity_at != previous[2] or (event.revision == previous[0] and document != previous[1]):
                        ring.failed.value += 1
                        continue
                    if event.revision <= previous[0]:
                        ring.duplicates.value += 1
                        continue
                # Mark before I/O: optional telemetry never retries an ambiguous
                # delivery or lets an older revision overwrite the new snapshot.
                seen[key] = (event.revision, document, event.identity_at)
                seen.move_to_end(key)
                if len(seen) > config.revision_cache_size:
                    seen.popitem(last=False)
                # Pace successful and failed attempts alike, including drain.
                await asyncio.sleep(max(0.0, next_request_at - time.monotonic()))
                try:
                    async with asyncio.timeout(config.request_timeout):
                        await exporter.export(event)
                finally:
                    next_request_at = time.monotonic() + config.min_export_interval
                ring.exported.value += 1
            except Exception:
                ring.failed.value += 1
    finally:
        async with asyncio.timeout(config.request_timeout):
            await exporter.aclose()


def _worker_main(config: TelemetryConfig, ring: _Ring) -> None:
    parent = multiprocessing.parent_process()
    if parent is None:
        ring.failed.value += 1
        ring.ready.value = 2
        return

    def stop_with_parent() -> None:
        try:
            parent.join()
        finally:
            # A crashed owner cannot run close(). This native sentinel monitor
            # also ends stuck DNS/SDK work inside this otherwise isolated child.
            os._exit(0)

    Thread(target=stop_with_parent, name="telemetry-owner", daemon=True).start()
    try:
        asyncio.run(_export_loop(config, ring))
    except BaseException:
        # Neither credentials nor SDK/server exceptions enter process logs.
        ring.failed.value += 1
    finally:
        ring.ready.value = 2


class ProcessTelemetry:
    """Nonblocking publication; close is a separate lifecycle operation.

    No child is created until the trusted composition root explicitly enables
    this object. The caller must use the usual guarded Python process entrypoint.
    """

    def __init__(self, config: TelemetryConfig) -> None:
        config.validate()
        if not config.enabled:
            raise ValueError("Use the no-op sink for disabled telemetry")
        context = multiprocessing.get_context("spawn")
        self._ring = _Ring(context, config.capacity)
        self._lock = Lock()
        self._close_lock = Lock()
        self._closing = False
        self._closed = False
        self._accepted = self._dropped = 0
        self._lifecycle_failed = 0
        self._process = context.Process(target=_worker_main, args=(config, self._ring),
            name="devflow-telemetry", daemon=True)
        self._process.start()

    def offer(self, event: TelemetryEvent) -> bool:
        try:
            document = encode_event(event)
        except Exception:
            self._dropped += 1
            return False
        if not self._lock.acquire(False):
            self._dropped += 1
            return False
        try:
            if self._closing or self._ring.ready.value == 2 or not self._process.is_alive():
                self._dropped += 1
                return False
            accepted = self._ring.put(document)
            if accepted:
                self._accepted += 1
            else:
                self._dropped += 1
            return accepted
        except Exception:
            self._dropped += 1
            return False
        finally:
            self._lock.release()

    def stats(self) -> TelemetryStats:
        exported = self._ring.exported.value
        failed = self._ring.failed.value
        duplicates = self._ring.duplicates.value
        abandoned = max(0, self._accepted - exported - failed - duplicates) if self._closed else 0
        return TelemetryStats(self._accepted, exported, self._dropped + abandoned,
                              failed + self._lifecycle_failed, duplicates, self._closed)

    def close(self, timeout: float = 2.0) -> TelemetryStats:
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0.1 <= timeout <= 30:
            raise ValueError("Telemetry close timeout must be between 0.1 and 30 seconds")
        deadline = time.monotonic() + timeout
        self._closing = True
        self._ring.stopping.value = 1
        if self._closed or not self._close_lock.acquire(False):
            return self.stats()
        try:
            # Reserve part of the deadline for OS termination and handle cleanup.
            reserve = min(0.25, timeout / 2)
            self._process.join(max(0.0, deadline - time.monotonic() - reserve))
            if self._process.is_alive():
                self._process.terminate()
                self._process.join(max(0.0, deadline - time.monotonic()) / 2)
            if self._process.is_alive():
                self._process.kill()
                self._process.join(max(0.0, deadline - time.monotonic()))
            self._closed = not self._process.is_alive()
            if self._closed:
                self._process.close()
        except (OSError, ValueError):
            self._lifecycle_failed += 1
        finally:
            self._close_lock.release()
        return self.stats()


class _UnavailableTelemetry(NoopTelemetry):
    def stats(self) -> TelemetryStats:
        return TelemetryStats(failed=1, closed=self._closed)


def build_telemetry(config: TelemetryConfig | None = None) -> TelemetryLifecycle:
    """Default off; configuration/startup errors cannot prevent business startup."""
    if config is None or not config.enabled:
        return NoopTelemetry()
    try:
        return ProcessTelemetry(config)
    except Exception:
        return _UnavailableTelemetry()


def build_bound_telemetry(binding: TelemetryBinding | None = None, *,
                          secret_reader: Callable[[TelemetryBinding], SecretValue] | None = None
                          ) -> TelemetryLifecycle:
    """Resolve only an explicitly enabled original binding in trusted assembly.

    The supplied reader revalidates the complete binding at the existing secret
    boundary. There is no default file, environment lookup or credential probe.
    One shared lifecycle belongs to the composition root, never to a Run.
    """
    if binding is None or not binding.enabled:
        return NoopTelemetry()
    try:
        if type(binding) is not TelemetryBinding or secret_reader is None:
            raise ValueError("Trusted telemetry credentials are required")
        secret = secret_reader(binding)
        if type(secret) is not SecretValue:
            raise ValueError("Trusted telemetry secret is required")
        return build_telemetry(TelemetryConfig(enabled=True, endpoint=binding.endpoint,
            public_key=binding.public_key, secret_key=secret.reveal(), approved_scope=binding.approved_scope))
    except Exception:
        return _UnavailableTelemetry()
