"""Applicability decisions use frozen observations without starting a workspace or process."""

from dataclasses import asdict

import pytest

from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.errors import StorageError
from devflow.application.workspace_validation.applicability import (
    assess_observation,
    compare_observations,
    context_reasons,
    verified_outcome,
)


REFERENCE = ArtifactRef("result", "a" * 64, 10, "restricted_raw")


def test_pending_rerun_keeps_original_pass_but_blocks_current_pass():
    state = {
        "record": {"id": "old"},
        "request": {"scope_id": "unit", "execution_epoch": 3},
        "run": {"applied_input_seq": 1, "received_input_seq": 1, "context_revision": 4},
        "call": {"id": "call"},
        "related": [{"id": None, "supersedes_id": "old"}],
    }
    options = {"request": {"requirements_ref": asdict(REFERENCE)}, "based_input_seq": 1, "context_revision": 4}
    reasons = context_reasons(state, {"uncertainty_reasons": []}, options, REFERENCE, 3)
    result = assess_observation(
        state,
        backend_ready=True,
        result_ref=REFERENCE,
        outcome="passed",
        reasons=reasons,
        observed_at="2026-01-01T00:00:00Z",
        fingerprints=(None, None),
    )
    assert result.test_outcome == "passed"
    assert result.current_status == "inconclusive"
    assert result.reasons == ("VALIDATION_RERUN_PENDING", "VALIDATION_SUPERSEDED")


def test_sampling_drift_is_distinct_from_corrupted_evidence():
    state = {"record": {}, "request": {}, "capture": {}, "run": {"version": 1}}
    reasons = set()
    compare_observations(state, {**state, "run": {"version": 2}}, reasons)
    assert reasons == {"VALIDATION_STATE_CHANGED_DURING_OBSERVATION"}
    with pytest.raises(StorageError, match="VALIDATION_RECORD_CHANGED"):
        compare_observations(state, {**state, "capture": {"modified": True}}, reasons)


def test_undrained_process_cannot_authorize_a_pass():
    observed = {
        "physical": {"observation": {"state": "stopped", "tree_stopped": True, "writers_drained": False}},
        "counts": {"skipped": 0, "expected_failures": 0, "failures": 0, "errors": 0, "unexpected_successes": 0},
    }
    reasons = set()
    assert verified_outcome(observed, {"uncertainty_reasons": [], "observed_changes": []}, True, reasons) == "passed"
    assert reasons == {"VALIDATION_PROCESS_UNVERIFIED"}
