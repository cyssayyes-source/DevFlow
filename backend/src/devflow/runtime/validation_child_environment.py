"""Bound the selected interpreter's environment probe to its original Windows Job."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import time
from typing import Any
from uuid import uuid4

from contracts.execution_v2 import execution_from_wire, execution_to_wire
from contracts.validation import loads
from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.application.tool_execution.ports import ExecutionReservation, ExecutionSpec, ProcessIdentity, ProcessObservation
from devflow.runtime.ports.validation_facts import (
    EnvironmentFacts, EnvironmentSelection, ValidationFactsError, ValidationLimits,
)
from devflow.tools.validation_documents import canonical_document
from devflow.tools.validation_environment import environment_from_document
from devflow.tools.validation_evidence import ReportRequest, _trusted_file, report_argv
from devflow.tools.unittest_runner import runner_path


PROFILE = "devflow.validation-environment-probe.v1"


def _observation(value: dict[str, Any]) -> ProcessObservation:
    raw = execution_from_wire("ProcessObservation", value)
    return ProcessObservation(**{**raw, "identity": ProcessIdentity(**raw["identity"])})


def bound_environment(binding: dict[str, Any], *, executable: str, root: str,
                      selection: EnvironmentSelection, limits: ValidationLimits) -> EnvironmentFacts:
    """Verify stored probe structure and identity without reinterpreting parent facts."""
    try:
        return _bound_environment(binding, executable=executable, root=root, selection=selection, limits=limits)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError) as error:
        raise ValidationFactsError("VALIDATION_ENVIRONMENT_BINDING_INVALID") from error


def _bound_environment(binding: dict[str, Any], *, executable: str, root: str,
                       selection: EnvironmentSelection, limits: ValidationLimits) -> EnvironmentFacts:
    if (type(binding) is not dict or set(binding) != {
            "profile", "nonce", "argv", "runner_path", "runner_sha256", "environment", "observation"}
            or binding["profile"] != PROFILE):
        raise ValidationFactsError("VALIDATION_ENVIRONMENT_BINDING_INVALID")
    facts = environment_from_document(canonical_document(binding["environment"], maximum=limits.max_document_bytes), limits=limits)
    observation = _observation(binding["observation"])
    argv = binding["argv"]
    if (type(argv) is not list or len(argv) < 5 or any(type(part) is not str for part in argv)
            or argv[:4] != [executable, "-B", "-m", "devflow.tools.unittest_runner"]
            or argv[-1] != "--environment-only" or argv.count("--nonce") != 1
            or argv.index("--nonce") + 1 >= len(argv)
            or argv[argv.index("--nonce") + 1] != binding["nonce"]
            or type(binding["nonce"]) is not str or len(binding["nonce"]) != 64
            or any(character not in "0123456789abcdef" for character in binding["nonce"])
            or facts.process is None or facts.process.pid != observation.identity.pid
            or facts.process.creation_time_100ns != observation.identity.creation_time_100ns
            or observation.state != "stopped" or not observation.tree_stopped or not observation.writers_drained
            or observation.active_processes != 0 or observation.exit_code != 0 or observation.stop_reason is not None
            or facts.selection != selection or Path(facts.executable) != Path(executable)
            or Path(binding["environment"]["runtime"]["cwd"]) != Path(root)
            or type(binding["runner_path"]) is not str or not Path(binding["runner_path"]).is_absolute()
            or type(binding["runner_sha256"]) is not str or len(binding["runner_sha256"]) != 64
            or any(character not in "0123456789abcdef" for character in binding["runner_sha256"])):
        raise ValidationFactsError("VALIDATION_ENVIRONMENT_BINDING_INVALID")
    return facts


def expected_environment(request: dict[str, Any], root: str) -> EnvironmentFacts | None:
    """Legacy requests retain their parent comparison; bound requests require proof."""
    options = request["options"]
    mode = options.get("child_environment_binding")
    if "child_environment_binding" not in options and "environment_binding" not in request:
        return None
    if mode != "selected-interpreter.v1" or "environment_binding" not in request:
        raise ValidationFactsError("VALIDATION_ENVIRONMENT_BINDING_INVALID")
    original = options["request"]
    value = original["environment"]
    selection = EnvironmentSelection(tuple(value["distributions"]), tuple(value["environment_names"]),
        tuple(tuple(item) for item in value["configuration"]), value["version"])
    limits = ValidationLimits(**original["limits"])
    report = ReportRequest(**{**request["report"], "environment": selection})
    binding = request["environment_binding"]
    facts = bound_environment(binding, executable=original["executable"], root=root, selection=selection, limits=limits)
    observation = _observation(binding["observation"])
    if (binding["argv"] != [*report_argv(original["executable"], root, report, limits=limits), "--environment-only"]
            or binding["nonce"] != report.nonce
            or observation.identity.run_id != options["identity"]["run_id"]
            or observation.identity.workspace_id != options["workspace_id"]
            or observation.identity.run_epoch != options["identity"]["execution_epoch"]):
        raise ValidationFactsError("VALIDATION_ENVIRONMENT_BINDING_INVALID")
    return facts


def capture_child_environment(*, run_id: str, workspace_id: str, run_epoch: int,
                              execution_policy_digest: str, executable: str, root: str,
                              report: ReportRequest, limits: ValidationLimits,
                              checkpoint: Callable[[], None], timeout: float = 30) -> dict[str, Any]:
    """Probe only; never discover tests, write reports, or authorize a test call.

    The exact, local reservation covers this trusted sampling operation. Normal
    process approval and its durable reservation remain required for execution.
    """
    checkpoint()
    maximum = min(limits.max_document_bytes, 1024 * 1024)
    interpreter = _trusted_file(executable, limits.max_file_bytes)
    runner = _trusted_file(str(runner_path()), limits.max_file_bytes)
    reservation: ExecutionReservation | None = None

    def verify(value: ExecutionReservation) -> bool:
        checkpoint()
        return reservation is not None and value == reservation

    with WindowsExecutionBackend(verify_reservation=verify, max_records=1) as backend:
        workspace = backend.prepare(run_id=run_id, workspace_id=workspace_id, run_epoch=run_epoch,
            root=root, execution_policy_digest=execution_policy_digest)
        identifier = "validation_probe_" + uuid4().hex
        spec = ExecutionSpec(run_id, workspace_id, run_epoch, identifier, identifier,
            workspace.execution_workspace_ref, execution_policy_digest,
            (*report_argv(executable, root, report, limits=limits), "--environment-only"),
            timeout_seconds=timeout, max_output_bytes=maximum)
        reservation = ExecutionReservation(run_id, workspace_id, run_epoch, spec.call_id,
            spec.reservation_id, execution_policy_digest, execution_spec_digest(spec))
        identity = backend.start(spec, reservation)
        deadline = time.monotonic() + timeout
        while True:
            checkpoint()
            observation = backend.wait(identity, 0.05)
            if observation.state == "stopped" and observation.writers_drained:
                break
            if time.monotonic() >= deadline:
                raise ValidationFactsError("VALIDATION_ENVIRONMENT_PROBE_TIMEOUT")
        output = backend.collect(identity)
        if (output.truncated or output.stderr or output.observation.exit_code != 0
                or output.observation.identity != identity):
            raise ValidationFactsError("VALIDATION_ENVIRONMENT_PROBE_FAILED")
        try:
            value = loads(output.stdout)
        except ValueError as error:
            raise ValidationFactsError("VALIDATION_ENVIRONMENT_PROBE_FAILED") from error
        if (type(value) is not dict or set(value) != {
                "profile", "nonce", "argv", "runner_path", "runner_sha256", "environment"}
                or canonical_document(value, maximum=maximum).content != output.stdout
                or value["argv"] != list(spec.argv) or value["nonce"] != report.nonce
                or value["runner_path"] != str(runner_path()) or value["runner_sha256"] != runner.sha256
                or _trusted_file(executable, limits.max_file_bytes) != interpreter
                or _trusted_file(str(runner_path()), limits.max_file_bytes) != runner):
            raise ValidationFactsError("VALIDATION_ENVIRONMENT_PROBE_MISMATCH")
        value["observation"] = execution_to_wire("ProcessObservation", output.observation)
        facts = bound_environment(value, executable=executable, root=root, selection=report.environment, limits=limits)
        if facts.executable_sha256 != interpreter.sha256:
            raise ValidationFactsError("VALIDATION_ENVIRONMENT_PROBE_MISMATCH")
        checkpoint()
        return value
