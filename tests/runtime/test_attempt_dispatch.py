"""Explicit attempt selection over registered source material, without settlement.

Run and reserved-attempt rows are explicit storage fixtures. Production creation,
attempt reservation, sending admission and retirement are separate consumers.
"""

from copy import copy, deepcopy
import asyncio
from hashlib import sha256
from importlib import import_module
import unittest
import threading
from unittest.mock import patch

import httpx

from contracts.model_attempt_v1 import CONTRACT_VERSION, validate_attempt_request, validate_attempt_result
from contracts.validation import ContractError, loads
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.role_output import role_output_schema
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.models.attempt_documents import validate_attempt_output
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION, AttemptLangChainTransport
from devflow.infrastructure.models.langchain_transport import LangChainTransport
from devflow.infrastructure.models.runtime_bindings import RunModelArtifacts
from devflow.infrastructure.models.sdk_transport import ProviderTransportError
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.model_dispatch import GenericModelDispatch, measure_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import ProviderBinding
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.tools.validation import canonical_bytes
from tests.models.provider_fixtures import Credentials
from tests.models.streaming_fixtures import event
from tests.runtime.loop_limits_support import insert_loop_run
from tests.runtime import test_sources_v2 as source_support


def setUpModule():
    # Cold package import timing is separate from this fixed 5s dispatch fixture.
    import_module("langchain_openai")
    import_module("langchain_deepseek")


class ObservedHttp(httpx.AsyncBaseTransport):
    def __init__(self, response):
        self.response, self.requests, self.closes = response, [], 0

    async def handle_async_request(self, request):
        self.requests.append(request)
        return self.response()

    async def aclose(self):
        self.closes += 1


class AttemptDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = source_support.GenericSourceTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.setUp()
        self.credentials, self.transports = Credentials(), []

    def configure_loop(self, provider="openai"):
        f = self.f
        if provider == "deepseek":
            f.binding = ProviderBinding("attempt_deepseek", 1, provider, "deepseek.chat-completions.v1",
                                        "https://example.invalid/v1", "fixture_ref")
            SqliteProviderConfigurations(f.db).register(f.binding, expected_version=None)
        template = f.create_run("third")
        with f.db.transaction() as tx:
            tx.execute("INSERT INTO sessions VALUES('loop_session','two','Loop',NULL,?)", (f.now.isoformat(),))
            tx.commit()
        identifier = insert_loop_run(f.db, template["id"], session_id="loop_session")
        with f.db.transaction() as tx:
            original = loads(tx.execute("SELECT input_snapshot FROM run_inputs WHERE run_id=?", (template["id"],)).fetchone()[0])
            message = dict(original["trigger_message"], id="loop_trigger", run_id=identifier, session_id="loop_session")
            message = MessageRepository(f.db).create(tx, message)
            config_hash = tx.execute("SELECT config_hash FROM run_configurations WHERE run_id=?", (identifier,)).fetchone()[0]
            content = canonical_bytes(dict(original, run_id=identifier, trigger_message=message, config_hash=config_hash))
            tx.execute("INSERT INTO run_inputs VALUES(?,?,?,?,?)",
                       (identifier, message["id"], "[]", content.decode(), sha256(content).hexdigest()))
            tx.commit()
        f.run, f.trigger_id = {"id": identifier, "workspace_id": "two"}, message["id"]
        f.identity = f.scheduler.schedule(identifier)
        f.profile.update(adapter_version=ADAPTER_VERSION, provider_id=provider, api_profile=f.binding.api_profile)

    def prepare_attempt(self, *, streaming=False):
        f = self.f
        self.prepared = f.build(exposure=f.expose(tools=()), streaming=streaming)
        registered = f.register(self.prepared)
        step = f.request(self.prepared, registered)
        body = canonical_bytes(step)
        request = {"contract_version": CONTRACT_VERSION, "step": step, "attempt_id": "attempt_101",
            "attempt_no": 101, "execution_epoch": f.identity.execution_epoch, "request_id": "request_101",
            "budget_reservation_id": "reservation_101", "credential_ref": f.binding.credential_ref}
        validate_attempt_request(request)
        with f.db.transaction() as tx:
            tx.execute("INSERT INTO model_steps(id,run_id,request_id,role,expected_output_schema,request,request_hash,"
                "basis,input_artifact_id,input_hash,input_bound,counter_version,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'prepared',?)",
                (step["model_step_id"], f.identity.run_id, "explicit_storage_step", "actor", role_output_schema("actor"),
                 body.decode(), sha256(body).hexdigest(), encode_agent_document(f.basis(self.prepared)).decode(),
                 registered.input_ref.artifact_id, registered.input_ref.sha256, self.prepared.measurement.input_tokens,
                 self.prepared.measurement.counter_version, f.now.isoformat()))
            tx.execute("INSERT INTO model_attempts(id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,"
                "request_id,request,status,reserved_tokens,reserved_seconds,reserved_at) "
                "VALUES(?,?,?,?,?,?,?,?,'reserved',?,5,?)",
                (request["attempt_id"], f.identity.run_id, step["model_step_id"], 101, f.identity.execution_epoch,
                 f.scheduler.worker_id, request["request_id"], canonical_bytes(request).decode(),
                 self.prepared.measurement.input_tokens + 100, f.now.isoformat()))
            tx.execute("UPDATE model_steps SET current_attempt_id=?,status='requesting',version=2 WHERE id=?",
                       (request["attempt_id"], step["model_step_id"]))
            tx.commit()
        return request

    def make_dispatch(self, *, streaming=False):
        f = self.f
        async def register(record):
            with f.db.transaction() as tx:
                SqliteArtifactRegistry(f.db).register(tx, record, kind="model", created_at=f.now.isoformat())
                tx.commit()
        self.artifacts = RunModelArtifacts(f.identity.run_id, reader=f.store, writer=f.store, register=register)

        def response():
            if f.profile["provider_id"] == "openai":
                return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
                    "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "original"}]}],
                    "usage": {"input_tokens": 13, "output_tokens": 7}})
            if streaming:
                identity = {"id": "original", "model": "offline", "object": "chat.completion.chunk"}
                frames = [event({**identity, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "original"},
                    "finish_reason": None}]}), event({**identity, "choices": [{"index": 0, "delta": {},
                    "finish_reason": "stop"}], "usage": {"prompt_tokens": 13, "completion_tokens": 7}}), b"data: [DONE]\n\n"]
                return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                      stream=httpx.ByteStream(b"".join(frames)))
            return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"role": "assistant",
                "content": "original"}}], "usage": {"prompt_tokens": 13, "completion_tokens": 7}})

        def transport(spec):
            value = ObservedHttp(response)
            self.transports.append(value)
            return value
        return GenericModelDispatch(f.sources, artifacts_factory=lambda _: self.artifacts,
            credentials_factory=lambda _: self.credentials, http_transport_factory=transport)

    async def test_registered_openai_nonstreaming_uses_exact_provider_and_meter(self):
        await self.assert_original_send("openai", streaming=False)

    async def test_registered_deepseek_streaming_uses_exact_provider_and_meter(self):
        await self.assert_original_send("deepseek", streaming=True)

    async def test_request_measurement_allows_event_loop_callback_before_return(self):
        self.configure_loop()
        request = self.prepare_attempt()
        owned = self.make_dispatch().factory(request)
        self.addAsyncCleanup(owned.aclose)
        loop = asyncio.get_running_loop()
        notified = threading.Event()
        observations = []

        def measured(*args, **kwargs):
            loop.call_soon_threadsafe(notified.set)
            observations.append(notified.wait(1))
            return measure_dispatch(*args, **kwargs)

        with patch("devflow.runtime.model_dispatch.measure_dispatch", measured):
            result = await owned.request(request)
        self.assertEqual(observations, [True])
        validate_attempt_result(result, request=request)
        self.assertEqual((len(self.transports[0].requests), len(self.credentials.bindings)), (1, 1))

    async def test_request_specification_validation_keeps_event_loop_responsive(self):
        self.configure_loop()
        request = self.prepare_attempt()
        dispatch = self.make_dispatch()
        owned = dispatch.factory(request)
        self.addAsyncCleanup(owned.aclose)
        loop = asyncio.get_running_loop()
        original = dispatch._check_spec
        observations = []

        def checked(*args, **kwargs):
            notified = threading.Event()
            loop.call_soon_threadsafe(notified.set)
            observations.append(notified.wait(1))
            return original(*args, **kwargs)

        with patch.object(dispatch, "_check_spec", checked):
            result = await owned.request(request)
        self.assertTrue(observations)
        self.assertTrue(all(observations), observations)
        validate_attempt_result(result, request=request)
        self.assertEqual((len(self.transports[0].requests), len(self.credentials.bindings)), (1, 1))

    async def test_cancelled_measurement_and_close_join_original_worker(self):
        self.configure_loop()
        request = self.prepare_attempt()
        owned = self.make_dispatch().factory(request)
        self.addAsyncCleanup(owned.aclose)
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), threading.Event()

        def measured(*args, **kwargs):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(5):
                raise AssertionError("Measurement was not released")
            return measure_dispatch(*args, **kwargs)

        closers = []
        with patch("devflow.runtime.model_dispatch.measure_dispatch", measured):
            task = asyncio.create_task(owned.request(request))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                task.cancel()
                await asyncio.sleep(0)
                closers = [asyncio.create_task(owned.aclose()) for _ in range(2)]
                await asyncio.sleep(0)
                task.cancel()
                closers[0].cancel()
                await asyncio.sleep(0)
                closers[0].cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                self.assertTrue(all(not closer.done() for closer in closers))
                self.assertEqual((self.transports[0].closes, self.credentials.bindings), (0, []))
            finally:
                release.set()
                results = await asyncio.gather(task, *closers, return_exceptions=True)
        self.assertIsInstance(results[0], asyncio.CancelledError)
        self.assertIsInstance(results[1], asyncio.CancelledError)
        self.assertIsNone(results[2])
        await owned.aclose()
        self.assertEqual((self.transports[0].requests, self.transports[0].closes, self.credentials.bindings), ([], 1, []))
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_DISPATCH_PROVIDER_MISMATCH"):
            await owned.request(request)

    async def test_measurement_error_survives_request_cancellation(self):
        self.configure_loop()
        request = self.prepare_attempt()
        owned = self.make_dispatch().factory(request)
        self.addAsyncCleanup(owned.aclose)
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), threading.Event()

        def measured(*args, **kwargs):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(5):
                raise AssertionError("Measurement was not released")
            raise AdmissionDenied("ORIGINAL_MEASUREMENT_FAILURE")

        with patch("devflow.runtime.model_dispatch.measure_dispatch", measured):
            task = asyncio.create_task(owned.request(request))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                release.set()
                results = await asyncio.gather(task, return_exceptions=True)
        self.assertIsInstance(results[0], AdmissionDenied)
        self.assertEqual(str(results[0]), "ORIGINAL_MEASUREMENT_FAILURE")
        self.assertEqual((self.transports[0].requests, self.credentials.bindings), ([], []))

    async def test_request_and_transport_mutation_during_measurement_refuse_before_send(self):
        self.configure_loop()
        request = self.prepare_attempt()
        owned = self.make_dispatch().factory(request)
        self.addAsyncCleanup(owned.aclose)
        loop = asyncio.get_running_loop()

        altered_spec = loads(owned.spec.content)
        altered_spec["streaming"] = True
        foreign_spec = type(owned.spec)(canonical_bytes(altered_spec))
        for target, field, value in ((request, "attempt_no", 102), (owned.transport, "_streaming", True),
                                     (owned, "spec", foreign_spec), (owned, "provider", copy(owned.provider)),
                                     (owned.provider._binding.profile, "provider_id", "deepseek")):
            with self.subTest(field=field):
                entered, release = asyncio.Event(), threading.Event()

                def measured(*args, **kwargs):
                    result = measure_dispatch(*args, **kwargs)
                    loop.call_soon_threadsafe(entered.set)
                    if not release.wait(5):
                        raise AssertionError("Measurement was not released")
                    return result

                with patch("devflow.runtime.model_dispatch.measure_dispatch", measured):
                    task = asyncio.create_task(owned.request(request))
                    try:
                        await asyncio.wait_for(entered.wait(), 2)
                        mutation = patch.dict(target, {field: value}) if isinstance(target, dict) else patch.object(target, field, value)
                        with mutation:
                            release.set()
                            with self.assertRaisesRegex(AdmissionDenied, "MODEL_DISPATCH_PROVIDER_MISMATCH"):
                                await task
                    finally:
                        release.set()
                        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual((self.transports[0].requests, self.credentials.bindings), ([], []))

    async def assert_original_send(self, provider, *, streaming):
        self.configure_loop(provider)
        request = self.prepare_attempt(streaming=streaming)
        original = canonical_bytes(request)
        dispatch = self.make_dispatch(streaming=streaming)
        self.f.sources = GenericContextSourceService(self.f.db, self.f.store, self.f.store, catalog=self.f.native.metadata)
        dispatch.sources = self.f.sources
        owned = dispatch.factory(request)
        self.addAsyncCleanup(owned.aclose)
        self.assertIs(type(owned.transport), AttemptLangChainTransport)
        self.assertIs(owned.transport.supplied_http_transport, owned.http_transport)
        self.assertIs(owned.http_transport.inner, self.transports[0])
        self.assertEqual(self.credentials.bindings, [])
        with patch.object(owned.provider, "project_request", wraps=owned.provider.project_request) as projector:
            dispatch.check(request, owned)
            result = await owned.request(request)
            self.assertGreaterEqual(projector.call_count, 2)
        await owned.aclose()
        validate_attempt_result(result, request=request)
        self.assertEqual((result["status"], result["attempt_no"]), ("completed", 101), result)
        self.assertEqual(result["usage"]["input_tokens"] + result["usage"]["output_tokens"], 20)
        output = loads(await self.artifacts.read(result["response_ref"]))
        validate_attempt_output(output, request=request)
        self.assertEqual(canonical_bytes(request), original)
        self.assertEqual(len(self.credentials.bindings), 1)
        self.assertEqual((len(self.transports[0].requests), self.transports[0].closes), (1, 1))
        self.assertEqual(len(self.transports[0].requests[0].content), self.prepared.measurement.request_bytes)
        with self.f.db.snapshot() as reader:
            row = reader.execute("SELECT request,status,local_retirement_ref,result FROM model_attempts").fetchone()
            self.assertEqual(tuple(row), (original.decode(), "reserved", None, None))
            self.assertIsNone(reader.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])

    async def test_mixed_envelopes_original_capture_and_inner_substitution_refuse_without_send(self):
        self.configure_loop()
        request = self.prepare_attempt()
        dispatch = self.make_dispatch()
        for mutate in (lambda r: r.update(contract_version="model.v2", attempt_no=1),
                       lambda r: r["step"]["model_profile"].update(adapter_version="langchain_models_v1"),
                       lambda r: r.update(attempt_no=102)):
            changed = deepcopy(request)
            mutate(changed)
            with self.assertRaises((AdmissionDenied, ContractError)):
                dispatch.factory(changed)
        self.assertEqual(self.transports, [])
        owned = dispatch.factory(request)
        self.addAsyncCleanup(owned.aclose)
        foreign = ObservedHttp(lambda: self.fail("Replacement request"))
        wrong = LangChainTransport()
        self.addAsyncCleanup(wrong.aclose)
        for target, name, value in ((owned.provider, "_transport", wrong), (owned.transport, "_streaming", True),
                                    (owned.transport._capture, "inner", foreign), (owned.transport, "_http_transport", foreign)):
            with self.subTest(field=name), patch.object(target, name, value):
                with self.assertRaisesRegex(AdmissionDenied, "MODEL_DISPATCH_PROVIDER_MISMATCH"):
                    dispatch.check(request, owned)
        with patch.object(owned.provider, "project_request", side_effect=AdmissionDenied("ORIGINAL_PROJECTOR")):
            with self.assertRaisesRegex(AdmissionDenied, "ORIGINAL_PROJECTOR"):
                dispatch.check(request, owned)
        owned.http_transport.inner = foreign
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_DISPATCH_PROVIDER_MISMATCH"):
            await owned.request(request)
        await owned.aclose()
        await owned.aclose()
        self.assertEqual((self.transports[0].requests, self.transports[0].closes), ([], 1))
        self.assertEqual((foreign.requests, foreign.closes, self.credentials.bindings), ([], 0, []))

    def test_old_mode_cannot_register_new_adapter(self):
        self.f.profile["adapter_version"] = ADAPTER_VERSION
        prepared = self.f.build(exposure=self.f.expose(tools=()))
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_DISPATCH_LIMITS_MISMATCH"):
            self.f.register(prepared)
        with self.f.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM generic_context_assemblies").fetchone()[0], 0)

    def test_missing_pinned_package_refuses_without_fallback_or_http_allocation(self):
        self.configure_loop()
        request = self.prepare_attempt()
        dispatch = self.make_dispatch()
        with patch("devflow.infrastructure.models.langchain_transport.version", return_value="foreign"):
            with self.assertRaisesRegex(ProviderTransportError, "MODEL_CAPABILITY_UNAVAILABLE"):
                dispatch.factory(request)
        self.assertEqual((self.transports, self.credentials.bindings), ([], []))
