"""Read-only oracle for the released logical observation documents."""

import json
import sys

from contracts.logical_observation_v1 import decode_event, decode_snapshot
from contracts import logical_observation_v2
from contracts.tests.test_accounting_events_v1 import event
from contracts.tests.test_api_v2 import examples_v2
from contracts.tests.test_events_questions import FIXTURES
from contracts.tests.test_events_v2 import event_v2
from contracts.tests.test_logical_observation_v1 import snapshot
from contracts.tests.test_logical_observation_v2 import snapshot as snapshot_v2, approval_response
from contracts.validation import ContractError


def check(case):
    try:
        if case["kind"] == "approval-v2":
            value = json.loads(case["document"])
            logical_observation_v2.validate_control_response("decideApproval", 202, value)
            return {"accepted": True, "value": value}
        decoder = (logical_observation_v2.decode_snapshot if case.get("version") == 2 else decode_snapshot) if case["kind"] == "snapshot" else decode_event
        return {"accepted": True, "value": decoder(case["document"].encode("utf-8"))}
    except (ContractError, UnicodeError, ValueError, TypeError, KeyError):
        return {"accepted": False}


if sys.argv[1:] == ["--fixtures"]:
    names = sorted(set(FIXTURES["event_payloads"]) | {"message.usage_changed"})
    result = {"snapshot": snapshot(), "snapshotV2": snapshot_v2(), "approvalV2": approval_response(), "accounting": event(), "http": examples_v2(),
              "events": {name: event_v2(name) for name in names}}
elif sys.argv[1:] == ["--cases"]:
    result = [check(case) for case in json.load(sys.stdin)]
else:
    raise SystemExit("--fixtures or --cases required")
json.dump(result, sys.stdout, ensure_ascii=True, allow_nan=False)
