"""Offline preflight for the opt-in native protocol probe; no credentials used."""

import asyncio
from argparse import Namespace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from tests.models.live_generic_probe import run_probe
from tests.models.streaming_fixtures import WireStream, chunks


@unittest.skipUnless(os.name == "nt", "Native probe requires Windows")
class GenericProbeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def probe(self, provider, thinking, *, wrong_tool=False, measurement_failure=False):
        calls = []
        closed = []

        async def handler(request):
            body = json.loads(request.content)
            calls.append(body)
            self.assertTrue(body["stream"])
            self.assertEqual(request.headers["authorization"], "Bearer offline-secret")
            if provider == "deepseek":
                self.assertEqual(body["thinking"], {"type": "enabled" if thinking else "disabled"})
            history = body.get("messages", body.get("input"))
            marker = None
            if len(calls) == 2:
                value = history[-1].get("content", history[-1].get("output"))
                marker = json.loads(json.loads(value)["content"])["lines"][0]
            frames = chunks(provider, arguments=json.dumps({
                "path": "probe.txt", "start_line": 1, "max_lines": 1}), text=marker)
            name = b"unexposed_read" if wrong_tool else b"native_read_exact"
            frames = [frame.replace(b"frozen_read", name) for frame in frames]
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(frames))

        class TrackedTransport(httpx.MockTransport):
            async def aclose(self):
                closed.append(self)
                await super().aclose()

        with tempfile.TemporaryDirectory() as directory:
            with patch("tests.models.live_generic_probe.read_probe_secret", return_value="offline-secret"), \
                    patch("tests.models.live_generic_probe.tempfile.mkdtemp", return_value=directory):
                arguments = Namespace(provider=provider, model="offline", thinking=thinking, credential_file=Path("unused"))
                if measurement_failure:
                    with patch("tests.models.live_generic_probe.GenericRequestMeter.measure", side_effect=ValueError("Probe test")):
                        report = await run_probe(arguments, http_transport_factory=lambda: TrackedTransport(handler))
                else:
                    report = await run_probe(arguments, http_transport_factory=lambda: TrackedTransport(handler))
            saved = (Path(directory) / "report.json").read_bytes()
            self.assertNotIn(b"offline-secret", saved)
            self.assertEqual(json.loads(saved), report)
        self.assertEqual(len(closed), max(1, len(calls)))
        self.assertEqual(len({id(transport) for transport in closed}), len(closed))
        return report, calls

    async def test_both_profiles_reopen_native_tool_continuation(self):
        for provider, thinking in (("openai", False), ("deepseek", False), ("deepseek", True)):
            with self.subTest(provider=provider, thinking=thinking):
                report, calls = await self.probe(provider, thinking)
                self.assertEqual(report["status"], "passed", report.get("failure"))
                self.assertEqual((report["tool_reads"], len(calls)), (1, 2))
                self.assertTrue(report["continuation_reopened"])
                for request in report["requests"]:
                    self.assertEqual(len(request["wire"]), 1)
                    self.assertEqual(request["result"]["contract_version"], "model.v2")

    async def test_unexposed_tool_never_reads_or_continues(self):
        report, calls = await self.probe("deepseek", False, wrong_tool=True)
        self.assertEqual(report["status"], "failed")
        self.assertEqual((report["tool_reads"], len(calls)), (0, 1))
        self.assertFalse(report["continuation_reopened"])

    async def test_measurement_failure_closes_transport_without_dispatch(self):
        report, calls = await self.probe("deepseek", False, measurement_failure=True)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["failure"], "ValueError")
        self.assertEqual(report["requests"], [])
        self.assertEqual((report["tool_reads"], len(calls)), (0, 0))


if __name__ == "__main__":
    unittest.main()
