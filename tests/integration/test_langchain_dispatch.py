"""Profile-selected ChatModels use the original generic Gateway and checkpoint."""

from dataclasses import asdict, replace
from hashlib import sha256
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime import model_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from tests.models.test_generic_source_sdk import GenericSourceSDKChecks


class _DispatchMeter:
    def __init__(self, spec, provider, material):
        self.spec, self.provider, self.material = spec, provider, material

    def measure(self, bundle, exposure):
        return model_dispatch.measure_dispatch(self.spec, dict(bundle), self.material, provider=self.provider)


class _ObservedHttpTransport(httpx.AsyncBaseTransport):
    def __init__(self):
        self.requests = 0
        self.closes = 0

    async def handle_async_request(self, request):
        self.requests += 1
        raise AssertionError("A substituted dispatch cannot reach HTTP")

    async def aclose(self):
        self.closes += 1


class _LangChainFixture(GenericSourceSDKChecks):
    """Reuse the fixture methods without inheriting its discovered test cases."""

    def __init__(self, case, provider_id, streaming, *, adapter_version=ADAPTER_VERSION):
        self.case, self.provider_id = case, provider_id
        self.setUp()
        self.streaming = streaming
        self.profile = {**self.profile, "adapter_version": adapter_version}
        self.transport_type = LangChainTransport if adapter_version == ADAPTER_VERSION else OpenAISDKTransport
        self.model = replace(self.model, profile=self.profile)
        self.credentials = BoundModelCredentials(self.binding, self.model, self.resolver)
        self.estimate_policy = replace(self.estimate_policy,
            profile_sha256=sha256(canonical_bytes(self.profile)).hexdigest())
        self.measurements = []
        self.sent_provider = None
        measure = model_dispatch.measure_dispatch

        def measured(spec, bundle, material, **kwargs):
            result = measure(spec, bundle, material, **kwargs)
            if kwargs.get("provider") is not None:
                self.measurements.append((kwargs["provider"], result))
            return result

        self.enterContext(patch.object(model_dispatch, "measure_dispatch", side_effect=measured))

    def __getattr__(self, name):
        return getattr(self.case, name)

    async def build_context(self):
        publication = self.sources.prepare_exposure(self.run["id"], model_profile=self.profile,
            role="actor", tools=((self.provider_name, self.tool),))
        with self.db.transaction() as tx:
            exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        material = self.sources.load_tool_material(self.run["id"], exposure.reference)
        spec = self.dispatch_spec(exposure)
        provider = model_dispatch._provider(spec, material, artifacts=self.artifacts, credentials=self.credentials)
        self.addAsyncCleanup(provider.aclose)
        self.assertIs(type(provider._transport), self.transport_type)
        self.assertIsNone(self.supplied_transport(provider._transport))
        with self.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                (self.run["id"],)).fetchone()[0]
        acquired = self.sources.acquire(self.run["id"], trigger, kind="trigger", server_now=self.now)
        unit = self.sources.prepare_unit(acquired, unit_id="trigger", ordinal=0, mandatory=True, server_now=self.now)
        prepared = GenericContextBuilder(_DispatchMeter(spec, provider, material),
            tool_exposure_ref=asdict(exposure.reference)).build(
                assembly_id="langchain-source", context=self.context, model_profile=self.profile, role="actor",
                units=(unit,), sources=(acquired.source,), exposure=exposure.snapshot,
                capacity=self.capacity, server_now=self.now)
        self.assertFalse(self.http_calls)
        self.assertFalse(self.secret_reads)
        return provider, prepared, exposure, material

    @staticmethod
    def supplied_transport(transport):
        return (transport.supplied_http_transport if type(transport) is LangChainTransport
            else transport._http_transport)

    async def http_handler(self, request):
        provider, measurement = self.measurements[-1]
        transport = provider._transport
        self.assertIs(type(transport), self.transport_type)
        self.assertEqual(transport._streaming, self.streaming)
        if self.transport_type is LangChainTransport:
            self.assertIs(transport._http_transport, transport._capture)
        self.assertIs(self.supplied_transport(transport).inner, self.http_transports[-1])
        self.assertEqual(measurement, self.prepared_context.measurement)
        self.sent_provider = provider
        return await super().http_handler(request)

    async def assert_dispatch_adoption(self):
        await self.assert_native_tool_adoption()
        self.assertIsNotNone(self.sent_provider)
        actual = [measurement for provider, measurement in self.measurements if provider is self.sent_provider]
        self.assertGreaterEqual(len(actual), 2)
        self.assertTrue(all(measurement == self.prepared_context.measurement for measurement in actual))
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT request,result FROM model_attempts").fetchone()
            request, result = loads(attempt["request"]), loads(attempt["result"])
            self.assertEqual(request["step"]["model_profile"]["adapter_version"], ADAPTER_VERSION)
            self.assertEqual(result["usage"]["input_tokens"] + result["usage"]["output_tokens"], 20)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM role_tool_mappings").fetchone()[0], 0)

    async def ready_request(self):
        await self.prepare_request()
        self.prepared_step = self.register_step()
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.driver = self.make_driver()
        position = await self.driver.start({"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "model_request": asdict(ModelRoleRequest(self.prepared_step.request_id, "actor", "dispatch-binding"))})
        position = await self.driver.advance(position)
        await self.checkpoint_check(self.identity, self.prepared_step)
        self.assert_unsent(steps=1)
        return position

    def assert_unsent_retired(self):
        self.assertEqual((self.secret_reads, self.http_calls), ([], []))
        self.assertEqual(len(self.http_transports), 1)
        self.read_file.assert_not_called()
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT local_retirement_ref,charged_tokens FROM model_attempts").fetchone()
            self.assertIsNotNone(attempt["local_retirement_ref"])
            self.assertEqual(attempt["charged_tokens"], 0)
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)


class LangChainDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_openai_nonstreaming_uses_profile_selected_dispatch(self):
        fixture = _LangChainFixture(self, "openai", False)
        await fixture.asyncSetUp()
        await fixture.assert_dispatch_adoption()

    async def test_openai_streaming_uses_profile_selected_dispatch(self):
        fixture = _LangChainFixture(self, "openai", True)
        await fixture.asyncSetUp()
        await fixture.assert_dispatch_adoption()

    async def test_deepseek_nonstreaming_uses_profile_selected_dispatch(self):
        fixture = _LangChainFixture(self, "deepseek", False)
        await fixture.asyncSetUp()
        await fixture.assert_dispatch_adoption()

    async def test_deepseek_streaming_uses_profile_selected_dispatch(self):
        fixture = _LangChainFixture(self, "deepseek", True)
        await fixture.asyncSetUp()
        await fixture.assert_dispatch_adoption()


class LangChainDispatchBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_sdk_profile_remains_sdk_before_credential_resolution(self):
        await self.assert_replaced_inner_cleanup("native-source-sdk-v1")

    async def test_langchain_retains_original_http_cleanup_after_inner_substitution(self):
        await self.assert_replaced_inner_cleanup(ADAPTER_VERSION)

    async def assert_replaced_inner_cleanup(self, adapter_version):
        fixture = _LangChainFixture(self, "openai", False, adapter_version=adapter_version)
        await fixture.asyncSetUp()
        original, replacement = _ObservedHttpTransport(), _ObservedHttpTransport()

        def http_factory(spec):
            fixture.assertEqual(spec, fixture.spec)
            fixture.http_transports.append(original)
            return original

        fixture.http_transport_factory = http_factory
        position = await fixture.ready_request()
        selected, rejected, owners = [], [], []

        def check(request, owned):
            fixture.dispatch.check(request, owned)
            selected.append((type(owned.provider._transport), owned.http_transport.inner))
            owners.append(owned)
            owned.http_transport.inner = replacement
            try:
                fixture.dispatch.check(request, owned)
            except AdmissionDenied as error:
                rejected.append(error.code)
                raise

        fixture.gateway._provider_check = check
        await fixture.driver.advance(position)
        self.assertEqual(selected, [(fixture.transport_type, original)])
        self.assertEqual(rejected, ["MODEL_DISPATCH_PROVIDER_MISMATCH"])
        self.assertEqual(fixture.http_transports, [original])
        self.assertIs(owners[0].http_transport.inner, replacement)
        fixture.assert_unsent_retired()
        self.assertEqual((original.requests, replacement.requests), (0, 0))
        self.assertEqual((original.closes, replacement.closes), (1, 0))
        await owners[0].aclose()
        await owners[0].http_transport.aclose()
        self.assertEqual((original.closes, replacement.closes), (1, 0))

    async def test_transport_inner_and_streaming_substitution_are_rejected_before_send(self):
        fixture = _LangChainFixture(self, "openai", False)
        await fixture.asyncSetUp()
        position = await fixture.ready_request()
        substitute_http = httpx.MockTransport(lambda request: self.fail("Replacement HTTP cannot be used"))
        substitute_transport = LangChainTransport(http_transport=substitute_http)
        self.addAsyncCleanup(substitute_transport.aclose)
        self.addAsyncCleanup(substitute_http.aclose)
        rejected, accepted, unexpected = {}, [], {}
        checked = []

        def check(request, owned):
            fixture.dispatch.check(request, owned)
            checked.append(type(owned.provider._transport))
            changes = (
                ("transport", owned.provider, "_transport", substitute_transport),
                ("capture_http", owned.transport._capture, "inner", substitute_http),
                ("original_http_inner", owned.http_transport, "inner", substitute_http),
                ("streaming", owned.transport, "_streaming", True),
            )
            for label, target, name, replacement in changes:
                original = getattr(target, name)
                try:
                    setattr(target, name, replacement)
                    fixture.dispatch.check(request, owned)
                except AdmissionDenied as error:
                    rejected[label] = error.code
                except Exception as error:
                    unexpected[label] = error
                else:
                    accepted.append(label)
                finally:
                    setattr(target, name, original)
            fixture.dispatch.check(request, owned)
            raise AdmissionDenied("TEST_STOP_BEFORE_SEND")

        fixture.gateway._provider_check = check
        await fixture.driver.advance(position)
        self.assertEqual(checked, [LangChainTransport])
        self.assertFalse(unexpected, unexpected)
        self.assertEqual(accepted, [])
        self.assertEqual(rejected, {label: "MODEL_DISPATCH_PROVIDER_MISMATCH" for label in (
            "transport", "capture_http", "original_http_inner", "streaming")})
        fixture.assert_unsent_retired()


if __name__ == "__main__":
    unittest.main()
