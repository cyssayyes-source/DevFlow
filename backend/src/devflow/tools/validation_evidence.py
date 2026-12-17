"""Bind bounded observations to one preauthorized process; never execute or pass it."""

from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path
import re
import secrets
import threading
from typing import Any

from contracts.execution_v2 import execution_to_wire, validate_execution_binding
from devflow.workspaces.policy import validate_relative_path
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.tool_execution.ports import (
    ExecutionCapabilities, ExecutionReservation, ExecutionSpec, ExecutionWorkspace, ProcessIdentity,
)
from devflow.tools.validation_facts import (
    CANONICAL_VERSION, REPORT_PROFILE, EnvironmentFacts, EnvironmentSelection,
    EvidenceDocument, InputManifest, UnittestReport, ValidationEvidence,
    ValidationFactsError, ValidationLimits,
)
from devflow.workspaces.models import FileSnapshot, WorkspaceError, WorkspaceReader
from .input_manifest import validate_input_manifest
from .native_types import Checkpoint, FileAccessGuard
from .process import ProcessFacts
from .validation_documents import canonical_document, read_document
from .validation_environment import verify_environment


@dataclass(frozen=True, slots=True)
class ReportRequest:
    """Generated before approval; its exact path/nonce/options belong in spec argv."""

    path: str
    nonce: str
    call_id: str
    start_directory: str
    top_level_directory: str
    pattern: str
    environment: EnvironmentSelection


@dataclass(frozen=True, slots=True)
class ValidationCapture:
    capture_id: str
    request: ReportRequest
    workspace: ExecutionWorkspace
    capabilities: ExecutionCapabilities
    spec: ExecutionSpec
    reservation: ExecutionReservation
    pre_manifest: InputManifest
    pre_environment: EnvironmentFacts
    report_before: FileSnapshot
    runner_document: EvidenceDocument
    runner_path: str
    interpreter_document: EvidenceDocument
    observed_before_ns: int
    expected_environment: EnvironmentFacts | None = None


def new_report_request(*, call_id: str, report_directory: str, start_directory: str,
                       top_level_directory: str, environment: EnvironmentSelection,
                       pattern: str = "test*.py") -> ReportRequest:
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", call_id):
        raise ValidationFactsError("INVALID_VALIDATION_CALL")
    for directory in (report_directory, start_directory, top_level_directory):
        validate_relative_path(directory, directory=True)
    if not re.fullmatch(r"[A-Za-z0-9_.*?-]{1,128}\.py", pattern):
        raise ValidationFactsError("INVALID_TEST_SELECTION")
    nonce = secrets.token_hex(32)
    path = nonce + ".jsonl" if report_directory == "." else report_directory + "/" + nonce + ".jsonl"
    return ReportRequest(path, nonce, call_id, start_directory, top_level_directory, pattern, environment)


def report_argv(executable: str, root: str, request: ReportRequest,
                *, limits: ValidationLimits | None = None) -> tuple[str, ...]:
    """Build a command for A to authorize, without launching or reserving it."""
    bounds = limits or ValidationLimits()
    validate_relative_path(request.path)
    for directory in (request.start_directory, request.top_level_directory):
        validate_relative_path(directory, directory=True)
    if (not re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", request.call_id)
            or not re.fullmatch(r"[0-9a-f]{64}", request.nonce)
            or not re.fullmatch(r"[A-Za-z0-9_.*?-]{1,128}\.py", request.pattern)):
        raise ValidationFactsError("INVALID_REPORT_REQUEST")
    options = [executable, "-B", "-m", "devflow.tools.unittest_runner",
               "--report", str(Path(root) / request.path), "--nonce", request.nonce,
               "--call-id", request.call_id, "--start-dir", request.start_directory,
               "--top-level-dir", request.top_level_directory, "--pattern", request.pattern,
               "--max-cases", str(bounds.max_cases), "--max-report-bytes", str(bounds.max_document_bytes)]
    for name in request.environment.distributions:
        options.extend(("--distribution", name))
    for name in request.environment.environment_names:
        options.extend(("--env-name", name))
    for key, value in request.environment.configuration:
        options.extend(("--config", key + "=" + value))
    return tuple(options)


