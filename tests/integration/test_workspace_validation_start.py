"""The original Owner freezes selection immediately before its original scheduler."""

import os
import unittest
from unittest.mock import patch

from devflow.application.common.errors import AdmissionDenied
from tests.integration import test_execution_owner as owner_support
from tests.runtime.test_workspace_validation import example_scope


@unittest.skipUnless(os.name == "nt", "Uses ExecutionOwnerTests' real Windows process and workspace")
class WorkspaceValidationStartTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        f = self.fixture = owner_support.ExecutionOwnerTests("test_construction_never_starts_queued_work_and_empty_cleanup_changes_no_facts")
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        await f.asyncSetUp()

    async def test_original_schedule_observes_frozen_policy_and_duplicate_start_reuses_it(self):
        f = self.fixture
        owner = f.build()
        owner.validation_policies.configure(f.run["workspace_id"], (example_scope(),), expected_version=None,
                                            idempotency_key="owner_validation_policy")
        schedule, observations = f.scheduler.schedule, []

        def require_frozen(run_id):
            frozen = owner.validation_policies.frozen(run_id)
            self.assertEqual(frozen.policy_version, 1)
            self.assertEqual(f.runs.get(run_id)["status"], "queued")
            observations.append(frozen)
            return schedule(run_id)

        with patch.object(f.scheduler, "schedule", require_frozen):
            driver = owner.start(f.run["id"])
            self.assertIs(owner.start(f.run["id"]), driver)
        self.assertEqual(len(observations), 1)
        self.assertEqual(owner.validation_policies.frozen(f.run["id"]), observations[0])

    async def test_freeze_refusal_does_not_schedule_or_dispatch(self):
        f = self.fixture
        owner = f.build()
        with patch.object(owner.validation_policies, "freeze_run", side_effect=AdmissionDenied("VALIDATION_POLICY_FREEZE_BASIS_CHANGED")), \
                patch.object(f.scheduler, "schedule", side_effect=AssertionError("No scheduling before freeze")):
            with self.assertRaisesRegex(AdmissionDenied, "FREEZE_BASIS_CHANGED"):
                owner.start(f.run["id"])
        f.assert_unstarted()
