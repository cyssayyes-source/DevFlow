from __future__ import annotations

import asyncio
from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import threading
import unittest

from devflow.infrastructure.artifacts.store import LocalArtifactStore
from devflow.infrastructure.credentials.resolver import TrustedCredentialResolver
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.application.common.artifacts import ArtifactAccessDenied
from devflow.application.common.credentials import CredentialBindingRejected, ProviderBinding
from devflow.application.models.ports import ModelBinding
from tests.models.provider_fixtures import profile


class RegistryFixture:
    def __init__(self):
        self.records = {}

    def get_artifact(self, artifact_id):
        return self.records.get(artifact_id)

    async def register(self, record):
        self.records[record.reference.artifact_id] = record


class RuntimeBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_artifact_store_roundtrip_requires_runtime_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = RegistryFixture()
            store = LocalArtifactStore(Path(directory), registry)
            bridge = RunModelArtifacts("run_one", reader=store, writer=store, register=registry.register)
            content = b"\x00\xffraw-protocol-bytes"
            ref = await bridge.write(content, classification="restricted_raw")
            self.assertEqual(await bridge.read(ref), content)
            self.assertEqual(registry.records[ref["artifact_id"]].run_id, "run_one")
            other = RunModelArtifacts("run_two", reader=store, writer=store, register=registry.register)
            with self.assertRaises(ArtifactAccessDenied):
                await other.read(ref)
            with self.assertRaises(ArtifactAccessDenied):
                await bridge.write(content, classification="redacted_projection")
            projection = store.publish_projection("run_one", b"display", source_artifact_id=ref["artifact_id"], projection_rule_version=1)
            await registry.register(projection)
            with self.assertRaises(ArtifactAccessDenied):
                await bridge.read(asdict(projection.reference))

    async def test_registration_failure_does_not_return_a_readable_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = RegistryFixture()
            store = LocalArtifactStore(Path(directory), registry)

            async def fail(record):
                raise OSError("registration transaction failed")

            bridge = RunModelArtifacts("run_one", reader=store, writer=store, register=fail)
            with self.assertRaises(OSError):
                await bridge.write(b"evidence", classification="restricted_raw")
            self.assertEqual(registry.records, {})

            async def uncommitted(record):
                pass

            bridge = RunModelArtifacts("run_one", reader=store, writer=store, register=uncommitted)
            with self.assertRaises(ArtifactAccessDenied):
                await bridge.write(b"evidence", classification="restricted_raw")

    async def test_cancel_during_file_write_joins_publication_and_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = RegistryFixture()
            store = LocalArtifactStore(Path(directory), registry)
            entered, release = asyncio.Event(), threading.Event()
            loop = asyncio.get_running_loop()

            class Writer:
                def publish_raw(self, run_id, content):
                    loop.call_soon_threadsafe(entered.set)
                    if not release.wait(5):
                        raise RuntimeError("test barrier timed out")
                    return store.publish_raw(run_id, content)

            bridge = RunModelArtifacts("run_one", reader=store, writer=Writer(), register=registry.register)
            task = asyncio.create_task(bridge.write(b"evidence", classification="restricted_raw"))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(len(registry.records), 1)
            record = next(iter(registry.records.values()))
            self.assertEqual(store.read_internal(record.reference, run_id="run_one"), b"evidence")

    async def test_cancel_during_registration_joins_callback(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = RegistryFixture()
            store = LocalArtifactStore(Path(directory), registry)
            entered, release = asyncio.Event(), asyncio.Event()

            async def register(record):
                entered.set()
                await release.wait()
                await registry.register(record)

            bridge = RunModelArtifacts("run_one", reader=store, writer=store, register=register)
            task = asyncio.create_task(bridge.write(b"evidence", classification="restricted_raw"))
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(len(registry.records), 1)

    async def test_trusted_configuration_is_exact_and_revocation_checked_each_time(self):
        calls = []

        def read(reference):
            calls.append(reference)
            return "fixture-secret"

        trusted = ProviderBinding("config_one", 1, "openai", "openai.responses.v1", "https://provider.test/v1", "credential_fixture")
        model = ModelBinding(trusted.endpoint, trusted.credential_ref, profile("openai"))
        resolver = TrustedCredentialResolver([trusted], secret_reader=read)
        bridge = BoundModelCredentials(trusted, model, resolver)
        self.assertEqual(await bridge.resolve(model), "fixture-secret")
        for changed in (replace(model, endpoint="https://other.test/v1"), replace(model, credential_ref="different"), replace(model, profile={**model.profile, "model_id": "other-model"}), replace(model, thinking=True)):
            with self.assertRaises(CredentialBindingRejected):
                await bridge.resolve(changed)
        self.assertEqual(calls, ["credential_fixture"])
        resolver.revoke("config_one", expected_version=1)
        with self.assertRaises(CredentialBindingRejected):
            await bridge.resolve(model)
        self.assertEqual(calls, ["credential_fixture"])

    async def test_mismatched_trusted_config_version_is_rejected_at_composition(self):
        trusted = ProviderBinding("config_one", 2, "deepseek", "deepseek.chat-completions.v1", "https://provider.test/v1", "credential_fixture")
        model = ModelBinding(trusted.endpoint, trusted.credential_ref, profile("deepseek"))
        resolver = TrustedCredentialResolver([trusted], secret_reader=lambda _: "fixture-secret")
        with self.assertRaises(CredentialBindingRejected):
            BoundModelCredentials(trusted, model, resolver)

    async def test_credential_reader_cannot_outlive_cancelled_caller(self):
        entered, release = asyncio.Event(), threading.Event()
        loop = asyncio.get_running_loop()

        def read(reference):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(5):
                raise RuntimeError("test barrier timed out")
            return "fixture-secret"

        trusted = ProviderBinding("config_one", 1, "openai", "openai.responses.v1", "https://provider.test/v1", "credential_fixture")
        model = ModelBinding(trusted.endpoint, trusted.credential_ref, profile("openai"))
        bridge = BoundModelCredentials(trusted, model, TrustedCredentialResolver([trusted], secret_reader=read))
        task = asyncio.create_task(bridge.resolve(model))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
