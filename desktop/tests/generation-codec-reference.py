"""Read-only Python oracle for the released native generation codec."""

import json
import sys

from contracts.desktop_generation_v1 import generation_from_json, generation_to_json
from contracts.tests.test_desktop_generation_v1 import documents, prepared
from contracts.validation import ContractError


def check(case):
    try:
        value = generation_from_json(case["kind"], case["document"].encode("utf-8"))
        return {"accepted": True, "canonical": generation_to_json(case["kind"], value).decode("utf-8")}
    except (ContractError, UnicodeError, ValueError, TypeError, KeyError):
        return {"accepted": False}


if sys.argv[1:] == ["--fixtures"]:
    print(json.dumps({"documents": documents(), "deepseek": prepared("deepseek")}, ensure_ascii=True))
elif sys.argv[1:] == ["--cases"]:
    print(json.dumps([check(case) for case in json.load(sys.stdin)], ensure_ascii=True))
else:
    raise SystemExit("--fixtures or --cases required")
