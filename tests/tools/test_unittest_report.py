from copy import deepcopy
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from devflow.application.tool_execution.backend_process import BackendProcessIdentity
from devflow.tools.validation_facts import EnvironmentSelection, ValidationFactsError, ValidationLimits
from devflow.tools.unittest_report import parse_unittest_report
from devflow.tools.unittest_runner import runner_path
from devflow.tools.validation_documents import canonical_document, read_document
from devflow.tools.validation_environment import PythonEnvironmentCollector


class ReportParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Parser fixtures need a bound identity even on hosts without a Windows process probe.
        with patch("devflow.tools.validation_environment.WindowsBackendProcessProbe") as probe:
            probe.return_value.__enter__.return_value.capture_current.return_value = BackendProcessIdentity(
                "parser-fixture", 123, 456
            )
            cls.environment = PythonEnvironmentCollector(selection=EnvironmentSelection()).capture_current()

    def frames(self):
        environment = read_document(self.environment.document)
        start = {"event": "start", "profile": "unittest-json.v1", "nonce": "a" * 64, "call_id": "call",
                 "runner_path": str(runner_path()), "runner_sha256": "b" * 64, "started_ns": 100,
                 "argv": [sys.executable, "-m", "devflow.tools.unittest_runner"], "cwd": str(Path.cwd()),
                 "before_environment": environment}
        finish = {"event": "finish", "profile": "unittest-json.v1", "nonce": "a" * 64, "call_id": "call",
                  "runner_sha256": "b" * 64, "finished_ns": 101, "after_environment": environment,
                  "cases": [{"ordinal": 1, "case_id": "test.Sample.test_ok", "execution": 1, "outcomes": ["success"]}],
                  "tests": 1, "failures": 0, "errors": 0, "skipped": 0, "expected_failures": 0, "unexpected_successes": 0}
        start["canonical_version"] = finish["canonical_version"] = "validation-canonical-json.v1"
        return [start, finish]

    def encode(self, frames):
        return b"".join(canonical_document(frame).content + b"\n" for frame in frames)

    def test_valid_report_retains_exact_restricted_bytes(self):
        content = self.encode(self.frames())
        report = parse_unittest_report(content)
        self.assertEqual(report.tests, 1)
        self.assertEqual(report.cases[0].outcomes, ("success",))
        self.assertEqual(report.raw.content, content)
        self.assertEqual(report.raw.sha256, hashlib.sha256(content).hexdigest())
        self.assertFalse(hasattr(report, "passed"))

    def test_repeated_test_id_requires_explicit_contiguous_execution(self):
        frames = self.frames()
        frames[1]["tests"] = 2
        frames[1]["cases"].append({"ordinal": 2, "case_id": "test.Sample.test_ok", "execution": 2, "outcomes": ["success"]})
        self.assertEqual(len(parse_unittest_report(self.encode(frames)).cases), 2)
        for execution in (1, 3, True, 2.0):
            frames[1]["cases"][1]["execution"] = execution
            with self.subTest(execution=execution), self.assertRaises(ValueError):
                parse_unittest_report(self.encode(frames))

    def test_all_facts_counts_and_subtest_events_are_preserved(self):
        frames = self.frames()
        outcomes = [["failure", "error", "skipped"], ["expected_failure"], ["unexpected_success"]]
        frames[1].update(tests=3, failures=1, errors=1, skipped=1, expected_failures=1, unexpected_successes=1,
                         cases=[{"ordinal": index, "case_id": f"Case.test_{index}", "execution": 1, "outcomes": values}
                                for index, values in enumerate(outcomes, 1)])
        report = parse_unittest_report(self.encode(frames))
        self.assertEqual((report.tests, report.failures, report.errors, report.skipped,
                          report.expected_failures, report.unexpected_successes), (3, 1, 1, 1, 1, 1))

    def test_strict_structure_and_identity_negatives(self):
        edits = [
            lambda f: f[0].update(canonical_version="other"), lambda f: f[1].update(canonical_version="other"),
            lambda f: f[0].update(extra=True), lambda f: f[1].update(extra=True),
            lambda f: f[0].update(event="finish"), lambda f: f[1].update(event="start"),
            lambda f: f[1].update(nonce="c" * 64), lambda f: f[1].update(call_id="other"),
            lambda f: f[1].update(runner_sha256="c" * 64), lambda f: f[1].update(finished_ns=99),
            lambda f: f[1].update(tests=0, cases=[]), lambda f: f[1].update(tests=True),
            lambda f: f[1].update(tests=1.0), lambda f: f[1].update(failures=1),
            lambda f: f[1]["cases"][0].update(ordinal=2), lambda f: f[1]["cases"][0].update(outcomes=[]),
            lambda f: f[1]["cases"][0].update(outcomes=["success", "failure"]),
            lambda f: f[1]["cases"][0].update(outcomes=["expected_failure", "error"]),
            lambda f: f[1]["cases"][0].update(outcomes=["passed"]),
            lambda f: f[1]["cases"][0].update(case_id="bad\nidentity"),
        ]
        for edit in edits:
            frames = deepcopy(self.frames())
            edit(frames)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                parse_unittest_report(self.encode(frames))

    def test_incomplete_duplicate_noncanonical_and_oversized_reports_rejected(self):
        content = self.encode(self.frames())
        variants = [content[:-1], content.split(b"\n")[0] + b"\n", content + b"\n", content + content,
                    content.replace(b'"tests":1', b'"tests":NaN'),
                    content.replace(b'"tests":1', b'"tests":1,"tests":1'),
                    content.replace(b'"tests":1', b'"tests": 1')]
        for value in variants:
            with self.subTest(size=len(value)), self.assertRaises(ValueError):
                parse_unittest_report(value)
        with self.assertRaises(ValidationFactsError):
            parse_unittest_report(content, limits=ValidationLimits(max_document_bytes=len(content) - 1))


