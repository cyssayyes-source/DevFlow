"""Current validation observations consume original approved Windows evidence."""

import asyncio
import os
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.application.runs.control import PauseCommand
from devflow.application.common.artifacts import ArtifactError
from devflow.runtime.validation_applicability import ValidationApplicabilityService
from devflow.tools.input_manifest import ManifestCollector
from tests.integration.test_process_validation import ValidationProcessFixture


@unittest.skipUnless(os.name == "nt", "Real Windows process and validation journal")
class ValidationApplicabilityTests(ValidationProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_validation_process()
        self.reader = ValidationApplicabilityService(self.scheduler, self.store)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def execute_validation(self, *, call_id="validation", supersedes_id=None):
        prepared = self.prepare_validation(self.validation_request(supersedes_id=supersedes_id), call_id=call_id)
        await self.approve(prepared)
        await self.gateway.execute(prepared)
        return next(row for row in self.validation_rows("validation_records") if row["call_id"] == call_id)

    def inspect(self, record):
        return self.reader.inspect(self.identity, record["id"], requirements_ref=self.source.reference)

    async def test_actual_success_changes_and_requirements_keep_historical_record(self):
        record = await self.execute_validation()
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No execution from query")):
            first = self.inspect(record)
            self.assertEqual(first.test_outcome, "passed")
            self.assertEqual(first.current_status, "inconclusive")
            self.assertIn("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT", first.reasons)
            self.assertNotIn("VALIDATION_INPUT_CHANGED", first.reasons)
            self.assertIsNotNone(first.input_fingerprint)
            self.assertFalse(first.atomic_snapshot)
            self.write_test("self.assertEqual(3 + 3, 6)")
            changed = self.inspect(record)
            self.assertIn("VALIDATION_INPUT_CHANGED", changed.reasons)
            self.assertNotEqual(changed.input_fingerprint, first.input_fingerprint)
            other = self.store.publish_raw(self.run["id"], b"new requirements")
            with self.db.transaction() as tx:
                self.artifacts.register(tx, other, kind="requirements", created_at="2026-12-07T00:00:00Z")
                tx.commit()
            revised = self.reader.inspect(self.identity, record["id"], requirements_ref=other.reference)
            self.assertIn("VALIDATION_REQUIREMENTS_CHANGED", revised.reasons)
            capture = ManifestCollector.capture

            def concurrent_change(collector):
                manifest = capture(collector)
                self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
                    idempotency_key="pause-during-applicability", action="pause"))
                return manifest

            with patch.object(ManifestCollector, "capture", concurrent_change):
                changed_state = self.inspect(record)
            self.assertIn("VALIDATION_STATE_CHANGED_DURING_OBSERVATION", changed_state.reasons)
        self.assertEqual(self.validation_rows("validation_records"), [record])

    async def test_failed_report_is_observed_failure_without_claiming_current_coverage(self):
        self.write_test("self.fail('intentional test failure')")
        record = await self.execute_validation()
        result = self.inspect(record)
        self.assertEqual(result.test_outcome, "failed")
        self.assertEqual(result.current_status, "inconclusive")
        self.assertIn("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT", result.reasons)
        self.assertEqual(self.validation_rows("validation_records"), [record])

    async def test_skipped_case_is_not_a_passed_test_outcome(self):
        self.write_test("self.skipTest('not executed')")
        record = await self.execute_validation()
        result = self.inspect(record)
        self.assertEqual((result.test_outcome, result.current_status), ("inconclusive", "inconclusive"))
        self.assertIn("VALIDATION_CASES_NOT_PASSED", result.reasons)

    async def test_malformed_report_and_missing_registered_bytes_never_pass(self):
        collect = self.validation.collect_after

        def malformed(doc, result):
            (self.repo / self.original_request()["report"]["path"]).write_bytes(b"success\n")
            return collect(doc, result)

        with patch.object(self.validation, "collect_after", malformed):
            record = await self.execute_validation()
        result = self.inspect(record)
        self.assertEqual((result.test_outcome, result.current_status), ("inconclusive", "inconclusive"))
        self.assertIn("VALIDATION_REPORT_UNVERIFIED", result.reasons)
        original_read = self.store.read_internal
        report_id = loads(record["documents"])["report"]["reference"]["artifact_id"]

        def missing(reference, *, run_id):
            if reference.artifact_id == report_id:
                raise ArtifactError("Original report unavailable")
            return original_read(reference, run_id=run_id)

        with patch.object(self.store, "read_internal", missing), self.assertRaises(ArtifactError):
            self.inspect(record)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.validation_rows("validation_records"), [record])

    async def test_pending_explicit_rerun_supersedes_old_record_without_rewriting_it(self):
        original = await self.execute_validation()
        prepared = self.prepare_validation(self.validation_request(supersedes_id=original["id"]), call_id="rerun")
        self.gateway.plan(prepared)
        old = self.inspect(original)
        self.assertIn("VALIDATION_SUPERSEDED", old.reasons)
        self.assertIn("VALIDATION_RERUN_PENDING", old.reasons)
        self.assertNotIn("VALIDATION_RERUN_AMBIGUOUS", old.reasons)
        self.assertEqual(self.validation_rows("validation_records"), [original])


if __name__ == "__main__":
    unittest.main()
