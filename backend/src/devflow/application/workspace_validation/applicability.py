"""Decide whether a historical test result still applies to its original scope."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.errors import StorageError


ValidationStatus = Literal["passed", "failed", "inconclusive"]


@dataclass(frozen=True, slots=True)
class ValidationApplicability:
    validation_id: str
    call_id: str
    scope_id: str
    result_ref: ArtifactRef
    test_outcome: ValidationStatus
    current_status: ValidationStatus
    reasons: tuple[str, ...]
    observed_at: str
    input_fingerprint: str | None
    environment_fingerprint: str | None
    atomic_snapshot: bool = False


def context_reasons(
    state: dict[str, Any],
    observed: dict[str, Any],
    options: dict[str, Any],
    requirements: ArtifactRef,
    execution_epoch: int,
) -> set[str]:
    """Check the frozen request against requirements, input progress and reruns."""
    record, request, run = state["record"], state["request"], state["run"]
    reasons = set(observed["uncertainty_reasons"])
    if any(type(reason) is not str or not reason for reason in reasons):
        raise StorageError("VALIDATION_REASONS_CORRUPT")
    if options["request"]["requirements_ref"] != asdict(requirements):
        reasons.add("VALIDATION_REQUIREMENTS_CHANGED")
    if (request["execution_epoch"], options["based_input_seq"], options["context_revision"]) != (
        execution_epoch,
        run["applied_input_seq"],
        run["context_revision"],
    ):
        reasons.add("VALIDATION_CONTEXT_CHANGED")
    if run["received_input_seq"] != run["applied_input_seq"]:
        reasons.add("VALIDATION_INPUTS_PENDING")
    related = state["related"]
    superseded = {row["supersedes_id"] for row in related if row["supersedes_id"] is not None}
    if record["id"] in superseded:
        reasons.add("VALIDATION_SUPERSEDED")
    if any(row["id"] is None for row in related):
        reasons.add("VALIDATION_RERUN_PENDING")
    if sum(row["id"] is not None and row["id"] not in superseded for row in related) > 1:
        reasons.add("VALIDATION_RERUN_AMBIGUOUS")
    return reasons


def verified_outcome(
    observed: dict[str, Any],
    evidence: dict[str, Any],
    complete_coverage: bool,
    reasons: set[str],
) -> ValidationStatus:
    """Use counts only after matching the persisted result with the parsed report."""
    counts = observed["counts"]
    reasons.update(evidence["uncertainty_reasons"])
    if not complete_coverage:
        reasons.add("VALIDATION_ORIGINAL_COVERAGE_INCOMPLETE")
    if evidence["observed_changes"]:
        reasons.add("VALIDATION_INPUT_CHANGED_DURING_EXECUTION")
    if counts["skipped"] or counts["expected_failures"]:
        reasons.add("VALIDATION_CASES_NOT_PASSED")
    physical = observed["physical"]
    failed = bool(counts["failures"] or counts["errors"] or counts["unexpected_successes"])
    if (
        physical is None
        or physical["observation"]["state"] != "stopped"
        or physical["observation"]["tree_stopped"] is not True
        or physical["observation"]["writers_drained"] is not True
        or physical["observation"]["active_processes"] != 0
        or physical["observation"]["exit_code"] != int(failed)
        or observed["effective_result"]["kind"] != "completed"
        or observed["effective_result"]["outcome"] not in {"succeeded", "failed"}
        or observed["disposed"] is not True
    ):
        reasons.add("VALIDATION_PROCESS_UNVERIFIED")
    return "failed" if failed else "inconclusive" if counts["skipped"] or counts["expected_failures"] else "passed"


def compare_observations(state: dict[str, Any], final: dict[str, Any], reasons: set[str]) -> None:
    """Separate immutable evidence corruption from a stale observation."""
    if any(final[key] != state[key] for key in ("record", "request", "capture")):
        raise StorageError("VALIDATION_RECORD_CHANGED")
    if final != state:
        reasons.add("VALIDATION_STATE_CHANGED_DURING_OBSERVATION")


def assess_observation(
    state: dict[str, Any],
    *,
    backend_ready: bool,
    result_ref: ArtifactRef,
    outcome: ValidationStatus,
    reasons: set[str],
    observed_at: str,
    fingerprints: tuple[str | None, str | None],
) -> ValidationApplicability:
    """Report original outcome separately from its current applicability."""
    record, request, call = state["record"], state["request"], state["call"]
    if not backend_ready:
        reasons.add("VALIDATION_BACKEND_NOT_READY")
    status: ValidationStatus = "inconclusive" if reasons else outcome
    return ValidationApplicability(
        record["id"],
        call["id"],
        request["scope_id"],
        result_ref,
        outcome,
        status,
        tuple(sorted(reasons)),
        observed_at,
        *fingerprints,
    )
