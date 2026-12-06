"""Strict parsing of the bounded unittest-json.v1 restricted report stream."""

from collections import Counter
import re
from typing import Any, cast

from devflow.runtime.ports.validation_facts import (
    CANONICAL_VERSION, REPORT_PROFILE, EvidenceDocument, TestCaseFact, TestOutcome, UnittestReport,
    ValidationFactsError, ValidationLimits,
)
from .validation_documents import canonical_document, read_document
from .validation_environment import environment_from_document


_START_FIELDS = {"event", "profile", "canonical_version", "nonce", "call_id", "runner_path", "runner_sha256",
                 "started_ns", "argv", "cwd", "before_environment"}
_FINISH_FIELDS = {"event", "profile", "canonical_version", "nonce", "call_id", "runner_sha256", "finished_ns",
                  "after_environment", "cases", "tests", "failures", "errors", "skipped",
                  "expected_failures", "unexpected_successes"}
_OUTCOMES = {"success", "failure", "error", "skipped", "expected_failure", "unexpected_success"}


def _object(value: Any, fields: set[str]) -> dict[str, Any]:
    if type(value) is not dict or set(value) != fields:
        raise ValidationFactsError("UNITTEST_REPORT_FIELDS")
    return cast(dict[str, Any], value)


def _text(value: Any, maximum: int = 2048) -> str:
    if (type(value) is not str or not 1 <= len(value) <= maximum
            or any(ord(character) < 32 for character in value)):
        raise ValidationFactsError("UNITTEST_REPORT_TEXT")
    return value


def _integer(value: Any, *, minimum: int = 0, maximum: int = 2**63 - 1) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValidationFactsError("UNITTEST_REPORT_INTEGER")
    return value


def _digest(value: Any) -> str:
    if type(value) is not str or re.fullmatch("[0-9a-f]{64}", value) is None:
        raise ValidationFactsError("UNITTEST_REPORT_DIGEST")
    return value


def parse_unittest_report(content: bytes, *, limits: ValidationLimits | None = None) -> UnittestReport:
    """Parse facts only; report provenance and process outcome are external facts."""
    bounds = limits or ValidationLimits()
    if type(content) is not bytes or not 0 < len(content) <= bounds.max_document_bytes:
        raise ValidationFactsError("UNITTEST_REPORT_LIMIT")
    frames = content.split(b"\n")
    if len(frames) != 3 or frames[-1] != b"" or not all(frames[:2]):
        raise ValidationFactsError("UNITTEST_REPORT_INCOMPLETE")
    start = _object(read_document(EvidenceDocument(frames[0]), maximum=bounds.max_document_bytes), _START_FIELDS)
    finish = _object(read_document(EvidenceDocument(frames[1]), maximum=bounds.max_document_bytes), _FINISH_FIELDS)
    if (start["event"] != "start" or finish["event"] != "finish"
            or start["profile"] != REPORT_PROFILE or finish["profile"] != REPORT_PROFILE
            or start["canonical_version"] != CANONICAL_VERSION or finish["canonical_version"] != CANONICAL_VERSION):
        raise ValidationFactsError("UNITTEST_REPORT_SEQUENCE")
    nonce = _digest(start["nonce"])
    call_id = _text(start["call_id"], 256)
    runner_hash = _digest(start["runner_sha256"])
    if (finish["nonce"] != nonce or finish["call_id"] != call_id
            or finish["runner_sha256"] != runner_hash):
        raise ValidationFactsError("UNITTEST_REPORT_BINDING")
    started = _integer(start["started_ns"], minimum=1)
    finished = _integer(finish["finished_ns"], minimum=started)
    argv = start["argv"]
    if type(argv) is not list or not 1 <= len(argv) <= 256:
        raise ValidationFactsError("UNITTEST_REPORT_ARGV")
    arguments = tuple(_text(argument, 30000) for argument in argv)
    if sum(map(len, arguments)) > 30000:
        raise ValidationFactsError("UNITTEST_REPORT_ARGV")
    before = environment_from_document(canonical_document(start["before_environment"], maximum=bounds.max_document_bytes), limits=bounds)
    after = environment_from_document(canonical_document(finish["after_environment"], maximum=bounds.max_document_bytes), limits=bounds)
    if (before.selection != after.selection or before.process != after.process
            or before.process is None):
        raise ValidationFactsError("UNITTEST_REPORT_ENVIRONMENT_BINDING")
    cases = finish["cases"]
    if type(cases) is not list or not 1 <= len(cases) <= bounds.max_cases:
        raise ValidationFactsError("UNITTEST_REPORT_CASE_LIMIT")
    counts: Counter[str] = Counter()
    executions: Counter[str] = Counter()
    facts: list[TestCaseFact] = []
    events = 0
    for ordinal, value in enumerate(cases, 1):
        case = _object(value, {"ordinal", "case_id", "execution", "outcomes"})
        case_id = _text(case["case_id"])
        executions[case_id] += 1
        if (_integer(case["ordinal"], minimum=1) != ordinal
                or _integer(case["execution"], minimum=1) != executions[case_id]):
            raise ValidationFactsError("UNITTEST_REPORT_CASE_SEQUENCE")
        outcomes = case["outcomes"]
        if (type(outcomes) is not list or not outcomes
                or any(type(outcome) is not str or outcome not in _OUTCOMES for outcome in outcomes)):
            raise ValidationFactsError("UNITTEST_REPORT_OUTCOME")
        events += len(outcomes)
        if events > bounds.max_cases * 8:
            raise ValidationFactsError("UNITTEST_REPORT_EVENT_LIMIT")
        if (any(outcome in outcomes for outcome in ("success", "expected_failure", "unexpected_success"))
                and len(outcomes) != 1):
            raise ValidationFactsError("UNITTEST_REPORT_OUTCOME")
        counts.update(outcomes)
        facts.append(TestCaseFact(ordinal, case_id, executions[case_id], tuple(cast(list[TestOutcome], outcomes))))
    count_names = {"failures": "failure", "errors": "error", "skipped": "skipped",
                   "expected_failures": "expected_failure", "unexpected_successes": "unexpected_success"}
    if _integer(finish["tests"], minimum=1, maximum=bounds.max_cases) != len(facts):
        raise ValidationFactsError("UNITTEST_REPORT_COUNTS")
    for field, outcome in count_names.items():
        if _integer(finish[field], maximum=bounds.max_cases * 8) != counts[outcome]:
            raise ValidationFactsError("UNITTEST_REPORT_COUNTS")
    return UnittestReport(nonce, call_id, _text(start["runner_path"], 32767), runner_hash,
                          started, finished, arguments, _text(start["cwd"], 32767), before, after,
                          tuple(facts), len(facts), counts["failure"], counts["error"], counts["skipped"],
                          counts["expected_failure"], counts["unexpected_success"], EvidenceDocument(content))
