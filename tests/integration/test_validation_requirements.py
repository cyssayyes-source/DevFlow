"""Required scopes use original SQLite, approved process and current collectors."""

import asyncio
from dataclasses import asdict, replace
import os
import unittest
from unittest.mock import patch

from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactError
from devflow.application.runs.control import PauseCommand
from devflow.runtime.validation_applicability import ValidationApplicabilityService
from devflow.runtime.validation_requirements import ValidationRequirementsService
from tests.integration.test_process_validation import ValidationProcessFixture


@unittest.skipUnless(os.name == "nt", "Real Windows process and validation journal")
class ValidationRequirementsTests(ValidationProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_validation_process()
        self.applicability = ValidationApplicabilityService(self.scheduler, self.store)
        self.reader = ValidationRequirementsService(self.applicability)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def inspect(self, *scopes, requirements_ref=None):
        return self.reader.inspect(self.identity, requirements_ref=requirements_ref or self.source.reference,
                                   scopes=scopes or (self.validation_request(),))

    async def execute_validation(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        await self.gateway.execute(prepared)
        return self.validation_rows("validation_records")[0]

    async def test_no_execution_then_original_planned_call_stays_unresolved(self):
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("Queries cannot execute")):
            none = self.inspect()
            self.assertEqual(none.current_status, "not_run")
            self.assertEqual(none.unresolved_scope_ids, ("unit-tests",))
            self.assertFalse(none.atomic_snapshot)
            prepared = self.prepare_validation()
            self.gateway.plan(prepared)
            before = self.validation_rows("validation_requests")
            pending = self.inspect()
            self.assertEqual(pending.current_status, "inconclusive")
            self.assertEqual(pending.scopes[0].pending_call_ids, ("validation",))
            self.assertIn("VALIDATION_EXECUTION_PENDING", pending.scopes[0].reasons)
            self.assertEqual(self.validation_rows("validation_requests"), before)
            self.assertEqual(self.validation_rows("validation_records"), [])

    async def test_actual_completed_scope_keeps_uncertainty_and_missing_required_scope(self):
        record = await self.execute_validation()
        request = self.validation_request()
        missing = replace(request, selection=replace(request.selection, scope_id="integration-tests"))
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No rerun from query")):
            result = self.inspect(request, missing)
            by_scope = {scope.scope_id: scope for scope in result.scopes}
            self.assertEqual(result.current_status, "inconclusive")
            self.assertEqual(by_scope["integration-tests"].current_status, "not_run")
            observed = by_scope["unit-tests"]
            self.assertEqual(observed.observation.test_outcome, "passed")
            self.assertEqual(observed.observation.result_ref.artifact_id, record["result_ref"])
            self.assertIn("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT", observed.reasons)
            self.assertEqual(set(result.unresolved_scope_ids), {"integration-tests", "unit-tests"})
            mismatch = self.inspect(replace(request, pattern="other*.py"))
            self.assertIn("VALIDATION_REQUIRED_SPECIFICATION_MISMATCH", mismatch.scopes[0].reasons)
            self.assertEqual(mismatch.scopes[0].observation.validation_id, record["id"])
            self.assertNotEqual(mismatch.selection_digest, self.inspect(request).selection_digest)
        self.assertEqual(self.validation_rows("validation_records"), [record])

    async def test_pending_explicit_rerun_does_not_choose_superseded_history(self):
        record = await self.execute_validation()
        prepared = self.prepare_validation(self.validation_request(supersedes_id=record["id"]), call_id="rerun")
        self.gateway.plan(prepared)
        with patch.object(self.applicability, "inspect", side_effect=AssertionError("Old head cannot be selected")):
            result = self.inspect()
        self.assertEqual(result.current_status, "inconclusive")
        self.assertEqual(result.scopes[0].validation_ids, (record["id"],))
        self.assertEqual(result.scopes[0].pending_call_ids, ("rerun",))
        self.assertIn("VALIDATION_RERUN_PENDING", result.scopes[0].reasons)
        self.assertEqual(self.validation_rows("validation_records"), [record])

    async def test_whole_query_rechecks_state_after_individual_observation_returns(self):
        record = await self.execute_validation()
        inspect = self.applicability.inspect

        def pause_after_observation(*args, **kwargs):
            original = inspect(*args, **kwargs)
            self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
                idempotency_key="pause-after-scope-query", action="pause"))
            return original

        with patch.object(self.applicability, "inspect", pause_after_observation):
            result = self.inspect()
        self.assertEqual(result.current_status, "inconclusive")
        self.assertIn("VALIDATION_STATE_CHANGED_DURING_ASSESSMENT", result.reasons)
        self.assertIn("VALIDATION_STATE_CHANGED_DURING_ASSESSMENT", result.scopes[0].reasons)
        self.assertNotIn("VALIDATION_STATE_CHANGED_DURING_OBSERVATION", result.scopes[0].observation.reasons)
        self.assertEqual(self.validation_rows("validation_records"), [record])

    async def test_foreign_caller_ref_refuses_but_missing_original_request_faults(self):
        unregistered = self.store.publish_raw(self.run["id"], b"not registered").reference
        with self.assertRaises(AdmissionDenied):
            self.inspect(self.validation_request(requirements_ref=asdict(unregistered)), requirements_ref=unregistered)
        self.assertEqual(self.health.snapshot().status, "healthy")
        prepared = self.prepare_validation()
        self.gateway.plan(prepared)
        original = self.validation_rows("validation_requests")[0]
        read = self.store.read_internal

        def missing(reference, *, run_id):
            if reference.artifact_id == original["request_ref"]:
                raise ArtifactError("Original request missing")
            return read(reference, run_id=run_id)

        with patch.object(self.store, "read_internal", missing), self.assertRaises(ArtifactError):
            self.inspect()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.validation_rows("validation_requests"), [original])


if __name__ == "__main__":
    unittest.main()
