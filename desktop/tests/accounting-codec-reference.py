"""Read-only oracle for the two released accounting documents."""

import json
import sys

from contracts.accounting_events_v1 import decode_accounting_event
from contracts.run_accounting_v1 import decode_accounting
from contracts.tests.test_accounting_events_v1 import event
from contracts.tests.test_run_accounting_v1 import accounting
from contracts.validation import ContractError


def check(case):
    try:
        decoder = {"RunAccounting": decode_accounting, "AccountingEvent": decode_accounting_event}[case["kind"]]
        return {"accepted": True, "value": decoder(case["document"].encode("utf-8"))}
    except (ContractError, UnicodeError, ValueError, TypeError, KeyError):
        return {"accepted": False}


if sys.argv[1:] == ["--fixtures"]:
    print(json.dumps({"RunAccounting": accounting(), "AccountingEvent": event()}, ensure_ascii=True))
elif sys.argv[1:] == ["--cases"]:
    print(json.dumps([check(case) for case in json.load(sys.stdin)], ensure_ascii=True))
else:
    raise SystemExit("--fixtures or --cases required")
