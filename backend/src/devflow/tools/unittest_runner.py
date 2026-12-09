"""Explicit authorized unittest runner; controlled-local code is not isolated."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import os
from pathlib import Path
import re
import sys
import time
from types import TracebackType
from typing import Any, BinaryIO
import unittest

from devflow.infrastructure.workspace.windows import validate_relative_path
from devflow.runtime.ports.validation_facts import (
    CANONICAL_VERSION, REPORT_PROFILE, EnvironmentSelection, TestCaseFact, TestOutcome, ValidationFactsError, ValidationLimits,
)
from .validation_documents import canonical_document, read_document
from .validation_environment import PythonEnvironmentCollector
from .unittest_report import parse_unittest_report


_ExceptionInfo = tuple[type[BaseException], BaseException, TracebackType] | tuple[None, None, None]


def runner_path() -> Path:
    return Path(__file__).resolve()


def _runner_digest() -> str:
    path = runner_path()
    with path.open("rb") as stream:
        content = stream.read(1024 * 1024 + 1)
    if len(content) > 1024 * 1024:
        raise ValidationFactsError("UNITTEST_RUNNER_LIMIT")
    return hashlib.sha256(content).hexdigest()


class _Result(unittest.TestResult):
    def __init__(self, maximum: int) -> None:
        super().__init__()
        self.maximum = maximum
        self.cases: list[TestCaseFact] = []
        self._active: unittest.TestCase | None = None
        self._case_id = ""
        self._outcomes: list[TestOutcome] = []
        self._executions: Counter[str] = Counter()
        self._events = 0

    def startTest(self, test: unittest.TestCase) -> None:
        if self._active is not None or len(self.cases) >= self.maximum:
            raise ValidationFactsError("UNITTEST_REPORT_CASE_LIMIT")
        identifier = test.id()
        if (type(identifier) is not str or not 1 <= len(identifier) <= 2048
                or any(ord(character) < 32 for character in identifier)):
            raise ValidationFactsError("UNITTEST_REPORT_CASE_ID")
        super().startTest(test)
        self._active, self._case_id, self._outcomes = test, identifier, []
        self._executions[identifier] += 1

    def stopTest(self, test: unittest.TestCase) -> None:
        if self._active is not test or not self._outcomes:
            raise ValidationFactsError("UNITTEST_REPORT_CASE_INCOMPLETE")
        self.cases.append(TestCaseFact(len(self.cases) + 1, self._case_id,
                                       self._executions[self._case_id], tuple(self._outcomes)))
        self._active = None
        super().stopTest(test)

    def _record(self, outcome: TestOutcome) -> None:
        if self._active is None:
            # setUpClass/module errors have no started TestCase. This first
            # profile rejects the incomplete run instead of inventing testsRun.
            raise ValidationFactsError("UNITTEST_REPORT_UNSTARTED_EVENT")
        self._events += 1
        if self._events > self.maximum * 8:
            raise ValidationFactsError("UNITTEST_REPORT_EVENT_LIMIT")
        self._outcomes.append(outcome)

    def addSuccess(self, test: unittest.TestCase) -> None:
        self._record("success")

    def addFailure(self, test: unittest.TestCase, err: _ExceptionInfo) -> None:
        self._record("failure")

    def addError(self, test: unittest.TestCase, err: _ExceptionInfo) -> None:
        self._record("error")

    def addSkip(self, test: unittest.TestCase, reason: str) -> None:
        self._record("skipped")

    def addExpectedFailure(self, test: unittest.TestCase, err: _ExceptionInfo) -> None:
        self._record("expected_failure")

    def addUnexpectedSuccess(self, test: unittest.TestCase) -> None:
        self._record("unexpected_success")

    def addSubTest(self, test: unittest.TestCase, subtest: unittest.TestCase,
                   err: _ExceptionInfo | None) -> None:
        if err is not None:
            if err[0] is None:
                raise ValidationFactsError("UNITTEST_REPORT_EXCEPTION_MISSING")
            self._record("failure" if issubclass(err[0], test.failureException) else "error")

    def wasSuccessful(self) -> bool:
        return not any(outcome in {"failure", "error", "unexpected_success"}
                       for case in self.cases for outcome in case.outcomes)


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bounded unittest machine report runner")
    for name in ("report", "nonce", "call-id", "start-dir", "pattern", "top-level-dir"):
        parser.add_argument("--" + name, required=True)
    for name in ("distribution", "env-name", "config"):
        parser.add_argument("--" + name, action="append", default=[])
    parser.add_argument("--max-cases", type=int, default=2000)
    parser.add_argument("--max-report-bytes", type=int, default=4 * 1024 * 1024)
    parser.add_argument("--environment-only", action="store_true")
    return parser.parse_args(argv)


def _write_frame(stream: BinaryIO, body: dict[str, Any], remaining: int) -> bytes:
    frame = canonical_document(body, maximum=remaining).content + b"\n"
    if len(frame) > remaining:
        raise ValidationFactsError("UNITTEST_REPORT_LIMIT")
    stream.write(frame)
    stream.flush()
    os.fsync(stream.fileno())
    return frame


def main(argv: list[str] | None = None) -> int:
    options = _arguments(argv)
    try:
        limits = ValidationLimits(max_cases=options.max_cases, max_document_bytes=options.max_report_bytes)
        report = Path(options.report)
        if not report.is_absolute() or re.fullmatch("[0-9a-f]{64}", options.nonce) is None:
            raise ValidationFactsError("UNITTEST_RUNNER_ARGUMENTS")
        if not 1 <= len(options.call_id) <= 256 or any(ord(character) < 32 for character in options.call_id):
            raise ValidationFactsError("UNITTEST_RUNNER_ARGUMENTS")
        validate_relative_path(options.start_dir, directory=True)
        validate_relative_path(options.top_level_dir, directory=True)
        if (not 1 <= len(options.pattern) <= 256 or any(character in options.pattern for character in "/\\\0\r\n")):
            raise ValidationFactsError("UNITTEST_RUNNER_ARGUMENTS")
        configuration = []
        for item in options.config:
            name, delimiter, value = item.partition("=")
            if not delimiter:
                raise ValidationFactsError("UNITTEST_RUNNER_ARGUMENTS")
            configuration.append((name, value))
        selection = EnvironmentSelection(tuple(sorted(options.distribution)), tuple(sorted(options.env_name)),
                                         tuple(sorted(configuration)))
        collector = PythonEnvironmentCollector(selection=selection, limits=limits)
        digest = _runner_digest()
        if options.environment_only:
            environment = collector.capture_current()
            if _runner_digest() != digest:
                raise ValidationFactsError("UNITTEST_RUNNER_CHANGED")
            document = canonical_document({"profile": "devflow.validation-environment-probe.v1",
                "nonce": options.nonce, "argv": list(sys.orig_argv),
                "runner_path": str(runner_path()), "runner_sha256": digest,
                "environment": read_document(environment.document, maximum=limits.max_document_bytes)},
                maximum=min(limits.max_document_bytes, 1024 * 1024))
            sys.stdout.buffer.write(document.content)
            sys.stdout.buffer.flush()
            return 0
        # Exclusive creation and one retained file object prevent stale report reuse.
        # Same-user test code can still modify the report: this is controlled_local.
        with report.open("xb") as stream:
            before = collector.capture_current()
            start = {"event": "start", "profile": REPORT_PROFILE, "canonical_version": CANONICAL_VERSION, "nonce": options.nonce,
                     "call_id": options.call_id, "runner_path": str(runner_path()), "runner_sha256": digest,
                     "started_ns": time.time_ns(), "argv": list(sys.orig_argv), "cwd": str(Path.cwd()),
                     "before_environment": read_document(before.document, maximum=limits.max_document_bytes)}
            first = _write_frame(stream, start, limits.max_document_bytes)
            suite = unittest.TestLoader().discover(options.start_dir, pattern=options.pattern,
                                                    top_level_dir=options.top_level_dir)
            result = _Result(limits.max_cases)
            result.startTestRun()
            try:
                suite.run(result)
            finally:
                result.stopTestRun()
            if not result.cases or result.testsRun != len(result.cases) or result._active is not None:
                raise ValidationFactsError("UNITTEST_REPORT_CASE_INCOMPLETE")
            after = collector.capture_current()
            if _runner_digest() != digest:
                raise ValidationFactsError("UNITTEST_RUNNER_CHANGED")
            counts: Counter[TestOutcome] = Counter(outcome for case in result.cases for outcome in case.outcomes)
            cases = [{**asdict(case), "outcomes": list(case.outcomes)} for case in result.cases]
            finish = {"event": "finish", "profile": REPORT_PROFILE, "canonical_version": CANONICAL_VERSION, "nonce": options.nonce,
                      "call_id": options.call_id, "runner_sha256": digest, "finished_ns": time.time_ns(),
                      "after_environment": read_document(after.document, maximum=limits.max_document_bytes),
                      "cases": cases, "tests": result.testsRun, "failures": counts["failure"],
                      "errors": counts["error"], "skipped": counts["skipped"],
                      "expected_failures": counts["expected_failure"], "unexpected_successes": counts["unexpected_success"]}
            second = canonical_document(finish, maximum=limits.max_document_bytes - len(first)).content + b"\n"
            parse_unittest_report(first + second, limits=limits)
            _write_frame(stream, finish, limits.max_document_bytes - len(first))
        return 0 if result.wasSuccessful() else 1
    except (OSError, ValueError, RuntimeError, KeyboardInterrupt):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
