"""Opt-in offline diagnosis of original logical-model preparation.

This is a measurement tool, not a performance acceptance test. It runs one
planner response and cancels the original actor request after preparation.
No timing threshold, production clock or runtime validation is replaced.
"""

import argparse
import asyncio
import cProfile
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import pstats
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from contracts.validation import loads
from tests.integration import test_execution_owner as owner_support
from tests.integration import test_logical_execution_owner as support
from tests.runtime import test_attempt_dispatch as dispatch_support


def function_name(key, root):
    filename, line, name = key
    path = Path(filename)
    if path.is_absolute():
        try:
            filename = path.relative_to(root).as_posix()
        except ValueError:
            filename = path.as_posix()
    return f"{filename}:{line}:{name}"


def profile_summary(profile, root):
    stats = pstats.Stats(profile)
    ranked = sorted(stats.stats.items(), key=lambda item: item[1][3], reverse=True)
    return [{"function": function_name(key, root), "primitive_calls": value[0],
             "total_calls": value[1], "self_seconds": value[2], "cumulative_seconds": value[3]}
            for key, value in ranked[:40]]


def source_snapshot():
    head = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True).stdout.strip().decode("ascii")
    diff = subprocess.run(["git", "diff", "--no-ext-diff", "--binary", "HEAD", "--",
                           "backend/src", "contracts", "tests"], check=True, capture_output=True).stdout
    return {"baseline": head, "tracked_source_diff_sha256": sha256(diff).hexdigest(),
            "tracked_source_clean": not diff, "probe_sha256": sha256(Path(__file__).read_bytes()).hexdigest()}


async def drain_notification(thread, delivered):
    async def finish():
        await asyncio.to_thread(thread.join)
        await delivered

    task = asyncio.create_task(finish())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    task.result()
    return cancelled


