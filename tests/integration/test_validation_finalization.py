"""Actual graph completion and atomic validation acceptance integration.

Synthetic passed observations exercise business policy, not machine validation.
"""

from dataclasses import asdict
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.workspace_validation import WorkspaceValidationPolicies
from tests.integration.test_run_finalization import FinalizationTests
from tests.runtime.test_workspace_validation import example_scope, synthetic_assessment


class RequiredValidationFinalizationTests(IsolatedAsyncioTestCase):
    _fixture_setup = FinalizationTests.setUp
    asyncSetUp = FinalizationTests.asyncSetUp
    driver = FinalizationTests.driver
    segment = FinalizationTests.segment
    ready = FinalizationTests.ready
    finish = FinalizationTests.finish
    assert_active = FinalizationTests.assert_active

    def setUp(self):
        schedule = RunScheduler.schedule

        def freeze_before_schedule(scheduler, run_id):
            policies = WorkspaceValidationPolicies(scheduler, self.fixture.store)
            with scheduler.database.snapshot() as db:
                workspace_id = db.execute("SELECT workspace_id FROM runs WHERE id=?", (run_id,)).fetchone()[0]
            policies.configure(workspace_id, (example_scope(),), expected_version=None,
                               idempotency_key="validation_finalization_policy")
            self.frozen = policies.freeze_run(run_id)
            return schedule(scheduler, run_id)

        with patch.object(RunScheduler, "schedule", freeze_before_schedule):
            self._fixture_setup()

    async def test_required_missing_failed_and_uncertain_evidence_keep_original_run_and_claim(self):
        await self.ready()
        f = self.fixture
        with self.assertRaisesRegex(AdmissionDenied, "COMPLETION_VALIDATION_NOT_RUN"):
            await self.finish()
        self.assert_active()
        for status in ("failed", "inconclusive"):
            with self.subTest(status=status), patch.object(self.finalizer.validation.requirements, "inspect",
                    return_value=synthetic_assessment(f.identity, self.frozen, status)):
                with self.assertRaisesRegex(AdmissionDenied, "COMPLETION_VALIDATION_" + status.upper()):
                    await self.finish()
                self.assert_active()

    async def test_accepted_policy_assessment_is_saved_with_terminal_receipt_and_replay_does_not_collect(self):
        await self.ready()
        f = self.fixture
        assessment = synthetic_assessment(f.identity, self.frozen, "passed")
        def observe_with_event_cursor_advance(*args, **kwargs):
            with f.db.transaction() as tx:
                tx.execute("UPDATE runs SET last_event_seq=last_event_seq+1 WHERE id=?", (f.identity.run_id,))
                tx.commit()
            return assessment

        with patch.object(self.finalizer.validation.requirements, "inspect", side_effect=observe_with_event_cursor_advance):
            result = await self.finish()
        with f.db.snapshot() as db:
            run = db.execute("SELECT status,validation_status FROM runs WHERE id=?", (f.identity.run_id,)).fetchone()
            saved = db.execute("SELECT * FROM run_validation_assessments WHERE run_id=?", (f.identity.run_id,)).fetchone()
            event = db.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'",
                               (f.identity.run_id,)).fetchone()
            self.assertEqual(tuple(run), ("succeeded", "passed"))
            self.assertEqual((saved["validation_status"], saved["policy_hash"]), ("passed", self.frozen.policy_sha256))
            self.assertEqual(loads(event[0])["validation_status"], "passed")
        artifact = self.finalizer.registry.get_artifact(saved["assessment_ref"])
        self.assertIsNotNone(artifact)
        document = loads(f.store.read_internal(artifact.reference, run_id=f.identity.run_id))
        self.assertEqual(document["assessment"]["selection_digest"], assessment.selection_digest)
        self.assertEqual(document["frozen"]["requirements_ref"], asdict(self.frozen.requirements_ref))
        with patch.object(self.finalizer.validation, "observe_completion", side_effect=AssertionError("must use receipt")):
            self.assertEqual(await self.finish(), result)

    async def test_policy_source_change_after_observation_blocks_terminal_commit(self):
        await self.ready()
        f = self.fixture
        publish = f.store.publish_projection

        def publish_after_change(*args, **kwargs):
            with f.db.transaction() as tx:
                tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (f.identity.run_id,))
                tx.commit()
            return publish(*args, **kwargs)

        with patch.object(self.finalizer.validation.requirements, "inspect",
                return_value=synthetic_assessment(f.identity, self.frozen, "passed")), \
                patch.object(f.store, "publish_projection", side_effect=publish_after_change):
            with self.assertRaisesRegex(AdmissionDenied, "BASIS_CHANGED"):
                await self.finish()
        self.assert_active()


# The original finalization suite is run separately against no-policy Runs.
del FinalizationTests
