"""Read-only oracle for desktop parity against the repository's Python contracts."""

import json
import sys

from contracts.api import validate_http_request, validate_http_response
from contracts.events import validate_sse_event
from contracts.tests.test_api_v2 import examples_v2
from contracts.tests.test_events_questions import FIXTURES
from contracts.tests.test_events_v2 import event_v2
from contracts.validation import ContractError


def check(case):
    try:
        if case["kind"] == "response":
            validate_http_response(case["operation"], case["status"], case["body"], version=2)
        elif case["kind"] == "event":
            frame = case["frame"]
            validate_sse_event(frame["id"], frame["event"], case["body"], version=2)
        elif case["kind"] == "request":
            request = case["request"]
            headers = {}
            if "idempotencyKey" in request:
                headers = {"Idempotency-Key": request["idempotencyKey"], "X-DevFlow-HITL-Version": "1"}
            query = request.get("query")
            if request["operation"] == "streamRunEvents":
                query = {"after_seq": request["afterSequence"]}
            validate_http_request(
                request["operation"], request.get("body"), headers=headers,
                path_params={"id": request["id"]} if "id" in request else None,
                query=query, version=2,
            )
        else:
            raise ValueError("Unknown oracle case")
        return True
    except ContractError:
        return False


if sys.argv[1:] == ["--fixtures"]:
    names = sorted(set(FIXTURES["event_payloads"]) | {"message.usage_changed"})
    result = {"http": examples_v2(), "events": {name: event_v2(name) for name in names}}
else:
    result = [check(case) for case in json.load(sys.stdin)]
json.dump(result, sys.stdout, ensure_ascii=True, allow_nan=False)
