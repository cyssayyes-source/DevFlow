"""Read-only oracle for the released logical profile wire, without runtime assembly."""

import json
import sys

from contracts.desktop_profiles_v2 import profiles_from_json, profiles_to_json
from contracts.tests.test_desktop_profiles import documents
from contracts.tests.test_desktop_profiles_v2 import envelope, record
from contracts.validation import ContractError


def check(case):
    try:
        value = profiles_from_json(case["kind"], case["document"].encode("utf-8"))
        return {"accepted": True, "canonical": profiles_to_json(case["kind"], value).decode("utf-8")}
    except (ContractError, UnicodeError, ValueError, TypeError, KeyError):
        return {"accepted": False}


if sys.argv[1:] == ["--fixtures"]:
    values = documents()
    values["ProfileRecord"] = record()
    for kind in ("MutationResult", "RecordResult"):
        values[kind] |= envelope() | {"record": record()}
    for kind in ("ProfilePage", "ProfileHistory"):
        values[kind] |= envelope() | {"items": [record()]}
    print(json.dumps(values, ensure_ascii=True))
elif sys.argv[1:] == ["--cases"]:
    print(json.dumps([check(case) for case in json.load(sys.stdin)], ensure_ascii=True))
else:
    raise SystemExit("--fixtures or --cases required")
