"""Foreground process and fixed-profile Git facts, without runtime authority."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Literal, Mapping

from contracts.execution_v2 import execution_to_wire
from contracts.tools import validate_tool_arguments
from contracts.validation import ContractError
from devflow.infrastructure.workspace.git import GitObserver
from devflow.application.tool_execution.ports import GitCommand, GitCommandResult
from devflow.application.tool_execution.ports import (
    ExecutionBackend, ExecutionError, ExecutionOutput, ExecutionReservation,
    ExecutionSpec, ExecutionWorkspace, ProcessIdentity, ProcessObservation,
)

from .executor import ExecutionControl
from .native_types import Checkpoint, NativeObservation


def _spec_digest(spec: ExecutionSpec) -> str:
    return hashlib.sha256(json.dumps(asdict(spec), sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ShellProfile:
    """A trusted interpreter binding; enabling it also requires backend support."""

    interpreter: Literal["powershell", "pwsh"]
    version: str
    executable: str
    executable_sha256: str

    def argv(self, command: Mapping[str, Any]) -> tuple[str, ...]:
        if (command["interpreter"] != self.interpreter
                or command["interpreter_version"] != self.version):
            raise ExecutionError("SHELL_PROFILE_MISMATCH")
        executable = Path(self.executable)
        if (not executable.is_absolute() or not executable.is_file()
                or executable.name.lower() != self.interpreter + ".exe"
                or executable.stat().st_size > 64 * 1024 * 1024
                or hashlib.sha256(executable.read_bytes()).hexdigest() != self.executable_sha256):
            raise ExecutionError("SHELL_PROFILE_MISMATCH")
        return (str(executable), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command["command_text"])


@dataclass(frozen=True)
class ProcessFacts:
    """Raw bounded output is restricted material until runtime publishes a projection."""

    outcome: Literal["succeeded", "failed", "cancelled", "unknown"]
    observation: ProcessObservation | None
    stdout: bytes
    stderr: bytes
    truncated: bool
    error_code: str | None
    spec_digest: str
    observed_at: str

    def native_observation(self) -> NativeObservation:
        """Internal facts: runtime must publish identity/evidence before wire mapping."""
        stdout = self.stdout.decode("utf-8", errors="replace")
        stderr = self.stderr.decode("utf-8", errors="replace")
        # Wire text has a smaller limit than captured raw bytes.
        truncated = self.truncated or len(stdout) > 65536 or len(stderr) > 65536
        data = {"stdout": stdout[:65536], "stderr": stderr[:65536],
                "observation": asdict(self.observation) if self.observation else None}
        evidence = {"outcome": self.outcome, "error_code": self.error_code,
                    "spec_digest": self.spec_digest, "observed_at": self.observed_at,
                    "stdout_sha256": hashlib.sha256(self.stdout).hexdigest(),
                    "stderr_sha256": hashlib.sha256(self.stderr).hexdigest(),
                    "stdout_bytes": len(self.stdout), "stderr_bytes": len(self.stderr),
                    "text_encoding": "utf-8-replacement"}
        return NativeObservation(data, evidence, truncated)


class ForegroundProcessTool:
    """Construct a spec before runtime reserves it, then execute that exact spec.

    The backend verifies the committed reservation. No reservation factory or
    permissive verifier is provided here. The control callback must be thread-safe.
    This handler never releases the workspace or declares a Run complete.
    """

    def __init__(self, backend: ExecutionBackend, *,
                 shell_profiles: tuple[ShellProfile, ...] = (),
                 poll_seconds: float = 0.02) -> None:
        if not 0.001 <= poll_seconds <= 0.1:
            raise ValueError("Process poll interval must be bounded")
        profiles = {(profile.interpreter, profile.version): profile for profile in shell_profiles}
        if len(profiles) != len(shell_profiles) or len(profiles) > 16:
            raise ValueError("Shell profiles must have unique bounded identities")
        capabilities = backend.capabilities()
        execution_to_wire("ExecutionCapabilities", capabilities)
        self.backend = backend
        self._backend_id = capabilities.backend_id
        self._profiles = profiles
        self._poll_seconds = poll_seconds

    def prepare(self, arguments: dict[str, Any], workspace: ExecutionWorkspace, *,
                call_id: str, reservation_id: str,
                environment_profile_ref: str = "minimal.v1") -> ExecutionSpec:
        validate_tool_arguments("execute_process", 1, arguments)
        command = arguments["command"]
        if command["mode"] == "shell":
            if "shell" not in self.backend.capabilities().supported:
                raise ExecutionError("EXECUTION_CAPABILITY_UNAVAILABLE")
            profile = self._profiles.get((command["interpreter"], command["interpreter_version"]))
            if profile is None:
                raise ExecutionError("SHELL_PROFILE_UNAVAILABLE")
            argv = profile.argv(command)
        else:
            executable = Path(command["executable"])
            if not executable.is_absolute():
                raise ExecutionError("EXECUTABLE_UNSUPPORTED")
            argv = (str(executable), *command["argv"])
        return ExecutionSpec(workspace.run_id, workspace.workspace_id, workspace.run_epoch,
                             call_id, reservation_id, workspace.execution_workspace_ref,
                             workspace.execution_policy_digest, argv, arguments["cwd"],
                             arguments["timeout_seconds"], arguments["max_output_bytes"],
                             environment_profile_ref)

    @staticmethod
    def _verified(observation: ProcessObservation, identity: ProcessIdentity) -> bool:
        return (observation.identity == identity and observation.state == "stopped"
                and observation.tree_stopped and observation.writers_drained
                and observation.active_processes == 0 and observation.exit_code is not None)

    @staticmethod
    def _bound(identity: ProcessIdentity, spec: ExecutionSpec) -> bool:
        return all(getattr(identity, key) == getattr(spec, key) for key in (
            "run_id", "workspace_id", "run_epoch", "call_id", "reservation_id", "execution_workspace_ref"))

    def _check_identity(self, identity: ProcessIdentity, spec: ExecutionSpec) -> None:
        try:
            execution_to_wire("ProcessIdentity", identity)
        except ContractError as exc:
            raise ExecutionError("PROCESS_IDENTITY_MISMATCH") from exc
        if identity.backend_id != self._backend_id or not self._bound(identity, spec):
            raise ExecutionError("PROCESS_IDENTITY_MISMATCH")

    def _observation(self, observation: ProcessObservation, identity: ProcessIdentity | None,
                     spec: ExecutionSpec) -> ProcessObservation:
        try:
            execution_to_wire("ProcessObservation", observation)
        except ContractError as exc:
            raise ExecutionError("EXECUTION_STOP_UNVERIFIED") from exc
        self._check_identity(observation.identity, spec)
        if identity is not None and observation.identity != identity:
            raise ExecutionError("PROCESS_IDENTITY_MISMATCH")
        return observation

    def _collect(self, identity: ProcessIdentity, spec: ExecutionSpec) -> ExecutionOutput:
        output = self.backend.collect(identity)
        if (type(output.stdout) is not bytes or type(output.stderr) is not bytes
                or len(output.stdout) + len(output.stderr) > spec.max_output_bytes):
            raise ExecutionError("EXECUTION_OUTPUT_UNVERIFIED")
        try:
            execution_to_wire("ExecutionOutput", output)
        except ContractError as exc:
            raise ExecutionError("EXECUTION_OUTPUT_UNVERIFIED") from exc
        if not self._bound(identity, spec) or not self._verified(output.observation, identity):
            raise ExecutionError("EXECUTION_OUTPUT_UNVERIFIED")
        return output

    def _run(self, spec: ExecutionSpec, reservation: ExecutionReservation,
             checkpoint: Checkpoint, cancelled: threading.Event) -> ProcessFacts:
        identity: ProcessIdentity | None = None
        observed: ProcessObservation | None = None
        output: ExecutionOutput | None = None
        reason: str | None = None
        deadline = time.monotonic() + spec.timeout_seconds
        digest = _spec_digest(spec)

        def check() -> None:
            if cancelled.is_set():
                raise ContractError("Process invocation cancelled", "TOOL_CANCELLED")
            checkpoint()
            if time.monotonic() >= deadline:
                raise ContractError("Process invocation deadline exceeded", "TOOL_TIMEOUT")

        try:
            check()
            started = self.backend.start(spec, reservation)
            self._check_identity(started, spec)
            identity = started
            while True:
                observed = self._observation(self.backend.inspect(identity), identity, spec)
                if self._verified(observed, identity):
                    break
                if observed.state == "unknown" or observed.state == "stopped":
                    raise ExecutionError("EXECUTION_STOP_UNVERIFIED")
                check()
                cancelled.wait(self._poll_seconds)
            output = self._collect(identity, spec)
            observed = output.observation
        except (Exception, asyncio.CancelledError) as exc:
            reason = getattr(exc, "code", "EXECUTION_OBSERVATION_FAILED")
            try:
                # Also cover the interval where start failed before returning PID.
                stopped = self.backend.stop(identity) if identity else self.backend.stop_reservation(spec.reservation_id)
                if stopped is not None:
                    observed = self._observation(stopped, identity, spec)
                    identity = observed.identity
                    if self._verified(observed, identity):
                        output = self._collect(identity, spec)
                        observed = output.observation
            except Exception:
                output = None
        verified = identity is not None and observed is not None and self._verified(observed, identity)
        outcome: Literal["succeeded", "failed", "cancelled", "unknown"]
        if not verified or output is None or observed is None:
            outcome = "unknown"
            reason = reason or "EXECUTION_STOP_UNVERIFIED"
        elif reason == "TOOL_CANCELLED" or (reason is None and observed.stop_reason == "cancelled"):
            outcome, reason = "cancelled", "TOOL_CANCELLED"
        elif reason is not None or observed.stop_reason is not None or observed.exit_code != 0:
            outcome, reason = "failed", reason or ("TOOL_TIMEOUT" if observed.stop_reason == "timeout" else "PROCESS_EXIT_NONZERO")
        else:
            outcome = "succeeded"
        return ProcessFacts(outcome, observed, output.stdout if output else b"", output.stderr if output else b"",
                            output.truncated if output else False, reason, digest,
                            datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))

    async def execute(self, spec: ExecutionSpec, reservation: ExecutionReservation,
                      control: ExecutionControl) -> ProcessFacts:
        control.check()
        if reservation.spec_digest != _spec_digest(spec):
            raise ExecutionError("RESERVATION_MISMATCH")
        cancelled = threading.Event()
        worker = asyncio.create_task(asyncio.to_thread(self._run, spec, reservation, control.check, cancelled))
        # Shield only to drain the owned worker. Cancellation always signals stop.
        while True:
            try:
                return await asyncio.shield(worker)
            except asyncio.CancelledError:
                cancelled.set()
                if worker.done():
                    return worker.result()


class SupervisedGitRunner:
    """Bind each fixed Git command to a separately committed runtime reservation."""

    def __init__(self, process: ForegroundProcessTool, workspace: ExecutionWorkspace, *,
                 reserve: Callable[[GitCommand, ExecutionWorkspace], tuple[ExecutionSpec, ExecutionReservation]],
                 checkpoint: Checkpoint) -> None:
        self.process = process
        self.workspace = workspace
        self._reserve = reserve
        self._checkpoint = checkpoint

    def __call__(self, command: GitCommand) -> GitCommandResult:
        self._checkpoint()
        if Path(command.cwd) != Path(self.workspace.root):
            raise ExecutionError("EXECUTION_BINDING_MISMATCH")
        spec, reservation = self._reserve(command, self.workspace)
        if (spec.argv != command.argv or spec.cwd != "."
                or spec.environment_profile_ref != command.environment_profile
                or spec.max_output_bytes != command.max_output_bytes
                or spec.timeout_seconds != command.timeout_seconds
                or spec.execution_workspace_ref != self.workspace.execution_workspace_ref
                or any(getattr(spec, key) != getattr(self.workspace, key)
                       for key in ("run_id", "workspace_id", "run_epoch", "execution_policy_digest"))
                or reservation.spec_digest != _spec_digest(spec)):
            raise ExecutionError("RESERVATION_MISMATCH")
        facts = self.process._run(spec, reservation, self._checkpoint, threading.Event())
        if facts.outcome != "succeeded" or facts.observation is None:
            # An unborn repository's `rev-parse --verify --quiet HEAD` returns 1.
            if not (facts.outcome == "failed" and facts.error_code == "PROCESS_EXIT_NONZERO"
                    and facts.observation is not None):
                raise ExecutionError(facts.error_code or "GIT_STOP_UNVERIFIED")
        observation = facts.observation
        return GitCommandResult(facts.stdout, facts.stderr, observation.exit_code,
                                observation.tree_stopped, observation.writers_drained, facts.truncated)


class GitObserveTool:
    """Synchronous worker entry; checkpoint and runner must honor invocation stop."""

    def __init__(self, observer: GitObserver, *, checkpoint: Checkpoint) -> None:
        self.observer = observer
        self._checkpoint = checkpoint

    def observe(self, arguments: dict[str, Any]) -> NativeObservation:
        validate_tool_arguments("git_observe", 1, arguments)
        self._checkpoint()
        result = self.observer.observe(arguments["observation"], tuple(arguments["paths"]),
                                       max_output_bytes=arguments["max_output_bytes"])
        self._checkpoint()
        data = {"observation": result.observation, "profile_version": result.profile_version,
                "git_version": result.git_version, "output": result.output[:65536], "head": result.head}
        evidence = {"index_before_sha256": result.index_before_sha256,
                    "index_after_sha256": result.index_after_sha256,
                    "output_sha256": hashlib.sha256(result.output.encode("utf-8")).hexdigest(),
                    "profile_version": result.profile_version}
        return NativeObservation(data, evidence, result.truncated or len(result.output) > 65536)