@unittest.skipUnless(os.name == "nt", "Real Windows self-identified Python report runner")
class UnittestRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.report = self.root / "report.jsonl"

    def execute(self, source, *extra):
        (self.root / "test_sample.py").write_text(source, encoding="utf-8")
        script = "import runpy,sys;sys.path=" + repr([str(Path("backend/src").resolve()), str(Path.cwd()), *sys.path]) + ";runpy.run_module('devflow.tools.unittest_runner',run_name='__main__')"
        command = [sys._base_executable, "-u", "-c", script, "--report", str(self.report),
                   "--nonce", "a" * 64, "--call-id", "call-actual", "--start-dir", ".", "--pattern", "test*.py",
                   "--top-level-dir", ".", *extra]
        result = subprocess.run(command, cwd=self.root, capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        return result, command

    def test_real_unittest_success_and_child_binding(self):
        result, command = self.execute("import unittest\nclass Sample(unittest.TestCase):\n def test_ok(self): self.assertEqual(2+2,4)\n")
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        report = parse_unittest_report(self.report.read_bytes())
        self.assertEqual(report.tests, 1)
        self.assertEqual(report.argv, tuple(command))
        self.assertEqual(report.cwd, str(self.root))
        self.assertEqual(report.runner_sha256, hashlib.sha256(runner_path().read_bytes()).hexdigest())
        self.assertNotEqual(report.before_environment.process.pid, os.getpid())
        self.assertEqual(report.before_environment.process, report.after_environment.process)

    def test_real_failures_errors_skips_expected_and_unexpected(self):
        source = """import unittest
class Sample(unittest.TestCase):
 def test_failure(self): self.fail('secret failure text')
 def test_error(self): raise RuntimeError('secret error text')
 @unittest.skip('secret skipped text')
 def test_skip(self): pass
 @unittest.expectedFailure
 def test_expected(self): self.fail('expected')
 @unittest.expectedFailure
 def test_unexpected(self): pass
 def test_subtests(self):
  with self.subTest(i=1): self.fail('subfailure')
  with self.subTest(i=2): raise RuntimeError('suberror')
"""
        result, _ = self.execute(source)
        self.assertEqual(result.returncode, 1, result.stderr.decode(errors="replace"))
        raw = self.report.read_bytes()
        report = parse_unittest_report(raw)
        self.assertEqual((report.tests, report.failures, report.errors, report.skipped,
                          report.expected_failures, report.unexpected_successes), (6, 2, 2, 1, 1, 1))
        for secret in (b"secret failure text", b"secret error text", b"secret skipped text", b"subfailure"):
            self.assertNotIn(secret, raw)

    def test_existing_report_never_imports_or_executes_test(self):
        self.report.write_bytes(b"old report")
        result, _ = self.execute("from pathlib import Path\nPath('marker').write_text('ran')\n")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.report.read_bytes(), b"old report")
        self.assertFalse((self.root / "marker").exists())

    def test_zero_cases_and_case_limit_leave_only_unfinished_start(self):
        for source, extra in (("import unittest\n", ()),
                              ("import unittest\nclass Sample(unittest.TestCase):\n def test_a(self): pass\n def test_b(self): pass\n", ("--max-cases", "1"))):
            with self.subTest(extra=extra):
                if self.report.exists():
                    self.report.unlink()
                result, _ = self.execute(source, *extra)
                self.assertEqual(result.returncode, 2)
                with self.assertRaises(ValueError):
                    parse_unittest_report(self.report.read_bytes())

    def test_start_is_written_before_import_and_unstarted_fixture_error_is_incomplete(self):
        source = """import os, unittest
from pathlib import Path
assert len(Path('report.jsonl').read_bytes().splitlines()) == 1
class Sample(unittest.TestCase):
 @classmethod
 def setUpClass(cls): raise RuntimeError('fixture failed')
 def test_never(self): pass
"""
        result, _ = self.execute(source)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(len(self.report.read_bytes().splitlines()), 1)
        with self.assertRaises(ValueError):
            parse_unittest_report(self.report.read_bytes())

    def test_zero_exit_without_finish_is_not_a_complete_test_report(self):
        result, _ = self.execute("import os\nos._exit(0)\n")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(self.report.read_bytes().splitlines()), 1)
        with self.assertRaises(ValueError):
            parse_unittest_report(self.report.read_bytes())

    def test_real_repeated_execution_has_distinct_ordinals(self):
        source = """import unittest
class Sample(unittest.TestCase):
 def test_same(self): pass
def load_tests(loader, tests, pattern):
 return unittest.TestSuite([Sample('test_same'), Sample('test_same')])
"""
        result, _ = self.execute(source)
        self.assertEqual(result.returncode, 0)
        report = parse_unittest_report(self.report.read_bytes())
        self.assertEqual(report.tests, 2)
        self.assertEqual([case.execution for case in report.cases], [1, 2])
        self.assertEqual([case.ordinal for case in report.cases], [1, 2])
        self.assertEqual(report.cases[0].case_id, report.cases[1].case_id)


if __name__ == "__main__":
    unittest.main()
