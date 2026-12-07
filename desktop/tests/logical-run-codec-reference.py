"""Read-only oracle for the released logical Run creation document."""

import json
import sys

from contracts.logical_run_v1 import MAX_REQUEST_BYTES, decode_logical_request, encode_logical_request
from contracts.tests.test_logical_run_v1 import request
from contracts.validation import ContractError


def check(document):
    try:
        value = decode_logical_request(document.encode("utf-8"))
        return {"accepted": True, "value": value, "canonical": encode_logical_request(value).decode("utf-8")}
    except (ContractError, UnicodeError, ValueError, TypeError):
        return {"accepted": False}


if sys.argv[1:] == ["--fixtures"]:
    print(json.dumps({"request": request(), "maximum": MAX_REQUEST_BYTES}, ensure_ascii=True))
elif sys.argv[1:] == ["--cases"]:
    print(json.dumps([check(document) for document in json.load(sys.stdin)], ensure_ascii=True))
else:
    raise SystemExit("--fixtures or --cases required")
