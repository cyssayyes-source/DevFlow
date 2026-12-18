"""Real native intent/receipt bindings never persist or reinstall a secret."""

from hashlib import sha256
import os
import unittest
from unittest.mock import patch

from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.context.meter import ByteEstimatePolicy
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import CredentialBindingRejected, CredentialUnavailable, ProviderBinding, SecretValue
from devflow.application.models.ports import ModelBinding
from devflow.application.common.errors import StorageError
from devflow.runtime.run_credentials import RunCredentialStore
from devflow.runtime.scheduler import RunScheduler
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_run_creation_intents


@unittest.skipUnless(os.name == "nt", "Uses real registered backend and SQLite")
class RunCredentialTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = test_run_creation_intents.CreationIntentTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        await self.f.asyncSetUp()
        self.scheduler = RunScheduler(self.f.f.db, self.f.health, self.f.lease,
            worker_id=self.f.owner.worker_id, owner=self.f.owner)
        self.store = RunCredentialStore(self.scheduler, self.f.intents,
            configurations=SqliteProviderConfigurations(self.scheduler.database))
        self.intent = self.f.prepare()
        self.marker = "only-in-memory-marker-91b73"
        self.secret = SecretValue(self.marker)

    def install(self, store=None, **overrides):
        values = dict(digest=self.intent.sha256, confirmation_scope="native_document",
                      confirmation_id="native_confirmation", secret=self.secret)
        values.update(overrides)
        return (store or self.store).install(self.intent.id, **values)

    def spec(self, run_id):
        profile = self.f.fixture.profile.document()
        return FrozenModelDispatchSpec.create(run_id=run_id,
            provider_binding=ProviderBinding(**profile["provider_binding"]),
            model_binding=ModelBinding(**profile["model_binding"]), role="planner",
            tool_catalog=profile["tool_catalog"], tool_exposure_ref=profile["tool_catalog"]["manifest_ref"],
            max_output_tokens=profile["max_output_tokens"], timeout_seconds=profile["timeout_seconds"],
            streaming=profile["streaming"], capacity=CapacityPolicy(**profile["capacity"]),
            estimate_policy=ByteEstimatePolicy(**profile["estimate_policy"]))

    async def resolve(self, spec):
        credentials = self.store.credentials(spec)
        return await credentials.resolve(ModelBinding(**spec.document()["model_binding"]))

    async def test_confirmed_install_is_once_and_lost_memory_never_reinstalls(self):
        with self.assertRaisesRegex(AdmissionDenied, "RUN_NATIVE_CONFIRMATION_REQUIRED"):
            self.install()
        run = self.f.confirm(self.intent)
        before = self.facts()
        self.assertEqual(self.install(), run["id"])
        self.assertEqual(self.store.state(run["id"]), "installed")
        self.assertEqual(await self.resolve(self.spec(run["id"])), self.marker)
        self.assertNotEqual(before, self.facts())
        for content in (str(self.facts()), repr(self.store._entries), repr(self.secret)):
            self.assertNotIn(self.marker, content)
            self.assertNotIn(sha256(self.marker.encode()).hexdigest(), content)
        for artifact in (self.f.f.root / "artifacts").rglob("*"):
            if artifact.is_file():
                self.assertNotIn(self.marker.encode(), artifact.read_bytes())
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_ALREADY_INSTALLED"):
            self.install(secret=SecretValue("replacement"))
        rebuilt = RunCredentialStore(self.scheduler, self.f.intents,
            configurations=SqliteProviderConfigurations(self.scheduler.database))
        self.assertEqual(rebuilt.state(run["id"]), "unavailable")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_ALREADY_INSTALLED"):
            self.install(rebuilt)
        self.assertEqual(self.f.resolve(self.intent).run, run)
        self.assertEqual(before, self.facts())
        self.f.assert_no_execution()

    def facts(self):
        return self.f.facts()

    async def test_native_scope_confirmation_and_value_bounds_precede_install(self):
        run = self.f.confirm(self.intent)
        before = self.facts()
        for changed, code in (
            ({"confirmation_scope": "other"}, "RUN_CREATION_INTENT_MISMATCH"),
            ({"digest": "0" * 64}, "RUN_CREATION_INTENT_MISMATCH"),
            ({"confirmation_id": "other"}, "RUN_CREATION_CONFIRMATION_MISMATCH"),
            ({"secret": SecretValue("x" * 4097)}, "RUN_CREDENTIAL_VALUE_INVALID"),
            ({"secret": self.marker}, "RUN_CREDENTIAL_VALUE_INVALID"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(AdmissionDenied, code):
                self.install(**changed)
            self.assertEqual(before, self.facts())
            self.assertEqual(self.store.state(run["id"]), "absent")

    async def test_shared_reference_does_not_share_secrets_between_confirmed_runs(self):
        first = self.f.confirm(self.intent)
        self.install()
        other_intent = self.f.intents.prepare("other_session", self.f.f.request,
            idempotency_key="second", confirmation_scope="other_document")
        second = self.f.intents.confirm(other_intent.id, digest=other_intent.sha256,
            confirmation_scope="other_document", confirmation_id="other_confirmation")
        self.store.install(other_intent.id, digest=other_intent.sha256,
            confirmation_scope="other_document", confirmation_id="other_confirmation",
            secret=SecretValue("second-run-secret"))
        self.assertEqual(await self.resolve(self.spec(first["id"])), self.marker)
        self.assertEqual(await self.resolve(self.spec(second["id"])), "second-run-secret")
        self.store.release(first["id"])
        with self.assertRaises(CredentialUnavailable):
            await self.resolve(self.spec(first["id"]))
        self.assertEqual(await self.resolve(self.spec(second["id"])), "second-run-secret")

    async def test_dispatch_cannot_substitute_run_endpoint_model_or_policy(self):
        run = self.f.confirm(self.intent)
        self.install()
        original = self.spec(run["id"])
        for field, mutation in (
            ("run_id", "foreign_run"), ("timeout_seconds", 11), ("streaming", True),
        ):
            value = original.document()
            value[field] = mutation
            with self.subTest(field=field), self.assertRaises((CredentialUnavailable, AdmissionDenied)):
                await self.resolve(FrozenModelDispatchSpec(canonical_bytes(value)))
        value = original.document()
        value["provider_binding"]["endpoint"] = "https://other.example/v1"
        value["model_binding"]["endpoint"] = "https://other.example/v1"
        with self.assertRaises(CredentialBindingRejected):
            await self.resolve(FrozenModelDispatchSpec(canonical_bytes(value)))
        value = original.document()
        value["model_binding"]["profile"]["model_id"] = "other_model"
        value["estimate_policy"]["profile_sha256"] = sha256(canonical_bytes(value["model_binding"]["profile"])).hexdigest()
        with self.assertRaises(CredentialUnavailable):
            await self.resolve(FrozenModelDispatchSpec(canonical_bytes(value)))
        self.assertEqual(await self.resolve(original), self.marker)

    async def test_current_binding_is_rechecked_after_read_and_block_is_permanent(self):
        run = self.f.confirm(self.intent)
        self.install()
        original = self.store._read
        def revoke_after_read(*args):
            result = original(*args)
            self.f.f.configurations.revoke("provider", expected_version=1)
            return result
        with patch.object(self.store, "_read", side_effect=revoke_after_read):
            with self.assertRaises(CredentialBindingRejected):
                await self.resolve(self.spec(run["id"]))
        self.store.block()
        self.assertEqual(self.store.state(run["id"]), "blocked")
        self.assertIn(run["id"], self.store._entries)
        self.store.release_all()
        self.assertEqual(self.store.state(run["id"]), "unavailable")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_STORE_CLOSED"):
            self.install()

    async def test_committed_native_receipt_survives_failed_credential_commit(self):
        run = self.f.confirm(self.intent)
        before = self.facts()
        original = SqliteUnitOfWork.commit
        def fail(tx):
            if tx.execute("SELECT 1 FROM command_receipts WHERE scope=?", ("run_credential:" + run["id"],)).fetchone():
                raise StorageError("Injected after non-secret receipt staged")
            return original(tx)
        with patch.object(SqliteUnitOfWork, "commit", new=fail):
            with self.assertRaises(StorageError):
                self.install()
        self.assertEqual(self.store._entries, {})
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(self.f.resolve(self.intent).run, run)
        self.assertEqual(self.facts(), before)
        self.f.assert_no_execution()

    async def test_corrupt_receipt_faults_shared_health_before_secret_read(self):
        run = self.f.confirm(self.intent)
        self.install()
        with self.f.f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=?", ("run_credential:" + run["id"],))
            tx.commit()
        with self.assertRaises(CredentialUnavailable):
            await self.resolve(self.spec(run["id"]))
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.store._closed)

    async def test_install_after_original_schedule_is_refused(self):
        run = self.f.confirm(self.intent)
        self.scheduler.schedule(run["id"])
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_CREDENTIAL_ALREADY_STARTED"):
            self.install()
        self.assertEqual(before, self.facts())
        self.assertEqual(self.store.state(run["id"]), "absent")

    def corrupt_current_configuration(self):
        with self.f.f.db.transaction() as tx:
            tx.execute("INSERT INTO provider_configurations SELECT config_id,2,provider_id,api_profile,"
                "'file://invalid',credential_ref,purpose,trusted_local_development,created_at "
                "FROM provider_configurations WHERE config_id='provider' AND config_version=1")
            tx.execute("UPDATE provider_configuration_heads SET config_version=2 WHERE config_id='provider'")
            tx.commit()

    async def test_malformed_persistent_configuration_faults_before_install(self):
        run = self.f.confirm(self.intent)
        self.corrupt_current_configuration()
        with self.assertRaisesRegex(StorageError, "RUN_CREDENTIAL_CONFIGURATION_CORRUPT"):
            self.install()
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertEqual(self.store.state(run["id"]), "absent")

    async def test_malformed_persistent_configuration_faults_before_secret_read(self):
        run = self.f.confirm(self.intent)
        self.install()
        self.corrupt_current_configuration()
        with patch.object(self.store, "_read", side_effect=AssertionError("No secret read")):
            with self.assertRaisesRegex(StorageError, "RUN_CREDENTIAL_CONFIGURATION_CORRUPT"):
                await self.resolve(self.spec(run["id"]))
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.store._closed)

    async def test_malformed_persistent_configuration_faults_after_secret_read(self):
        run = self.f.confirm(self.intent)
        self.install()
        original = self.store._read
        def corrupt_after_read(*args):
            result = original(*args)
            self.corrupt_current_configuration()
            return result
        with patch.object(self.store, "_read", side_effect=corrupt_after_read):
            with self.assertRaisesRegex(StorageError, "RUN_CREDENTIAL_CONFIGURATION_CORRUPT"):
                await self.resolve(self.spec(run["id"]))
        self.assertEqual(self.f.health.snapshot().status, "storage_fault")
        self.assertTrue(self.store._closed)


if __name__ == "__main__":
    unittest.main()