def _trusted_file(path: str, limit: int) -> EvidenceDocument:
    location = Path(path)
    if not location.is_absolute():
        raise ValidationFactsError("VALIDATION_EXECUTABLE_PATH_INVALID")
    workspace = WindowsWorkspace(location.parent, max_file_bytes=limit)
    observation = workspace.inspect_file(location.name)
    if not observation.snapshot.exists or observation.content is None:
        raise ValidationFactsError("VALIDATION_EXECUTABLE_UNAVAILABLE")
    return EvidenceDocument(observation.content)


class ValidationEvidenceCollector:
    """Trusted per-call instance. It reads facts and keeps detected interference.

    A must register these original objects/bytes and the authorized invocation.
    A JSON report is not a trusted producer simply because it parses. The test
    process can alter its own runner under controlled_local privileges.
    """

    def __init__(self, workspace: WorkspaceReader, *, access_guard: FileAccessGuard,
                 checkpoint: Checkpoint, limits: ValidationLimits | None = None) -> None:
        if not callable(access_guard) or not callable(checkpoint):
            raise TypeError("Trusted access and cancellation callbacks are required")
        self.workspace = workspace
        self._guard = access_guard
        self._checkpoint = checkpoint
        self.limits = limits or ValidationLimits()
        if workspace.max_file_bytes < self.limits.max_document_bytes:
            raise ValidationFactsError("REPORT_READ_LIMIT_TOO_SMALL")
        self._capture: ValidationCapture | None = None
        self._result: ValidationEvidence | None = None
        self._changes: set[str] = set()
        self._reasons: set[str] = set()
        self._lock = threading.Lock()

    def _report_file(self, path: str) -> tuple[FileSnapshot, bytes | None]:
        self._checkpoint()
        if self._guard(path, "read") is not True:
            raise ValidationFactsError("REPORT_READ_NOT_AUTHORIZED")
        observation = self.workspace.inspect_file(path)
        return observation.snapshot, observation.content

    def begin(self, *, workspace: ExecutionWorkspace, capabilities: ExecutionCapabilities,
              spec: ExecutionSpec, reservation: ExecutionReservation, request: ReportRequest,
              pre_manifest: InputManifest, pre_environment: EnvironmentFacts,
              expected_environment: EnvironmentFacts | None = None) -> ValidationCapture:
        import time
        from . import unittest_runner

        with self._lock:
            if self._capture is not None:
                raise ValidationFactsError("VALIDATION_CAPTURE_ALREADY_STARTED")
            validate_execution_binding(execution_to_wire("ExecutionWorkspace", workspace),
                                       execution_to_wire("ExecutionSpec", spec),
                                       execution_to_wire("ExecutionReservation", reservation))
            validate_input_manifest(pre_manifest, limits=self.limits)
            verify_environment(pre_environment, limits=self.limits)
            # ExecutionWorkspace uses Python stat identity; WindowsWorkspace uses
            # Win32 volume/file IDs. Verify each against its original API.
            root_stat = self.workspace.stat()
            if workspace.root_identity != (root_stat.st_dev, root_stat.st_ino):
                raise ValidationFactsError("VALIDATION_ROOT_IDENTITY_MISMATCH")
            if (Path(workspace.root) != self.workspace.root or spec.cwd != "."
                    or pre_manifest.root_identity != self.workspace.root_identity
                    or capabilities.environment_digest != workspace.environment_digest
                    or capabilities.execution_mode != "controlled_local"
                    or request.call_id != spec.call_id or pre_environment.selection != request.environment
                    or re.fullmatch(r"[0-9a-f]{64}", request.nonce) is None
                    or spec.argv != report_argv(spec.argv[0], workspace.root, request, limits=self.limits)):
                raise ValidationFactsError("VALIDATION_BINDING_MISMATCH")
            excluded = pre_manifest.selection.excluded_roots
            if not any(request.path == item or request.path.startswith(item + "/") for item in excluded):
                raise ValidationFactsError("REPORT_OUTPUT_MUST_BE_EXPLICITLY_EXCLUDED")
            report_before, content = self._report_file(request.path)
            if report_before.exists or content is not None:
                raise ValidationFactsError("REPORT_ALREADY_EXISTS")
            runner_path = str(Path(unittest_runner.__file__).absolute())
            runner = _trusted_file(runner_path, min(16 * 1024 * 1024, self.limits.max_file_bytes))
            interpreter = _trusted_file(spec.argv[0], min(16 * 1024 * 1024, self.limits.max_file_bytes))
            if expected_environment is not None:
                verify_environment(expected_environment, limits=self.limits)
                if (expected_environment.selection != request.environment
                        or Path(expected_environment.executable) != Path(spec.argv[0])
                        or expected_environment.executable_sha256 != interpreter.sha256):
                    raise ValidationFactsError("VALIDATION_EXPECTED_ENVIRONMENT_MISMATCH")
            capture = ValidationCapture(secrets.token_hex(32), request, workspace, capabilities,
                                        spec, reservation, pre_manifest, pre_environment, report_before,
                                        runner, runner_path, interpreter, time.time_ns(), expected_environment)
            self._capture = capture
            self._remember(pre_manifest)
            return capture

    def _remember(self, manifest: InputManifest) -> None:
        self._reasons.update(manifest.uncertainty_reasons)
        self._changes.update(manifest.observed_changes)
        if len(self._reasons) + len(self._changes) > 8 * self.limits.max_entries + 64:
            raise ValidationFactsError("VALIDATION_STICKY_FACT_LIMIT")

    def observe_manifest(self, capture: ValidationCapture, manifest: InputManifest) -> None:
        with self._lock:
            self._bound_capture(capture)
            self._manifest_binding(capture, manifest)
            self._remember(manifest)
            if manifest.input_fingerprint != capture.pre_manifest.input_fingerprint:
                self._reasons.add("INPUT_CHANGED_DURING_WINDOW")

    def record_interference(self, capture: ValidationCapture, *, reason: str, paths: tuple[str, ...]) -> None:
        with self._lock:
            self._bound_capture(capture)
            if (type(paths) is not tuple or len(paths) > self.limits.max_entries
                    or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", reason)):
                raise ValidationFactsError("INVALID_INTERFERENCE_FACT")
            for path in paths:
                validate_relative_path(path)
            self._reasons.add("OBSERVED_INTERFERENCE:" + reason)
            self._changes.update(paths)
            self._remember(capture.pre_manifest)

    def _bound_capture(self, capture: ValidationCapture) -> None:
        if capture is not self._capture or self._result is not None:
            raise ValidationFactsError("VALIDATION_CAPTURE_NOT_CURRENT")

    def _manifest_binding(self, capture: ValidationCapture, manifest: InputManifest) -> None:
        validate_input_manifest(manifest, limits=self.limits)
        if (manifest.selection != capture.pre_manifest.selection
                or manifest.root_identity != capture.pre_manifest.root_identity):
            raise ValidationFactsError("VALIDATION_MANIFEST_BINDING_MISMATCH")

    def finish(self, capture: ValidationCapture, *, identity: ProcessIdentity,
               facts: ProcessFacts, post_manifest: InputManifest,
               post_environment: EnvironmentFacts) -> ValidationEvidence:
        from .unittest_report import parse_unittest_report

        with self._lock:
            self._bound_capture(capture)
            self._manifest_binding(capture, post_manifest)
            verify_environment(post_environment, limits=self.limits)
            validate_execution_binding(execution_to_wire("ExecutionWorkspace", capture.workspace),
                                       execution_to_wire("ExecutionSpec", capture.spec),
                                       execution_to_wire("ExecutionReservation", capture.reservation),
                                       identity=execution_to_wire("ProcessIdentity", identity),
                                       backend_id=capture.capabilities.backend_id)
            if (facts.spec_digest != capture.reservation.spec_digest
                    or facts.observation is None or facts.observation.identity != identity
                    or post_environment.selection != capture.pre_environment.selection
                    or type(facts.stdout) is not bytes or type(facts.stderr) is not bytes
                    or type(facts.truncated) is not bool
                    or len(facts.stdout) + len(facts.stderr) > capture.spec.max_output_bytes):
                raise ValidationFactsError("VALIDATION_PROCESS_FACTS_MISMATCH")
            execution_to_wire("ProcessObservation", facts.observation)
            self._remember(post_manifest)
            if post_manifest.input_fingerprint != capture.pre_manifest.input_fingerprint:
                self._reasons.add("INPUT_CHANGED_DURING_WINDOW")
            # A bound project environment supplies dependency facts. The backend
            # still supplies host identity and must stay stable during collection.
            for environment in (capture.pre_environment, post_environment):
                if capture.expected_environment is None:
                    self._reasons.update(environment.uncertainty_reasons)
                else:
                    self._reasons.update(set(environment.uncertainty_reasons) & {
                        "PROCESS_IDENTITY_UNVERIFIED", "ENVIRONMENT_CHANGED",
                        "FILE_CHANGED_DURING_CAPTURE", "DISTRIBUTION_METADATA_CHANGED",
                    })
            if post_environment.fingerprint != capture.pre_environment.fingerprint:
                self._reasons.add("PARENT_ENVIRONMENT_CHANGED")
            observation = facts.observation
            stopped = (observation.state == "stopped" and observation.tree_stopped
                       and observation.writers_drained and observation.active_processes == 0
                       and type(observation.exit_code) is int)
            if not stopped:
                self._reasons.add("PROCESS_STOP_UNVERIFIED")
            if facts.truncated:
                self._reasons.add("PROCESS_OUTPUT_TRUNCATED")
            process_failure = facts.error_code is not None or observation.stop_reason is not None
            report: UnittestReport | None = None
            raw: bytes | None = None
            report_snapshot: FileSnapshot | None = None
            if stopped:
                try:
                    report_snapshot, raw = self._report_file(capture.request.path)
                    if raw is None:
                        raise ValidationFactsError("REPORT_MISSING")
                    if (report_snapshot.parent_identity != capture.report_before.parent_identity
                            or report_snapshot.root_identity != capture.report_before.root_identity):
                        raise ValidationFactsError("REPORT_PARENT_IDENTITY_CHANGED")
                    if len(raw) > self.limits.max_document_bytes:
                        raise ValidationFactsError("REPORT_BYTE_LIMIT")
                    report = parse_unittest_report(raw, limits=self.limits)
                    self._verify_report(capture, report, identity, observation.exit_code)
                    if (_trusted_file(capture.runner_path, min(16 * 1024 * 1024, self.limits.max_file_bytes))
                            != capture.runner_document):
                        self._reasons.add("RUNNER_CHANGED")
                    if (_trusted_file(capture.spec.argv[0], min(16 * 1024 * 1024, self.limits.max_file_bytes))
                            != capture.interpreter_document):
                        self._reasons.add("INTERPRETER_CHANGED")
                except (ValueError, OSError, WorkspaceError) as exc:
                    self._reasons.add(getattr(exc, "code", "REPORT_INVALID"))
                    report = None
            else:
                self._reasons.add("REPORT_NOT_READ_WHILE_WRITERS_UNVERIFIED")
            verified_test_failure = (
                facts.error_code == "PROCESS_EXIT_NONZERO" and observation.stop_reason is None
                and not facts.truncated and report is not None and observation.exit_code == 1
                and bool(report.failures or report.errors or report.unexpected_successes)
            )
            if process_failure and not verified_test_failure:
                self._reasons.add("PROCESS_INTERRUPTED_OR_FAILED")
            value: dict[str, Any] = {
                "profile": "validation-evidence.v1", "canonical_version": CANONICAL_VERSION,
                "capture_id": capture.capture_id, "spec": execution_to_wire("ExecutionSpec", capture.spec),
                "reservation": asdict(capture.reservation), "identity": asdict(identity),
                "workspace": {**asdict(capture.workspace), "root_identity": list(capture.workspace.root_identity)},
                "backend": {**asdict(capture.capabilities), "supported": list(capture.capabilities.supported),
                            "unsupported": list(capture.capabilities.unsupported)},
                "manifest_before": capture.pre_manifest.document.sha256,
                "manifest_after": post_manifest.document.sha256,
                "input_fingerprint_before": capture.pre_manifest.input_fingerprint.sha256,
                "input_fingerprint_after": post_manifest.input_fingerprint.sha256,
                "environment_before": capture.pre_environment.document.sha256,
                "environment_after": post_environment.document.sha256,
                "runner_sha256": capture.runner_document.sha256,
                "interpreter_sha256": capture.interpreter_document.sha256,
                "report_path": capture.request.path, "report_nonce": capture.request.nonce,
                "report_profile": REPORT_PROFILE, "report_sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None,
                "report_size_bytes": len(raw) if raw is not None else None,
                "report_snapshot": asdict(report_snapshot) if report_snapshot else None,
                "report_verified": report is not None,
                "process": {"outcome": facts.outcome, "observation": asdict(observation),
                            "error_code": facts.error_code, "truncated": facts.truncated,
                            "stdout_sha256": hashlib.sha256(facts.stdout).hexdigest(),
                            "stderr_sha256": hashlib.sha256(facts.stderr).hexdigest()},
                "observed_changes": sorted(self._changes), "uncertainty_reasons": sorted(self._reasons),
                "limitations": ["non_atomic_input_sampling", "unobserved_transient_changes_possible",
                                "controlled_local_report_is_not_isolated_attestation"],
            }
            if capture.expected_environment is not None:
                value["expected_environment"] = capture.expected_environment.document.sha256
            document = canonical_document(value, maximum=self.limits.max_document_bytes)
            read_document(document, maximum=self.limits.max_document_bytes)
            result = ValidationEvidence(capture.pre_manifest, post_manifest, report,
                                        EvidenceDocument(raw) if raw is not None else None,
                                        tuple(sorted(self._reasons)), tuple(sorted(self._changes)), document)
            self._result = result
            return result

    def _verify_report(self, capture: ValidationCapture, report: UnittestReport,
                       identity: ProcessIdentity, exit_code: int | None) -> None:
        import time

        if (report.nonce != capture.request.nonce or report.call_id != capture.spec.call_id
                or report.argv != capture.spec.argv or Path(report.cwd) != self.workspace.root
                or report.runner_path != capture.runner_path
                or report.runner_sha256 != capture.runner_document.sha256
                or report.started_ns < capture.observed_before_ns or report.finished_ns > time.time_ns()):
            raise ValidationFactsError("REPORT_INVOCATION_MISMATCH")
        for environment in (report.before_environment, report.after_environment):
            verify_environment(environment, limits=self.limits)
            if (environment.process is None or environment.process.pid != identity.pid
                    or environment.process.creation_time_100ns != identity.creation_time_100ns
                    or environment.selection != capture.request.environment
                    or environment.executable_sha256 != capture.interpreter_document.sha256
                    or Path(environment.executable) != Path(capture.spec.argv[0])):
                raise ValidationFactsError("REPORT_CHILD_ENVIRONMENT_MISMATCH")
            if capture.pre_environment.process is None:
                self._reasons.add("PARENT_HOST_SCOPE_UNVERIFIED")
            elif environment.process.local_scope != capture.pre_environment.process.local_scope:
                raise ValidationFactsError("REPORT_CHILD_HOST_SCOPE_MISMATCH")
            self._reasons.update(environment.uncertainty_reasons)
        if report.before_environment.process != report.after_environment.process:
            raise ValidationFactsError("REPORT_CHILD_IDENTITY_CHANGED")
        if report.before_environment.fingerprint != report.after_environment.fingerprint:
            self._reasons.add("CHILD_ENVIRONMENT_CHANGED")
        if capture.expected_environment is None:
            if report.before_environment.fingerprint != capture.pre_environment.fingerprint:
                self._reasons.add("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT")
        else:
            self._reasons.update(capture.expected_environment.uncertainty_reasons)
            if report.before_environment.fingerprint != capture.expected_environment.fingerprint:
                self._reasons.add("CHILD_ENVIRONMENT_DIFFERS_FROM_EXPECTED")
        expected_exit = 1 if report.failures or report.errors or report.unexpected_successes else 0
        if exit_code != expected_exit:
            self._reasons.add("REPORT_EXIT_CODE_CONFLICT")
