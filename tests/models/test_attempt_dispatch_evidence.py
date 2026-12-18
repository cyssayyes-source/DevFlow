"""New-envelope failure evidence through the actual registered dispatch owner.

Run/attempt rows use A's explicit storage fixture. This does not establish
Gateway reservation/settlement, production creation, or loop-limit termination.
"""

import asyncio
from importlib import import_module
import unittest

import httpx

from contracts.model_attempt_v1 import validate_attempt_result
from contracts.validation import loads
from devflow.application.models.ports import ProviderCancelled
from devflow.tools.validation import canonical_bytes
from tests.models.streaming_fixtures import WireStream, chunks
from tests.models.test_client_close_evidence import ClosingTransport
from tests.runtime import test_attempt_dispatch as support


class AttemptDispatchEvidenceTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        # This suite targets request cleanup, not first-import startup latency.
        import_module("langchain_openai.chat_models.base")
        import_module("langchain_deepseek.chat_models")

    def setUp(self):
        self.f = support.AttemptDispatchTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.setUp()

    def original_attempt(self):
        with self.f.f.db.snapshot() as reader:
            attempt = dict(reader.execute("SELECT * FROM model_attempts").fetchone())
            accepted = reader.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0]
        return attempt, accepted

    async def assert_evidence(self, provider, *, cancel_during_close):
        fixture = self.f
        fixture.configure_loop(provider)
        request = fixture.prepare_attempt(streaming=True)
        original_request = canonical_bytes(request)
        before = self.original_attempt()
        frames = chunks(provider, text="received evidence", complete=cancel_during_close or provider == "deepseek",
                        done=cancel_during_close)
        wire = WireStream(frames)
        response = httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=wire)
        inner = ClosingTransport(response)
        if not cancel_during_close:
            inner.release.set()
        dispatch = fixture.make_dispatch(streaming=True)
        dispatch.http_transport_factory = lambda _: inner
        owned = dispatch.factory(request)
        self.addAsyncCleanup(owned.aclose)
        self.assertIs(owned.http_transport.inner, inner)
        self.assertEqual(fixture.credentials.bindings, [])
        dispatch.check(request, owned)
        task = asyncio.create_task(owned.request(request))
        try:
            if cancel_during_close:
                await asyncio.wait_for(inner.entered.wait(), 20)
                self.assertEqual(len(inner.requests), 1)
                self.assertTrue(wire.closed)
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                self.assertFalse(inner.closed)
                self.assertEqual(self.original_attempt(), before)
                self.assertIsNone(before[1])
        finally:
            inner.release.set()
            await asyncio.gather(task, return_exceptions=True)

        if cancel_during_close:
            with self.assertRaises(ProviderCancelled) as raised:
                await task
            result = raised.exception.result
            self.assertEqual((result["status"], result["error_code"]), ("cancelled", "MODEL_CANCELLED"))
        else:
            result = await task
            self.assertEqual((result["status"], result["error_code"]), ("failed", "MODEL_STREAM_INCOMPLETE"))
        validate_attempt_result(result, request=request)
        self.assertEqual(result["attempt_no"], 101)
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["continuation_ref"])
        evidence = loads(await fixture.artifacts.read(result["response_ref"]))
        self.assertNotIn("message", evidence)
        self.assertEqual(await fixture.artifacts.read(evidence["transport"]["raw_ref"]), b"".join(frames))
        if cancel_during_close or provider == "deepseek":
            self.assertEqual(result["usage"]["measurement_quality"], "measured")
            self.assertEqual((result["usage"]["input_tokens"], result["usage"]["output_tokens"]), (100, 20))
        else:
            self.assertEqual(result["usage"]["measurement_quality"], "unknown")
            self.assertIsNone(result["usage"]["input_tokens"])
        await owned.aclose()
        await owned.aclose()
        self.assertTrue(inner.closed)
        self.assertTrue(wire.closed)
        self.assertEqual((len(inner.requests), inner.closes, len(fixture.credentials.bindings)), (1, 1, 1))
        self.assertEqual(canonical_bytes(request), original_request)
        self.assertEqual(self.original_attempt(), before)
        self.assertEqual(before[0]["status"], "reserved")
        self.assertIsNone(before[0]["local_retirement_ref"])
        self.assertIsNone(before[0]["result"])
        with fixture.f.db.snapshot() as reader:
            for reference in (result["response_ref"], evidence["transport"]["raw_ref"]):
                row = reader.execute("SELECT run_id,content_hash,size,classification FROM artifacts WHERE id=?",
                                     (reference["artifact_id"],)).fetchone()
                self.assertEqual(tuple(row), (fixture.f.identity.run_id, reference["sha256"],
                                             reference["size_bytes"], "restricted_raw"))

    async def test_openai_partial_registered_raw_is_not_an_adopted_attempt(self):
        await self.assert_evidence("openai", cancel_during_close=False)

    async def test_deepseek_partial_registered_usage_is_not_an_adopted_attempt(self):
        await self.assert_evidence("deepseek", cancel_during_close=False)

    async def test_openai_client_close_cancel_retains_owner_and_received_usage(self):
        await self.assert_evidence("openai", cancel_during_close=True)

    async def test_deepseek_client_close_cancel_retains_owner_and_received_usage(self):
        await self.assert_evidence("deepseek", cancel_during_close=True)
