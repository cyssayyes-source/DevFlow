"""Persisted adapter selection and exact original transport ownership."""

import unittest
from unittest.mock import patch

import httpx

from devflow.agent.role_output import role_output_schema
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport, ProviderTransportError
from devflow.runtime.model_dispatch import GenericModelDispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from tests.models.provider_fixtures import Credentials, MemoryArtifacts
from tests.runtime import test_sources_v2


class LangChainDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = test_sources_v2.GenericSourceTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.setUp()

    def reserved_provider(self):
        f = self.f
        prepared = f.build()
        registered = f.register(prepared)
        credentials = Credentials()
        allocated = []
        def transport(spec):
            value = httpx.MockTransport(lambda request: self.fail("No physical request"))
            allocated.append(value)
            return value
        dispatch = GenericModelDispatch(f.sources, artifacts_factory=lambda spec: MemoryArtifacts(),
            credentials_factory=lambda spec: credentials, http_transport_factory=transport)
        async def checkpoint(identity, step):
            return None
        gateway = ModelGateway(f.db, f.scheduler, f.store, dispatch.factory,
            source_check=f.sources.source_check, checkpoint_check=checkpoint, tool_check=f.sources.tool_check,
            provider_check=dispatch.check, protocol=ModelProtocol.GENERIC_V2)
        step = gateway.register_step(f.identity, "adapter_selection", f.request(prepared, registered), role="actor",
            expected_output_schema=role_output_schema("actor"), basis=f.basis(prepared),
            input_token_bound=prepared.measurement.input_tokens, counter_version=prepared.measurement.counter_version)
        attempt = gateway._reserve(f.identity, step)
        provider = dispatch.factory(attempt)
        self.addAsyncCleanup(provider.aclose)
        self.assertEqual(credentials.bindings, [])
        self.assertEqual(len(allocated), 1)
        return dispatch, attempt, provider

    async def test_langchain_profile_binds_both_capture_transport_and_original_http(self):
        self.f.profile["adapter_version"] = ADAPTER_VERSION
        dispatch, attempt, provider = self.reserved_provider()
        transport = provider.transport
        self.assertIs(type(transport), LangChainTransport)
        self.assertIs(transport.supplied_http_transport, provider.http_transport)
        dispatch.check(attempt, provider)
        foreign = httpx.MockTransport(lambda request: self.fail("No physical request"))
        self.addAsyncCleanup(foreign.aclose)
        for owner, name, replacement in (
            (transport._capture, "inner", foreign),
            (transport, "_http_transport", foreign),
            (transport, "_streaming", not transport._streaming),
            (provider.provider, "_transport", OpenAISDKTransport()),
        ):
            with self.subTest(field=name), patch.object(owner, name, replacement):
                with self.assertRaisesRegex(AdmissionDenied, "MODEL_DISPATCH_PROVIDER_MISMATCH"):
                    dispatch.check(attempt, provider)
            dispatch.check(attempt, provider)
        with patch.object(provider.provider, "project_request", side_effect=AdmissionDenied("EXACT_PROJECTOR_USED")):
            with self.assertRaisesRegex(AdmissionDenied, "EXACT_PROJECTOR_USED"):
                dispatch.check(attempt, provider)

    async def test_old_profile_still_uses_sdk_when_langchain_is_unavailable(self):
        with patch("devflow.infrastructure.models.langchain_transport.require_langchain_versions",
                side_effect=AssertionError("Old profile must not load new adapter")):
            dispatch, attempt, provider = self.reserved_provider()
            self.assertIs(type(provider.transport), OpenAISDKTransport)
            dispatch.check(attempt, provider)

    async def test_new_profile_missing_package_refuses_before_registration_or_io(self):
        self.f.profile["adapter_version"] = ADAPTER_VERSION
        prepared = self.f.build()
        with patch("devflow.infrastructure.models.langchain_transport.version", return_value="unexpected"), \
                patch.object(httpx, "AsyncHTTPTransport", side_effect=AssertionError("No client allocation")):
            with self.assertRaisesRegex(ProviderTransportError, "MODEL_CAPABILITY_UNAVAILABLE"):
                self.f.register(prepared)
        with self.f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM generic_context_assemblies").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM model_steps").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)

    async def test_new_factory_checks_before_allocation_and_closes_original_once(self):
        self.f.profile["adapter_version"] = ADAPTER_VERSION
        await self.f.test_factory_validation_precedes_http_allocation_and_owned_failure_closes()

    async def test_new_factory_rebuild_cannot_substitute_another_owner_or_profile(self):
        self.f.profile["adapter_version"] = ADAPTER_VERSION
        await self.f.test_paired_factory_remeasures_original_provider_and_rejects_substitution()