@unittest.skipUnless(os.name == "nt", "Original Windows backend owner is required")
class PreparationProbe(unittest.IsolatedAsyncioTestCase):
    output = None
    profiling = False
    report = None

    async def asyncSetUp(self):
        self.f = support.LogicalExecutionOwnerTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        await self.f.asyncSetUp()
        self.actor_entered = asyncio.Event()
        self.actor_cancelled = asyncio.Event()
        self.release_actor = asyncio.Event()
        self.addAsyncCleanup(self.release_blocked_request)
        self.preparations = []
        self.f.transport = self.transport

    async def release_blocked_request(self):
        self.release_actor.set()

    def transport(self, spec):
        f = self.f

        async def handle(request):
            f.http_requests.append(request)
            role = spec.document()["role"]
            if role == "actor":
                self.actor_entered.set()
                try:
                    await self.release_actor.wait()
                except asyncio.CancelledError:
                    self.actor_cancelled.set()
                    raise
                raise AssertionError("Probe must cancel before an actor response")
            self.assertEqual(role, "planner")
            return f.response(spec, request)

        transport = owner_support.RetainedTransport(handle)
        transport.release_close.set()
        f.transports.append(transport)
        return transport

    async def measured_prepare(self, original, identity, request):
        loop = asyncio.get_running_loop()
        delivered = loop.create_future()
        sample = {"role": request.role, "profiled": self.profiling}
        returned = False

        def receive():
            sample["notification_handled_at"] = time.perf_counter()
            sample["callback_before_prepare_return"] = not returned
            if not delivered.done():
                delivered.set_result(None)

        def notify():
            sample["notification_posted_at"] = time.perf_counter()
            loop.call_soon_threadsafe(receive)

        timer = threading.Timer(0.01, notify)
        timer.start()
        profile = cProfile.Profile() if self.profiling else None
        wall, cpu = time.perf_counter(), time.thread_time()
        if profile is not None:
            profile.enable()
        try:
            result = await original(identity, request)
        finally:
            if profile is not None:
                profile.disable()
            sample["wall_seconds"] = time.perf_counter() - wall
            sample["loop_thread_cpu_seconds"] = time.thread_time() - cpu
            returned = True
            # Retain the actual posting thread and its callback before teardown.
            cancelled = await drain_notification(timer, delivered)
            sample["notification_delay_seconds"] = (
                sample.pop("notification_handled_at") - sample.pop("notification_posted_at"))
            if profile is not None:
                profile.dump_stats(str(self.output / f"{len(self.preparations)}-{request.role}.prof"))
                sample["cumulative_functions"] = profile_summary(profile, Path.cwd())
            self.preparations.append(sample)
        if cancelled:
            raise asyncio.CancelledError()
        return result

    async def test_original_preparation_and_cancelled_owner(self):
        f = self.f
        owner = f.build()
        original = owner.runtime.prepare_logical_model_step

        async def measured(identity, request):
            return await self.measured_prepare(original, identity, request)

        with patch.object(owner.runtime, "prepare_logical_model_step", new=measured):
            driver = owner.start(f.run["id"])
            await asyncio.wait_for(self.actor_entered.wait(), 600)
            self.assertEqual([sample["role"] for sample in self.preparations], ["planner", "actor"])
            self.assertEqual([role for role, _ in f.requests], ["planner"])
            self.assertEqual((len(f.http_requests), len(f.credential_reads)), (2, 2))
            attempts = f.rows("model_attempts")
            self.assertEqual([row["status"] for row in attempts], ["completed", "requesting"])
            self.assertTrue(attempts[0]["local_retirement_ref"])
            current = f.runs.get(f.run["id"])
            cancellation_started = time.perf_counter()
            driver.cancellation.request_cancel(driver.identity, expected_run_version=current["version"],
                                               idempotency_key="responsiveness-probe-cancel")
            driver.notify()
            outcome = await asyncio.wait_for(driver.wait(), 120)
            cancellation_seconds = time.perf_counter() - cancellation_started
        self.assertEqual((outcome.status, outcome.reason), ("cancelled", None))
        self.assertTrue(self.actor_cancelled.is_set())
        self.assertEqual([transport.close_count for transport in f.transports], [1, 1])
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertEqual(len(f.rows("model_steps")), 2)
        self.assertTrue(all(row["local_retirement_ref"] for row in f.rows("model_attempts")))
        finished, = [loads(row["payload"]) for row in f.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual((finished["status"], finished["validation_status"]), ("cancelled", "not_run"))
        self.assertTrue(await owner.release_terminal(f.run["id"], timeout=30))
        self.assertEqual((len(f.http_requests), len(f.credential_reads)), (2, 2))
        type(self).report = {"preparations": self.preparations, "physical_fixture_requests": 2,
            "fixture_responses": 1, "original_http_closes": [1, 1], "terminal_status": "cancelled",
            "validation_status": "not_run", "workspace_claim_released": True,
            "cancellation_after_preparation_seconds": cancellation_seconds,
            "public_control_latency_measured": False, "performance_acceptance": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New local evidence directory")
    parser.add_argument("--profile", action="store_true", help="Also record cProfile; affects measured timing")
    options = parser.parse_args()
    options.output.mkdir(parents=True, exist_ok=False)
    PreparationProbe.output, PreparationProbe.profiling = options.output.resolve(), options.profile
    source_before = source_snapshot()
    dispatch_support.setUpModule()
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([
        PreparationProbe("test_original_preparation_and_cancelled_owner")]))
    source_after = source_snapshot()
    source_unchanged = source_before == source_after
    report = {"format": "devflow.prepare-responsiveness-probe.v1",
        "source_before": source_before, "source_after": source_after,
        "source_binding_unchanged": source_unchanged,
        "packages": {name: version(name) for name in ("langgraph", "langgraph-checkpoint-sqlite",
            "jsonschema", "langchain-openai", "langchain-deepseek")},
        "profiled": options.profile, "elapsed_seconds": time.perf_counter() - started,
        "tests_run": result.testsRun, "skipped": len(result.skipped),
        "passed": result.wasSuccessful() and not result.skipped and source_unchanged,
        "evidence": PreparationProbe.report}
    (options.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
