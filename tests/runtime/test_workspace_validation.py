"""Trusted policy/freeze tests; synthetic assessments are not machine evidence."""

import asyncio
from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import shutil
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from devflow.runtime.finalization import RunFinalizer
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict
from devflow.tools.validation_facts import EnvironmentSelection, ManifestSelection
from devflow.runtime.validation_requirements import ValidationAssessment, ValidationScopeAssessment
from devflow.runtime.workspace_validation import (
    UnittestScope, WorkspaceValidationPolicies, _decode, policy_document,
)
from tests.runtime.support import RuntimeFixture
from tests.support.sqlite import clear_schema_image_cache


def example_scope(scope_id="unit"):
    return UnittestScope.module("tests.test_example", executable=str(Path("python.exe").absolute()),
        selection=ManifestSelection(scope_id, (".",), excluded_roots=("reports",)),
        environment=EnvironmentSelection(), report_directory="reports")


def synthetic_assessment(identity, frozen, status):
    scope = ValidationScopeAssessment("unit", "a" * 64, status, (), None, (), ())
    return ValidationAssessment(identity, frozen.requirements_ref, "b" * 64, status, (scope,),
        ("unit",) if status in {"not_run", "inconclusive"} else (), (), "2026-12-07T00:00:00Z", "2026-12-07T00:00:01Z")


class WorkspaceValidationEncodingTests(unittest.TestCase):
    def test_module_and_directory_selection_use_original_discovery_parameters(self):
        scope = example_scope()
        self.assertEqual((scope.start_directory, scope.pattern, scope.top_level_directory),
                         ("tests", "test_example.py", "."))
        directory = replace(scope, start_directory="tests/integration", pattern="test*.py")
        content = policy_document((directory,))
        self.assertEqual(_decode(content.decode(), sha256(content).hexdigest()), (directory,))
        for module in ("tests.*", "../tests", "tests..other", "tests.test_example:call", "tests/test_example"):
            with self.subTest(module=module), self.assertRaises(ValueError):
                UnittestScope.module(module)

    def test_complete_scope_selection_is_canonical_bounded_and_immutable(self):
        first, second = example_scope(), example_scope("integration")
        self.assertEqual(policy_document((first, second)), policy_document((second, first)))
        for scopes in ((first, first), (first,) * 17, [first]):
            with self.subTest(scopes=scopes), self.assertRaises(AdmissionDenied):
                policy_document(scopes)
        for changes in ({"executable": "python.exe"}, {"timeout_seconds": True},
                        {"report_directory": "."}, {"start_directory": "../outside"},
                        {"selection": replace(first.selection, roots=("src",), excluded_roots=())},
                        {"start_directory": "reports"}, {"timeout_seconds": 61},
                        {"max_output_bytes": 1048577}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                policy_document((replace(first, **changes),))
        self.assertNotEqual(policy_document(()), policy_document((first,)))


class WorkspaceValidationPolicyTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.policies = WorkspaceValidationPolicies(self.scheduler, self.store)
        self.scope = example_scope()

    def configure(self, scopes=None, version=None, key="configure_validation"):
        return self.policies.configure("one", (self.scope,) if scopes is None else scopes,
            expected_version=version, idempotency_key=key)

    def test_exact_version_and_original_receipt_preserve_policy_history(self):
        original = self.configure()
        disabled = self.configure((), version=1, key="disable_validation")
        self.assertEqual(disabled.version, 2)
        self.assertEqual(disabled.scopes, ())
        self.assertEqual(self.configure(), original)
        self.assertEqual(self.policies.current("one"), disabled)
        with self.assertRaisesRegex(AdmissionDenied, "VERSION_CONFLICT"):
            self.configure(version=1, key="stale_version")
        with self.assertRaises(IdempotencyConflict):
            self.configure(())
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_validation_policies").fetchone()[0], 2)

    def test_frozen_run_keeps_original_requirements_and_selection_after_reconfiguration(self):
        policy = self.configure()
        run = self.new_run()
        frozen = self.policies.freeze_run(run["id"])
        self.assertEqual((frozen.policy_version, frozen.policy_sha256), (policy.version, policy.sha256))
        requests = frozen.requests()
        self.assertEqual((requests[0].start_directory, requests[0].pattern), ("tests", "test_example.py"))
        original_requirements = self.store.read_internal(frozen.requirements_ref, run_id=run["id"])
        self.configure((), version=1, key="disable_validation")
        identity = self.scheduler.schedule(run["id"])
        self.assertEqual(self.policies.freeze_run(run["id"]), frozen)
        self.assertEqual(self.policies.frozen(run["id"]), frozen)
        self.assertEqual(self.store.read_internal(frozen.requirements_ref, run_id=run["id"]), original_requirements)
        observation = self.policies.observe_completion(identity)
        self.assertEqual(observation.status, "not_run")
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "COMPLETION_VALIDATION_NOT_RUN"):
            self.policies.recheck_completion(tx, observation)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_no_policy_freeze_is_explicit_and_cannot_be_replaced_by_later_configuration(self):
        run = self.new_run()
        frozen = self.policies.freeze_run(run["id"])
        self.assertEqual(frozen.requests(), ())
        self.configure()
        identity = self.scheduler.schedule(run["id"])
        self.assertEqual(self.policies.freeze_run(run["id"]), frozen)
        observation = self.policies.observe_completion(identity)
        self.assertEqual(observation.status, "not_run")
        with self.db.transaction() as tx:
            self.policies.recheck_completion(tx, observation)

    def test_configured_unfrozen_running_run_cannot_bypass_policy(self):
        self.configure()
        run = self.new_run()
        identity = self.scheduler.schedule(run["id"])
        with self.assertRaisesRegex(AdmissionDenied, "FREEZE_REQUIRES_NEW_RUN"):
            self.policies.freeze_run(run["id"])
        with self.assertRaisesRegex(AdmissionDenied, "POLICY_NOT_FROZEN"):
            self.policies.observe_completion(identity)

    def test_failed_and_uncertain_assessments_refuse_and_source_change_invalidates_pass(self):
        self.configure()
        run = self.new_run()
        frozen = self.policies.freeze_run(run["id"])
        identity = self.scheduler.schedule(run["id"])
        for status in ("failed", "inconclusive", "not_run", "passed"):
            with self.subTest(status=status):
                self.policies.requirements.inspect = Mock(return_value=synthetic_assessment(identity, frozen, status))
                observed = self.policies.observe_completion(identity)
                with self.db.transaction() as tx:
                    if status == "passed":
                        self.policies.recheck_completion(tx, observed)
                    else:
                        with self.assertRaisesRegex(AdmissionDenied, "COMPLETION_VALIDATION_" + status.upper()):
                            self.policies.recheck_completion(tx, observed)
        self.scheduler.set_pause(PauseCommand(run["id"], 0, "pause_validation", "pause"))
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "BASIS_CHANGED"):
            self.policies.recheck_completion(tx, observed)


class ValidationWorkerOwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_finalizer_joins_original_collection_and_never_returns_an_assessment(self):
        entered, release, completed = threading.Event(), threading.Event(), threading.Event()

        def collect(identity):
            entered.set()
            release.wait(5)
            completed.set()
            return object()

        finalizer = RunFinalizer.__new__(RunFinalizer)
        finalizer.validation = SimpleNamespace(observe_completion=collect)
        finalizer.database = SimpleNamespace(read_session=nullcontext, write_session=nullcontext)
        task = asyncio.create_task(finalizer._validation_observation(GraphIdentity("run", "thread", 1, "graph", 1)))
        self.addAsyncCleanup(self._cleanup, task, release)
        for _ in range(100):
            if entered.is_set():
                break
            await asyncio.sleep(0.01)
        self.assertTrue(entered.is_set())
        task.cancel()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(completed.is_set())

    @staticmethod
    async def _cleanup(task, release):
        release.set()
        try:
            await task
        except asyncio.CancelledError:
            pass


class ValidationPolicyUpgradeTests(RuntimeFixture, unittest.TestCase):
    def test_actual_previous_schema_run_keeps_no_policy_after_upgrade_and_later_configuration(self):
        bundled = Path(__file__).resolve().parents[2] / "backend" / "migrations"
        migration_temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2])
        self.addCleanup(migration_temp.cleanup)
        self.addCleanup(clear_schema_image_cache)
        clear_schema_image_cache()
        previous = Path(migration_temp.name)
        for migration in bundled.glob("*.sql"):
            if int(migration.name[:4]) <= 45:
                shutil.copyfile(migration, previous / migration.name)
        original = SqliteDatabase.__init__

        def construct(database, path, **options):
            return original(database, path, migrations_dir=previous, **options)

        with patch.object(SqliteDatabase, "__init__", construct):
            self.setup_runtime()
        run = self.new_run()
        self.db.migrations_dir = bundled
        latest_migration = max(int(path.name[:4]) for path in bundled.glob("*.sql"))
        self.assertEqual(self.db.initialize(), latest_migration)
        identity = self.scheduler.schedule(run["id"])
        policies = WorkspaceValidationPolicies(self.scheduler, self.store)
        frozen = policies.frozen(run["id"])
        self.assertIsNone(frozen.policy_version)
        self.assertEqual(frozen.scopes, ())
        policies.configure("one", (example_scope(),), expected_version=None, idempotency_key="require_future_tests")
        observation = policies.observe_completion(identity)
        self.assertEqual(observation.status, "not_run")
        with self.db.transaction() as tx:
            policies.recheck_completion(tx, observation)


if __name__ == "__main__":
    unittest.main()
