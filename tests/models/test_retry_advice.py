"""Untrusted header text becomes bounded facts bound to one original request."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from hashlib import sha256
from pathlib import Path
import unittest

import httpx

from contracts.validation import ContractError, loads
from devflow.infrastructure.models.retry_advice import (
    MAX_ADVICE_BYTES, decode_retry_advice, encode_retry_advice, parse_retry_after,
)
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.runtime.ports.model_retry import RetryAfter
from devflow.tools.validation import canonical_bytes
from tests.models.generic_fixtures import make_generic_provider
from tests.models.provider_fixtures import PROVIDERS, RESPONSES, make_provider
from tests.models.test_owned_graph_stop import CountedTransport


NOW = datetime(2026, 12, 6, 0, 0, 0, 250000, tzinfo=timezone.utc)


class RetryAfterParsingTests(unittest.TestCase):
    def test_published_parser_fixtures(self):
        fixture = loads((Path(__file__).with_name("fixtures") / "retry-after-v1.json").read_bytes())
        for case in fixture["cases"]:
            with self.subTest(case=case):
                actual = parse_retry_after(tuple(case["values"]), status_code=fixture["status_code"],
                    received_at=datetime.fromisoformat(fixture["received_at"]))
                self.assertEqual(None if actual is None else actual.delay_seconds, case["delay_seconds"])

    def test_bounded_seconds_and_http_date_use_trusted_receive_clock(self):
        for text, seconds in (("0", 0), ("60", 60), (" 7\t", 7), ("007", 7),
                              ("Sun, 06 Dec 2026 00:00:12 GMT", 12)):
            for status in (429, 500, 503, 599):
                with self.subTest(text=text, status=status):
                    self.assertEqual(parse_retry_after((text,), status_code=status, received_at=NOW),
                        RetryAfter(status, NOW, seconds))
        shifted = NOW.astimezone(timezone(timedelta(hours=8)))
        self.assertEqual(parse_retry_after(("7",), status_code=429, received_at=shifted), RetryAfter(429, NOW, 7))

    def test_ambiguous_malformed_expired_and_unbounded_values_have_no_hint(self):
        for values in ((), ("1", "1"), ("1, 2",), ("",), ("-1",), ("+1",), ("1.5",),
                       ("1e1",), ("61",), ("0000",), ("9" * 129,), ("\r\n1",), ("1\x00",),
                       ("Sun, 06 Dec 2026 00:00:00 GMT",), ("Sun, 06 Dec 2026 00:01:01 GMT",),
                       ("Mon, 06 Dec 2026 00:00:12 GMT",), ("Sun, 06 Dec 2026 00:00:12 +0000",),
                       ("Sun, 06 Dec 2026 00:00:12 GMT, Sun, 06 Dec 2026 00:00:13 GMT",)):
            with self.subTest(values=values):
                self.assertIsNone(parse_retry_after(values, status_code=429, received_at=NOW))
        for status in (200, 400, 401, 408, 600, True):
            self.assertIsNone(parse_retry_after(("10",), status_code=status, received_at=NOW))
        with self.assertRaises(ContractError):
            parse_retry_after(("10",), status_code=429, received_at=NOW.replace(tzinfo=None))


class RetryAdviceSDKTests(unittest.IsolatedAsyncioTestCase):
    async def execute(self, factory, provider, *, status=429, headers=(("Retry-After", "12"),), streaming=False):
        adapter, request, artifacts, *_ = await factory(provider)
        self.addAsyncCleanup(adapter.aclose)
        seen = []

        def handler(wire):
            seen.append(wire)
            return httpx.Response(status, headers=headers,
                json={"error": {"message": "untrusted fixture-test-secret body"}})

        transport = CountedTransport(handler)
        adapter._transport = OpenAISDKTransport(http_transport=transport, streaming=streaming, clock=lambda: NOW)
        result = await adapter.request(request)
        await adapter.aclose()
        self.assertEqual((len(seen), transport.close_count), (1, 1))
        return request, result, artifacts

    async def test_both_sdk_profiles_and_protocols_publish_only_bound_sanitized_advice(self):
        for factory in (make_provider, make_generic_provider):
            for provider in PROVIDERS:
                for streaming in (False, True):
                    with self.subTest(factory=factory.__name__, provider=provider, streaming=streaming):
                        request, result, artifacts = await self.execute(factory, provider, streaming=streaming)
                        self.assertEqual((result["status"], result["error_code"], result["response_complete"]),
                            ("failed", "MODEL_RATE_LIMITED", False))
                        self.assertIsNone(result["continuation_ref"])
                        self.assertEqual(result["usage"]["measurement_quality"], "unknown")
                        content = await artifacts.read(result["response_ref"])
                        self.assertNotIn(b"fixture-test-secret", content)
                        self.assertNotIn(b"untrusted", content)
                        self.assertNotIn(b"Retry-After", content)
                        self.assertEqual(decode_retry_advice(content, request=request, result=result), RetryAfter(429, NOW, 12))
                        self.assertEqual(encode_retry_advice(RetryAfter(429, NOW, 12), request=request, result=result), content)
                        document = loads(content)
                        self.assertEqual(document["request_sha256"], sha256(canonical_bytes(request)).hexdigest())
                        self.assertLessEqual(len(content), MAX_ADVICE_BYTES)

    async def test_service_error_http_date_survives_actual_sdk(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                request, result, artifacts = await self.execute(make_generic_provider, provider, status=503, streaming=True,
                    headers=(("Retry-After", format_datetime(NOW.replace(microsecond=0) + timedelta(seconds=30), usegmt=True)),))
                self.assertEqual(result["error_code"], "MODEL_SERVICE_ERROR")
                content = await artifacts.read(result["response_ref"])
                self.assertEqual(decode_retry_advice(content, request=request, result=result), RetryAfter(503, NOW, 30))

    async def test_receive_clock_is_captured_before_sdk_and_transport_cleanup(self):
        adapter, request, artifacts, *_ = await make_generic_provider("openai")
        self.addAsyncCleanup(adapter.aclose)
        current = NOW

        class ClockAdvancingClose(CountedTransport):
            async def aclose(inner):
                nonlocal current
                current += timedelta(seconds=10)
                await super().aclose()

        transport = ClockAdvancingClose(lambda _: httpx.Response(429,
            headers={"Retry-After": "Sun, 06 Dec 2026 00:00:12 GMT"}, json={"error": {"message": "fixture"}}))
        adapter._transport = OpenAISDKTransport(http_transport=transport, clock=lambda: current)
        result = await adapter.request(request)
        self.assertGreater(current, NOW)
        advice = decode_retry_advice(await artifacts.read(result["response_ref"]), request=request, result=result)
        self.assertEqual(advice, RetryAfter(429, NOW, 12))

    async def test_invalid_duplicate_or_nonretryable_headers_do_not_publish_advice(self):
        cases = ((429, ()), (429, (("Retry-After", "61"),)),
            (503, (("Retry-After", "12"), ("Retry-After", "12"))),
            (503, (("Retry-After", "12,13"),)), (401, (("Retry-After", "12"),)))
        for provider in PROVIDERS:
            for status, headers in cases:
                with self.subTest(provider=provider, status=status, headers=headers):
                    _, result, _ = await self.execute(make_generic_provider, provider, status=status, headers=headers, streaming=True)
                    self.assertEqual(result["status"], "failed")
                    self.assertIsNone(result["response_ref"])

    async def test_normal_response_with_header_is_not_retry_advice(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                adapter, request, artifacts, *_ = await make_provider(provider)
                self.addAsyncCleanup(adapter.aclose)
                adapter._transport = OpenAISDKTransport(http_transport=httpx.MockTransport(lambda _: httpx.Response(
                    200, json=RESPONSES[provider], headers={"Retry-After": "12"})), clock=lambda: NOW)
                result = await adapter.request(request)
                self.assertEqual(result["status"], "completed")
                content = await artifacts.read(result["response_ref"])
                with self.assertRaises(ContractError):
                    decode_retry_advice(content, request=request, result=result)

    async def test_codec_rejects_other_original_requests_results_and_content(self):
        request, result, artifacts = await self.execute(make_generic_provider, "openai")
        content = await artifacts.read(result["response_ref"])
        for mutate in (lambda r: r.update(attempt_id="foreign_attempt"),
                       lambda r: r.update(request_id="foreign_request"),
                       lambda r: r.update(execution_epoch=2),
                       lambda r: r["step"].update(expected_step_version=3),
                       lambda r: r["step"]["model_profile"].update(model_id="foreign_model")):
            changed = deepcopy(request)
            mutate(changed)
            with self.subTest(request=changed["request_id"]), self.assertRaises(ContractError):
                decode_retry_advice(content, request=changed, result=result)
        for values in ({"error_code": "MODEL_SERVICE_ERROR"}, {"status": "completed"}, {"response_complete": True},
                       {"response_ref": {**result["response_ref"], "sha256": "0" * 64}},
                       {"response_ref": {**result["response_ref"], "size_bytes": len(content) + 1}}):
            with self.subTest(values=values), self.assertRaises(ContractError):
                decode_retry_advice(content, request=request, result={**result, **values})
        for broken in (content + b" ", b"x" * (MAX_ADVICE_BYTES + 1), b'{"codec":1,"codec":2}'):
            reference = await artifacts.write(broken, classification="restricted_raw")
            with self.assertRaises(ContractError):
                decode_retry_advice(broken, request=request, result={**result, "response_ref": reference})
        document = loads(content)
        for values in ({"schema_version": True}, {"delay_seconds": True}, {"delay_seconds": 61}, {"delay_seconds": 1.0},
                       {"status_code": 503}, {"received_at": "2026-12-06T00:00:00"},
                       {"attempt_id": "foreign_attempt"}, {"request_sha256": "0" * 64}, {"extra": "denied"}):
            broken = canonical_bytes({**document, **values})
            reference = await artifacts.write(broken, classification="restricted_raw")
            with self.subTest(values=values), self.assertRaises(ContractError):
                decode_retry_advice(broken, request=request, result={**result, "response_ref": reference})


if __name__ == "__main__":
    unittest.main()
