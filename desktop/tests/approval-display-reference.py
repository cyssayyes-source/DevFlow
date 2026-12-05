"""Small Python oracle for approval-display-v1 codec parity."""

import json
import sys

from contracts.approval_display_v1 import approval_display_from_json, validate_approval_display
from contracts.validation import ContractError


def check(case: dict[str, object]) -> bool:
    try:
        if case["kind"] == "document":
            validate_approval_display(case["value"])
        elif case["kind"] == "json":
            approval_display_from_json(case["value"].encode("utf-8"))
        else:
            raise ValueError("unknown case")
        return True
    except (ContractError, UnicodeError, ValueError, TypeError, KeyError):
        return False


if sys.argv[1:] != ["--cases"]:
    raise SystemExit("--cases required")
print(json.dumps([check(case) for case in json.load(sys.stdin)], ensure_ascii=True))
