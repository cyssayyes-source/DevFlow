"""Real process, bounded queue, controlled local HTTP and forced shutdown."""

from dataclasses import replace
import ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import multiprocessing
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from devflow.integrations.telemetry.worker import ProcessTelemetry, TelemetryConfig, _Ring, build_telemetry
from devflow.integrations.telemetry.ports import TelemetryEvent, TelemetryUsage
from devflow.runtime.telemetry import MAX_EVENT_BYTES


def event(**changes):
    return replace(TelemetryEvent(
        "run-1", "model", "attempt-1", 1, "completed", "2026-12-07T03:00:02Z", "2026-12-07T03:00:00Z",
        parent_kind="run", parent_id="run-1", model_step_id="step-1", attempt_id="attempt-1",
        provider="openai", model="offline", profile="openai.responses.v1",
        ended_at="2026-12-07T03:00:01Z", usage=TelemetryUsage(10, 5, 0, "measured"),
    ), **changes)


class RingTests(unittest.TestCase):
    def test_capacity_owned_bytes_and_contended_lock_are_nonblocking(self):
        ring = _Ring(multiprocessing.get_context("spawn"), 1)
        self.assertTrue(ring.put(b"first"))
        self.assertFalse(ring.put(b"second"))
        self.assertEqual(ring.take(), b"first")
        ring.lock.acquire()
        try:
            start = time.monotonic()
            self.assertFalse(ring.put(b"third"))
            self.assertIsNone(ring.take())
            self.assertLess(time.monotonic() - start, 0.1)
        finally:
            ring.lock.release()
        self.assertFalse(ring.put(b"x" * (MAX_EVENT_BYTES + 1)))
        self.assertFalse(ring.put(b""))

    def test_disabled_import_does_not_load_sdk_read_environment_or_spawn(self):
        code = """
import sys, multiprocessing, socket, asyncio
class DenySdk:
    def find_spec(self, fullname, *args):
        if fullname == 'langfuse' or fullname.startswith('langfuse.'):
            raise AssertionError('optional SDK imported')
sys.meta_path.insert(0, DenySdk())
def denied(*args, **kwargs):
    raise AssertionError('network access')
socket.socket = denied
from devflow.integrations.telemetry.worker import build_telemetry, TelemetryConfig
sink = build_telemetry(TelemetryConfig())
assert not sink.offer(None)
assert sink.close().closed
assert not multiprocessing.active_children()
"""
        environment = dict(os.environ, LANGFUSE_PUBLIC_KEY="never-use", LANGFUSE_SECRET_KEY="never-use",
                           LANGFUSE_HOST="https://never-use.invalid")
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_enabled_configuration_fails_closed_without_worker(self):
        before = multiprocessing.active_children()
        sink = build_telemetry(TelemetryConfig(enabled=True))
        self.assertEqual(sink.stats().failed, 1)
        self.assertFalse(sink.offer(event()))
        self.assertEqual(multiprocessing.active_children(), before)
        self.assertTrue(sink.close().closed)

    def test_invalid_export_intervals_fail_before_process_creation(self):
        for interval in (-1, 61, float("inf"), float("nan"), True):
            with self.subTest(interval=interval):
                config = TelemetryConfig(enabled=True, approved_scope="metadata-v1", min_export_interval=interval)
                with self.assertRaisesRegex(ValueError, "export interval"):
                    config.validate()


