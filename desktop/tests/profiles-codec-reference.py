"""Read-only Python oracle for the released desktop profile codec."""

import json
from pathlib import Path
import sys

from contracts.desktop_profiles_v1 import profiles_from_json, profiles_to_json
from contracts.tests.test_desktop_profiles import documents
from contracts.validation import ContractError


def check(case):
    try:
        value = profiles_from_json(case["kind"], case["document"].encode("utf-8"))
        return {"accepted": True, "canonical": profiles_to_json(case["kind"], value).decode("utf-8")}
    except (ContractError, UnicodeError, ValueError, TypeError, KeyError):
        return {"accepted": False}


if sys.argv[1:] == ["--fixtures"]:
    print(json.dumps(documents(), ensure_ascii=True))
elif sys.argv[1:] == ["--cases"]:
    print(json.dumps([check(case) for case in json.load(sys.stdin)], ensure_ascii=True))
elif sys.argv[1:] == ["--endpoints"]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend" / "src"))
    from devflow.application.common.credentials import canonicalize_endpoint

    results = []
    for value in json.load(sys.stdin):
        try:
            results.append({"accepted": True, "canonical": canonicalize_endpoint(value)})
        except (ValueError, TypeError):
            results.append({"accepted": False})
    print(json.dumps(results, ensure_ascii=True))
else:
    raise SystemExit("--fixtures, --cases or --endpoints required")
