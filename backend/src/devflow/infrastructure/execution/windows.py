"""Windows controlled-local execution. This adapter does not provide isolation."""

from dataclasses import asdict, dataclass, field
from types import TracebackType
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import platform
import stat
import threading
import time
from typing import BinaryIO, Literal, Mapping, Self
import uuid

from devflow.application.tool_execution.ports import (
    ExecutionCapabilities, ExecutionError, ExecutionOutput, ExecutionReservation,
    ExecutionSpec, ExecutionWorkspace, ProcessIdentity, ProcessObservation, ReservationVerifier,
)
from .win32 import Win32


def execution_spec_digest(spec: ExecutionSpec) -> str:
    """Stable digest for the exact C-owned execution spec, including resource limits."""
    return hashlib.sha256(json.dumps(asdict(spec), sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode("utf-8")).hexdigest()


def _identity(path: Path) -> tuple[int, int]:
    value = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(value.st_mode) or getattr(value, "st_file_attributes", 0) & 0x400:
        raise ExecutionError("WORKSPACE_IDENTITY_CHANGED")
    return value.st_dev, value.st_ino


def _directory(path: Path) -> Path:
    absolute = Path(os.path.abspath(path))
    for parent in reversed((absolute, *absolute.parents)):
        _identity(parent)
    return absolute


@dataclass
class _Process:
    identity: ProcessIdentity
    spec: ExecutionSpec
    process: int
    job: int
    started_at: float
    streams: list[BinaryIO]
    output: list[bytearray] = field(default_factory=lambda: [bytearray(), bytearray()])
    readers: list[threading.Thread] = field(default_factory=list)
    monitor: threading.Thread | None = None
    finished: threading.Event = field(default_factory=threading.Event)
    lock: threading.RLock = field(default_factory=threading.RLock)
    truncated: bool = False
    stop_reason: str | None = None
    io_error: bool = False


class WindowsExecutionBackend:
    """A verifier must check the runtime's committed reservation and current stop signal.

    The verifier is called synchronously before creation and again before resume. It
    must be bounded and must not call this backend. Runtime owns authorization and
    persisted evidence; the local replay guard is not a replacement for its ledger.
    """

    def __init__(self, *, verify_reservation: ReservationVerifier,
                 environment_profiles: Mapping[str, Mapping[str, str]] | None = None,
                 backend_id: str = "windows-job.v1", max_records: int = 10000) -> None:
        if os.name != "nt":
            raise ExecutionError("EXECUTION_CAPABILITY_UNAVAILABLE")
        if not callable(verify_reservation) or not 1 <= max_records <= 100000:
            raise ValueError("A reservation verifier and bounded record limit are required")
        self._api = Win32()
        self._verify = verify_reservation
        self._backend_id = backend_id
        self._max_records = max_records
        self._lock = threading.RLock()
        self._workspaces: dict[str, ExecutionWorkspace] = {}
        self._processes: dict[str, _Process] = {}
        self._reservations: set[str] = set()
        self._cancelled: set[str] = set()
        self._closed = False
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        base = {"SystemRoot": system_root, "WINDIR": system_root,
                "TEMP": os.environ.get("TEMP", system_root + r"\Temp"),
                "TMP": os.environ.get("TMP", system_root + r"\Temp")}
        self._profiles = {"minimal.v1": base}
        allowed = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "PYTHONUTF8", "PYTHONIOENCODING", "LANG", "LC_ALL",
                   "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_OPTIONAL_LOCKS",
                   "GIT_TERMINAL_PROMPT", "GIT_NO_LAZY_FETCH", "GIT_LITERAL_PATHSPECS", "GIT_PAGER"}
        for name, values in (environment_profiles or {}).items():
            if not name or name == "minimal.v1":
                raise ValueError("Profile names must be nonempty and cannot replace minimal.v1")
            merged = dict(base)
            seen = set()
            for key, value in values.items():
                if not isinstance(key, str) or not isinstance(value, str) or key.upper() not in allowed:
                    raise ValueError("Environment variable is not allowlisted")
                if key.upper() in seen or "\0" in value or len(value) > 32767:
                    raise ValueError("Invalid environment profile")
                seen.add(key.upper())
                for original in tuple(merged):
                    if original.upper() == key.upper():
                        del merged[original]
                merged[key] = value
            self._profiles[name] = merged
        fingerprint = {"backend": backend_id, "platform": platform.platform(), "profiles": self._profiles}
        self._environment_digest = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
        try:
            probe = self._api.create_job()
            try:
                self._api.active_processes(probe)
            finally:
                self._api.close(probe)
        except OSError as exc:
            raise ExecutionError("EXECUTION_CAPABILITY_UNAVAILABLE") from exc

    def capabilities(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(self._backend_id, "controlled_local",
                                     ("process_tree", "timeout", "bounded_output", "environment_allowlist"),
                                     ("network_isolation", "filesystem_isolation", "memory_limit", "cpu_limit", "background", "shell"),
                                     self._environment_digest)

    def _open(self) -> None:
        if self._closed:
            raise ExecutionError("EXECUTION_BACKEND_CLOSED")

    def prepare(self, *, run_id: str, workspace_id: str, run_epoch: int, root: str,
                execution_policy_digest: str, required_capabilities: tuple[str, ...] = (),
                execution_mode: str = "controlled_local") -> ExecutionWorkspace:
        with self._lock:
            self._open()
            if execution_mode != "controlled_local" or not set(required_capabilities) <= set(self.capabilities().supported):
                raise ExecutionError("EXECUTION_CAPABILITY_UNAVAILABLE")
            if not run_id or not workspace_id or type(run_epoch) is not int or run_epoch < 1:
                raise ExecutionError("INVALID_EXECUTION_BINDING")
            if len(execution_policy_digest) != 64 or any(c not in "0123456789abcdef" for c in execution_policy_digest):
                raise ExecutionError("INVALID_EXECUTION_BINDING")
            if len(self._workspaces) >= self._max_records:
                raise ExecutionError("EXECUTION_RESOURCE_LIMIT")
            try:
                path = _directory(Path(root))
                root_identity = _identity(path)
            except OSError as exc:
                raise ExecutionError("WORKSPACE_IDENTITY_CHANGED") from exc
            prepared = ExecutionWorkspace("workspace:" + uuid.uuid4().hex, run_id, workspace_id, run_epoch,
                                          str(path), root_identity, execution_policy_digest, self._environment_digest)
            self._workspaces[prepared.execution_workspace_ref] = prepared
            return prepared

    def _validate(self, spec: ExecutionSpec, reservation: ExecutionReservation) -> Path:
        if (type(spec.run_epoch) is not int or spec.run_epoch < 1
                or any(not isinstance(value, str) or not 1 <= len(value) <= 256
                       for value in (spec.run_id, spec.workspace_id, spec.call_id, spec.reservation_id))):
            raise ExecutionError("INVALID_EXECUTION_BINDING")
        workspace = self._workspaces.get(spec.execution_workspace_ref)
        if workspace is None:
            raise ExecutionError("EXECUTION_WORKSPACE_UNKNOWN")
        binding = ("run_id", "workspace_id", "run_epoch", "execution_policy_digest")
        if any(getattr(workspace, name) != getattr(spec, name) for name in binding):
            raise ExecutionError("EXECUTION_BINDING_MISMATCH")
        if any(getattr(reservation, name) != getattr(spec, name) for name in (*binding, "call_id", "reservation_id")):
            raise ExecutionError("RESERVATION_MISMATCH")
        try:
            digest = execution_spec_digest(spec)
        except (ValueError, TypeError) as exc:
            raise ExecutionError("INVALID_EXECUTION_SPEC") from exc
        if reservation.spec_digest != digest:
            raise ExecutionError("RESERVATION_MISMATCH")
        if not spec.call_id or not spec.reservation_id:
            raise ExecutionError("INVALID_EXECUTION_BINDING")
        if (type(spec.timeout_seconds) not in (int, float) or not math.isfinite(spec.timeout_seconds)
                or not 0 < spec.timeout_seconds <= 3600 or type(spec.max_output_bytes) is not int
                or not 1 <= spec.max_output_bytes <= 1048576):
            raise ExecutionError("INVALID_EXECUTION_LIMIT")
        if (not isinstance(spec.argv, tuple) or not 1 <= len(spec.argv) <= 256
                or any(not isinstance(value, str) or "\0" in value for value in spec.argv)
                or sum(len(value) for value in spec.argv) > 30000):
            raise ExecutionError("INVALID_EXECUTION_COMMAND")
        executable = Path(spec.argv[0])
        if not executable.is_absolute() or not executable.is_file() or executable.suffix.lower() != ".exe":
            raise ExecutionError("EXECUTABLE_UNSUPPORTED")
        if executable.name.lower() in {"cmd.exe", "powershell.exe", "pwsh.exe", "wscript.exe", "cscript.exe"}:
            raise ExecutionError("EXECUTION_CAPABILITY_UNAVAILABLE")
        if spec.environment_profile_ref not in self._profiles:
            raise ExecutionError("ENVIRONMENT_PROFILE_UNKNOWN")
        if not isinstance(spec.cwd, str) or not spec.cwd or len(spec.cwd) > 32767:
            raise ExecutionError("WORKSPACE_PATH_INVALID")
        relative = PureWindowsPath(spec.cwd)
        if relative.is_absolute() or relative.drive or ".." in relative.parts or ":" in spec.cwd or "\0" in spec.cwd:
            raise ExecutionError("WORKSPACE_PATH_INVALID")
        for part in relative.parts:
            stem = part.partition(".")[0].upper()
            if (part.endswith((" ", ".")) or stem in {"CON", "PRN", "AUX", "NUL"}
                    or stem in {f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)}):
                raise ExecutionError("WORKSPACE_PATH_INVALID")
        try:
            root = _directory(Path(workspace.root))
            if _identity(root) != workspace.root_identity:
                raise ExecutionError("WORKSPACE_IDENTITY_CHANGED")
            cwd = _directory(root / spec.cwd)
            if not cwd.is_relative_to(root):
                raise ExecutionError("WORKSPACE_PATH_INVALID")
        except OSError as exc:
            raise ExecutionError("WORKSPACE_IDENTITY_CHANGED") from exc
        return cwd

    def start(self, spec: ExecutionSpec, reservation: ExecutionReservation) -> ProcessIdentity:
        with self._lock:
            self._open()
            cwd = self._validate(spec, reservation)
            if spec.reservation_id in self._cancelled:
                raise ExecutionError("EXECUTION_CANCELLED_BEFORE_START")
            if spec.reservation_id in self._reservations:
                raise ExecutionError("RESERVATION_ALREADY_USED")
            if len(self._reservations | self._cancelled) >= self._max_records:
                raise ExecutionError("EXECUTION_RESOURCE_LIMIT")
            if self._verify(reservation) is not True:
                raise ExecutionError("RESERVATION_NOT_CURRENT")
            self._reservations.add(spec.reservation_id)
            job, process = None, None
            streams: list[BinaryIO] = []
            record = None
            try:
                job = self._api.create_job()
                process, streams = self._api.suspended_process(spec.argv, str(cwd), self._profiles[spec.environment_profile_ref])
                self._api.check(self._api.k.AssignProcessToJobObject(job, process.hProcess))
                if self._api.active_processes(job) != 1:
                    raise ExecutionError("EXECUTION_SUPERVISION_FAILED")
                identity = ProcessIdentity(self._backend_id, spec.execution_workspace_ref, spec.run_id,
                                           spec.workspace_id, spec.run_epoch, spec.call_id, spec.reservation_id,
                                           process.dwProcessId, self._api.creation_time(process.hProcess), uuid.uuid4().hex)
                record = _Process(identity, spec, process.hProcess, job, time.monotonic(), streams)
                self._processes[identity.job_id] = record
                for index, stream in enumerate(streams):
                    reader = threading.Thread(target=self._read, args=(record, index, stream), daemon=True,
                                              name="devflow-output-" + str(index))
                    record.readers.append(reader)
                    reader.start()
                if self._verify(reservation) is not True:
                    raise ExecutionError("RESERVATION_NOT_CURRENT")
                if self._api.k.ResumeThread(process.hThread) == 0xFFFFFFFF:
                    raise OSError("ResumeThread failed")
                self._api.close(process.hThread)
                process.hThread = None
                record.monitor = threading.Thread(target=self._monitor, args=(record,), daemon=True, name="devflow-process-monitor")
                record.monitor.start()
                return identity
            except BaseException as exc:
                if process:
                    if job:
                        self._api.k.TerminateJobObject(job, 1)
                    self._api.k.TerminateProcess(process.hProcess, 1)
                    self._api.k.WaitForSingleObject(process.hProcess, 5000)
                    self._api.close(process.hThread)
                    if record:
                        for reader in record.readers:
                            reader.join(5)
                        self._processes.pop(record.identity.job_id, None)
                    self._api.close(process.hProcess)
                self._api.close(job)
                for stream in streams:
                    stream.close()
                if isinstance(exc, ExecutionError):
                    raise
                raise ExecutionError("EXECUTION_START_FAILED") from exc

    def _read(self, record: _Process, index: int, stream: BinaryIO) -> None:
        try:
            while block := stream.read(65536):
                with record.lock:
                    available = record.spec.max_output_bytes - sum(map(len, record.output))
                    record.output[index].extend(block[:available])
                    record.truncated |= len(block) > available
        except OSError:
            with record.lock:
                record.io_error = True
        finally:
            stream.close()

    def _terminate(self, record: _Process, reason: str) -> None:
        with record.lock:
            if record.stop_reason is None:
                record.stop_reason = reason
            self._api.check(self._api.k.TerminateJobObject(record.job, 1))

    def _monitor(self, record: _Process) -> None:
        try:
            while self._api.active_processes(record.job):
                if time.monotonic() - record.started_at >= record.spec.timeout_seconds:
                    self._terminate(record, "timeout")
                time.sleep(0.01)
            for reader in record.readers:
                reader.join(5)
        except OSError:
            with record.lock:
                record.io_error = True
        finally:
            record.finished.set()

    def _record(self, identity: ProcessIdentity) -> _Process:
        record = self._processes.get(identity.job_id)
        if record is None or record.identity != identity:
            raise ExecutionError("PROCESS_IDENTITY_MISMATCH")
        return record

    def inspect(self, identity: ProcessIdentity) -> ProcessObservation:
        with self._lock:
            record = self._record(identity)
            with record.lock:
                try:
                    if self._api.creation_time(record.process) != identity.creation_time_100ns:
                        raise OSError("Process identity changed")
                    active = self._api.active_processes(record.job)
                    stopped = active == 0
                    drained = stopped and all(not reader.is_alive() for reader in record.readers)
                    exit_code = self._api.exit_code(record.process) if stopped else None
                    state: Literal["unknown", "stopped", "running"] = "unknown" if record.io_error else ("stopped" if stopped and drained else "running")
                    return ProcessObservation(identity, state, stopped, drained, exit_code, record.stop_reason, active)
                except OSError:
                    return ProcessObservation(identity, "unknown", False, False, None, record.stop_reason, None)

    def _request_stop(self, record: _Process) -> None:
        with record.lock:
            try:
                if self._api.active_processes(record.job):
                    self._terminate(record, "cancelled")
            except OSError:
                record.io_error = True
                try:
                    self._terminate(record, "cancelled")
                except OSError:
                    pass

    def stop(self, identity: ProcessIdentity) -> ProcessObservation:
        with self._lock:
            record = self._record(identity)
            self._request_stop(record)
        record.finished.wait(10)
        return self.inspect(identity)

    def stop_reservation(self, reservation_id: str) -> ProcessObservation | None:
        with self._lock:
            self._open()
            if not reservation_id:
                raise ExecutionError("INVALID_EXECUTION_BINDING")
            if reservation_id not in self._reservations | self._cancelled and len(self._reservations | self._cancelled) >= self._max_records:
                raise ExecutionError("EXECUTION_RESOURCE_LIMIT")
            self._cancelled.add(reservation_id)
            record = next((value for value in self._processes.values() if value.identity.reservation_id == reservation_id), None)
        return self.stop(record.identity) if record else None

    def collect(self, identity: ProcessIdentity) -> ExecutionOutput:
        observation = self.inspect(identity)
        if observation.state != "stopped" or not observation.writers_drained:
            raise ExecutionError("EXECUTION_NOT_DRAINED")
        with self._lock:
            record = self._record(identity)
            with record.lock:
                return ExecutionOutput(observation, bytes(record.output[0]), bytes(record.output[1]), record.truncated)

    def wait(self, identity: ProcessIdentity, timeout_seconds: float | None = None) -> ProcessObservation:
        with self._lock:
            record = self._record(identity)
        record.finished.wait(timeout_seconds)
        return self.inspect(identity)

    def dispose(self, execution_workspace_ref: str) -> None:
        with self._lock:
            records = [record for record in self._processes.values()
                       if record.identity.execution_workspace_ref == execution_workspace_ref]
            for record in records:
                observation = self.inspect(record.identity)
                if observation.state != "stopped" or not observation.writers_drained:
                    raise ExecutionError("EXECUTION_NOT_DRAINED")
            for record in records:
                if record.monitor:
                    record.monitor.join(5)
                self._api.close(record.process)
                self._api.close(record.job)
                del self._processes[record.identity.job_id]
            self._workspaces.pop(execution_workspace_ref, None)

    def close(self) -> None:
        with self._lock:
            if self._closed and not self._processes:
                return
            self._closed = True
            records = list(self._processes.values())
            unverified = False
            # Broadcast first: waiting or failed observation of one Job must
            # never prevent stop requests reaching the remaining Jobs.
            for record in records:
                try:
                    self._request_stop(record)
                except Exception:
                    unverified = True
        for record in records:
            try:
                record.finished.wait(10)
                observation = self.inspect(record.identity)
                if observation.state != "stopped" or not observation.tree_stopped or not observation.writers_drained:
                    unverified = True
            except Exception:
                unverified = True
        if unverified:
            raise ExecutionError("EXECUTION_STOP_UNVERIFIED")
        for reference in tuple(self._workspaces):
            self.dispose(reference)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self.close()