@unittest.skipUnless(importlib.util.find_spec("langfuse"), "Install the telemetry optional SDK for process tests")
class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.arrivals = []
        self.status = 200
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                owner.arrivals.append(time.monotonic())
                length = int(self.headers["Content-Length"])
                owner.requests.append(json.loads(self.rfile.read(length)))
                owner.entered.set()
                owner.release.wait(10)
                try:
                    self.send_response(owner.status)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b"{}")
                except (ConnectionError, OSError):
                    pass

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.workers = []

    def tearDown(self):
        self.release.set()
        for worker in self.workers:
            self.assertTrue(worker.close().closed)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())

    def worker(self, **changes):
        config = replace(TelemetryConfig(enabled=True, endpoint=f"http://127.0.0.1:{self.server.server_port}",
            public_key="pk-local", secret_key="sk-local", approved_scope="metadata-v1", request_timeout=2), **changes)
        result = ProcessTelemetry(config)
        self.workers.append(result)
        self.until(lambda: result._ring.ready.value != 0)
        self.assertEqual(result._ring.ready.value, 1)
        return result

    def until(self, predicate):
        end = time.monotonic() + 15
        while not predicate():
            if time.monotonic() >= end:
                self.fail("Controlled telemetry condition did not occur")
            time.sleep(0.01)

    def test_real_sdk_serialization_revision_dedup_and_original_ids(self):
        worker = self.worker()
        self.assertTrue(worker.offer(event()))
        self.until(lambda: worker.stats().exported == 1)
        self.assertTrue(worker.offer(event()))
        self.until(lambda: worker.stats().duplicates == 1)
        self.assertTrue(worker.offer(event(revision=2, occurred_at="2026-12-07T04:00:00Z", usage=TelemetryUsage(15, 8, 2, "measured"))))
        self.until(lambda: worker.stats().exported == 2)
        self.assertTrue(worker.offer(event()))
        self.until(lambda: worker.stats().duplicates == 2)
        self.assertTrue(worker.offer(event(revision=3, identity_at="2026-12-07T03:00:01Z")))
        self.until(lambda: worker.stats().failed == 1)
        self.assertEqual(len(self.requests), 2)
        spans = [body["resourceSpans"][0]["scopeSpans"][0]["spans"][0] for body in self.requests]
        for field in ("spanId", "traceId", "startTimeUnixNano", "endTimeUnixNano"):
            self.assertEqual(spans[0][field], spans[1][field])
        self.assertTrue(worker.close().closed)
        self.assertFalse(worker.offer(event(revision=4)))

    def test_hung_http_and_full_queue_do_not_block_offer_or_shutdown(self):
        self.release.clear()
        worker = self.worker(capacity=1, request_timeout=30)
        self.assertTrue(worker.offer(event()))
        self.assertTrue(self.entered.wait(5))
        self.assertTrue(worker.offer(event(revision=2)))
        start = time.monotonic()
        self.assertFalse(worker.offer(event(revision=3)))
        self.assertLess(time.monotonic() - start, 0.1)
        start = time.monotonic()
        stats = worker.close(0.5)
        self.assertLess(time.monotonic() - start, 0.85)
        self.assertTrue(stats.closed)
        self.assertEqual(stats.dropped, 3)
        self.assertNotIn("devflow-telemetry", [child.name for child in multiprocessing.active_children()])

    def test_authentication_and_rate_limit_have_no_hidden_retry(self):
        for status in (401, 429, 503):
            with self.subTest(status=status):
                self.status = status
                worker = self.worker()
                count = len(self.requests)
                self.assertTrue(worker.offer(event()))
                self.until(lambda: worker.stats().failed == 1)
                self.assertTrue(worker.close().closed)
                self.assertEqual(len(self.requests), count + 1)

    def test_default_request_rate_is_bounded_after_failure(self):
        self.status = 503
        worker = self.worker()
        self.assertTrue(worker.offer(event()))
        self.until(lambda: worker.stats().failed == 1)
        self.assertTrue(worker.offer(event(entity_id="attempt-2", attempt_id="attempt-2")))
        self.until(lambda: worker.stats().failed == 2)
        self.assertEqual(len(self.arrivals), 2)
        self.assertGreaterEqual(self.arrivals[1] - self.arrivals[0], 0.9)
        self.assertTrue(worker.close().closed)

    def test_shutdown_deadline_bounds_pending_rate_limit_wait(self):
        worker = self.worker(min_export_interval=30)
        self.assertTrue(worker.offer(event()))
        self.until(lambda: worker.stats().exported == 1)
        self.assertTrue(worker.offer(event(entity_id="attempt-2", attempt_id="attempt-2")))
        self.until(lambda: worker._ring.head.value == 2)
        start = time.monotonic()
        stats = worker.close(0.5)
        self.assertTrue(stats.closed)
        self.assertLess(time.monotonic() - start, 0.85)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(stats.dropped, 1)

    def test_dead_worker_never_holds_producer_or_business_cleanup(self):
        worker = self.worker()
        worker._ring.lock.acquire()
        try:
            start = time.monotonic()
            self.assertFalse(worker.offer(event()))
            self.assertLess(time.monotonic() - start, 0.1)
            worker._process.terminate()
            worker._process.join(2)
            self.assertFalse(worker.offer(event()))
            self.assertTrue(worker.close(0.5).closed)
        finally:
            worker._ring.lock.release()

    def test_producer_lock_contention_cannot_delay_offer_or_close(self):
        worker = self.worker()
        worker._lock.acquire()
        try:
            start = time.monotonic()
            self.assertFalse(worker.offer(event()))
            self.assertLess(time.monotonic() - start, 0.1)
            self.assertTrue(worker.close(0.5).closed)
        finally:
            worker._lock.release()

    def test_incomplete_close_permanently_stops_acceptance_and_can_retry(self):
        worker = self.worker()
        with patch.object(worker._process, "join"), patch.object(worker._process, "terminate"), \
                patch.object(worker._process, "kill"), patch.object(worker._process, "is_alive", return_value=True):
            self.assertFalse(worker.close(0.1).closed)
            self.assertFalse(worker.offer(event()))
        self.assertTrue(worker.close().closed)

    @unittest.skipUnless(os.name == "nt", "Windows native process lifetime evidence")
    def test_abrupt_parent_exit_ends_original_worker(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel.WaitForSingleObject.restype = ctypes.c_uint32
        kernel.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        code = """
import os, sys, time
from devflow.integrations.telemetry.worker import ProcessTelemetry, TelemetryConfig
worker = ProcessTelemetry(TelemetryConfig(enabled=True, endpoint='https://offline.invalid',
    public_key='pk-offline', secret_key='sk-offline', approved_scope='metadata-v1'))
print(worker._process.pid, flush=True)
end = time.monotonic() + 15
while worker._ring.ready.value == 0 and time.monotonic() < end:
    time.sleep(.01)
print(worker._ring.ready.value, flush=True)
sys.stdin.readline()
os._exit(0)
"""
        parent = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        handle = None
        try:
            pid = int(parent.stdout.readline())
            handle = kernel.OpenProcess(0x100000 | 0x0001, False, pid)
            self.assertTrue(handle)
            self.assertEqual(parent.stdout.readline().strip(), "1")
            parent.communicate("exit\n", timeout=5)
            self.assertEqual(parent.returncode, 0)
            self.assertEqual(kernel.WaitForSingleObject(handle, 5000), 0)
        finally:
            if parent.poll() is None:
                parent.terminate()
            parent.communicate(timeout=5)
            if handle:
                if kernel.WaitForSingleObject(handle, 0) != 0:
                    kernel.TerminateProcess(handle, 1)
                    kernel.WaitForSingleObject(handle, 5000)
                kernel.CloseHandle(handle)
