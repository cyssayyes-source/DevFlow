"""Model outcomes and conservative usage settlement without a provider or database."""

import pytest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.models.budget import revised_token_charge, token_charge
from devflow.application.models.settlement import decide_settlement


@pytest.mark.parametrize(
    "prior, current, owns_step, accepted, expected, kind",
    [
        ("requesting", True, True, False, "completed", "accepted"),
        ("requesting", False, True, False, "superseded", "stale"),
        ("requesting", True, False, False, "failed", "fault"),
        ("requesting", True, True, True, "failed", "fault"),
        ("unknown", True, True, False, "failed", "fault"),
    ],
)
def test_completed_response(prior, current, owns_step, accepted, expected, kind):
    decision = decide_settlement(
        attempt_status=prior,
        result_status="completed",
        error_code=None,
        response_complete=True,
        current=current,
        owns_step=owns_step,
        already_accepted=accepted,
        allow_adoption=True,
        allow_retry=True,
    )
    assert decision.attempt_status == ("unknown" if prior == "unknown" else "completed")
    assert decision.step_status == expected
    outcome = decision.outcome("step", "attempt", response_ref="response", retry_ref=None)
    assert outcome.kind == kind
    assert outcome.response_ref == ("response" if kind == "accepted" else None)


@pytest.mark.parametrize("prior, expected", [("requesting", "retry_wait"), ("unknown", "fault")])
def test_retry_requires_known_retirement(prior, expected):
    decision = decide_settlement(
        attempt_status=prior,
        result_status="failed",
        error_code="MODEL_TIMEOUT",
        response_complete=False,
        current=True,
        owns_step=True,
        already_accepted=False,
        allow_adoption=False,
        allow_retry=True,
    )
    outcome = decision.outcome("step", "attempt", response_ref=None, retry_ref="retry")
    assert outcome.kind == expected
    assert outcome.retry_ref == ("retry" if expected == "retry_wait" else None)


def test_usage_evidence_must_improve_or_preserve_quality():
    usage = {"input_tokens": 7, "output_tokens": 3, "cached_input_tokens": 2, "measurement_quality": "unknown"}
    assert token_charge(usage, 35) == 35
    with pytest.raises(AdmissionDenied, match="MODEL_USAGE_QUALITY_REGRESSION"):
        revised_token_charge(usage, 35, revision=2, previous_revision=1, previous_quality="measured")
    usage["measurement_quality"] = "measured"
    assert revised_token_charge(usage, 35, revision=2, previous_revision=1, previous_quality="unknown") == 10
    with pytest.raises(AdmissionDenied, match="MODEL_USAGE_REVISION_CONFLICT"):
        revised_token_charge(usage, 35, revision=4, previous_revision=2, previous_quality="measured")
