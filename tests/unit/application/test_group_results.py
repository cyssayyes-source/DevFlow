"""Settlement and replay must agree on the original tool-group evidence."""

from hashlib import sha256

import pytest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution import group_results
from devflow.tools.validation import canonical_bytes


def registered(value):
    entry = group_results.entry("call", "provider", 0, value)
    content = canonical_bytes(group_results.document("run", "group", [entry]))
    return content, (content.decode(), "tool_group_result", sha256(content).hexdigest(), len(content), "restricted_raw")


@pytest.mark.parametrize("status", [None, "planned", "started", "unknown"])
def test_unsettled_calls_cannot_publish(status):
    with pytest.raises(AdmissionDenied, match="TOOL_GROUP_RESULT_INCOMPLETE"):
        group_results.settled_value(None, None if status is None else {"status": status})


def test_closure_overrides_physical_denial_and_replays_exactly():
    closure = {"reason": "denied", "evidence_ref": "denial"}
    value = group_results.settled_value(closure, {"status": "denied"})
    assert value == group_results.closure_value(closure)
    content, registration = registered(value)
    assert group_results.current_calls(content, registration) == [
        {
            "call_id": "call",
            "provider_call_id": "provider",
            "ordinal": 0,
            "value": {"kind": "not_executed", "reason": "denied", "evidence_ref": "denial"},
        }
    ]
    prior = {"document": content.decode(), "evidence_ref": "original"}
    assert group_results.replay_reference(prior, content) == "original"
    with pytest.raises(AdmissionDenied, match="TOOL_GROUP_RESULT_CONFLICT"):
        group_results.replay_reference(prior, content + b" ")


@pytest.mark.parametrize("adopted", [0, 1])
def test_progress_requires_exact_registration_and_adopted_success(adopted):
    call = {"status": "succeeded", "adopted": adopted, "result": '{"kind":"completed"}'}
    value = group_results.settled_value(None, call)
    assert value == group_results.result_value(call)
    content, registration = registered(value)
    with pytest.raises(AdmissionDenied, match="AGENT_TOOL_GROUP_RESULT_REQUIRED"):
        group_results.current_calls(content, None)
    with pytest.raises(AdmissionDenied, match="AGENT_TOOL_GROUP_RESULT_CONFLICT"):
        group_results.current_calls(content, (*registration[:-1], "projection"))
    if adopted:
        assert group_results.current_calls(content, registration)[0]["value"] == value
    else:
        with pytest.raises(AdmissionDenied, match="AGENT_TOOL_GROUP_NOT_CURRENT"):
            group_results.current_calls(content, registration)
