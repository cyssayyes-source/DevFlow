"""Offline four-response benchmark; profiling is separate from acceptance timing."""

import argparse
import asyncio
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from time import perf_counter, process_time
import unittest
from unittest.mock import patch

from devflow.runtime.run_driver import RunDriver
from devflow.runtime.execution_owner import AgentExecutionOwner
from devflow.runtime.finalization import RunFinalizer
from tests.agent.prepare_responsiveness_probe import source_snapshot
from tests.models.test_logical_owner_success import DeepSeekLogicalOwnerSuccessTests, setUpModule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profile", action="store_true", help="Diagnostic spans; never acceptance timing")
    parser.add_argument("--debug", action="store_true", help="Match IsolatedAsyncioTestCase debug mode")
    options = parser.parse_args()
    options.output.mkdir(parents=True, exist_ok=False)
    before = source_snapshot()
    report = {"source_before": before, "benchmark_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "python": platform.python_version(), "platform": platform.platform(), "cpus": os.cpu_count(),
        "profiled": options.profile, "asyncio_debug": options.debug,
        "scope": "Internal Owner entry to driver terminal outcome, with the original four responses and assertions. "
                 "No model/network delay. Public send feedback is outside this fixture.",
        "host_load": "Not controlled; no concurrent test/build launched by this benchmark."}
    attribution = None
    if options.profile:
        from tests.agent.r1b_attribution import Attribution
        attribution = Attribution()

    class Benchmark(DeepSeekLogicalOwnerSuccessTests):
        def _setupAsyncioRunner(self):
            self._asyncioRunner = asyncio.Runner(debug=options.debug)

        async def asyncSetUp(self):
            started = perf_counter()
            await super().asyncSetUp()
            report["setup_seconds"] = perf_counter() - started
            with self.f.db.snapshot() as db:
                report["applied_migrations"] = [dict(row) for row in db.execute(
                    "SELECT version, name, checksum FROM schema_migrations ORDER BY version")]

        async def test_benchmark(self):
            original_run, original_start = RunDriver._run, AgentExecutionOwner.start
            original_complete = RunFinalizer.complete
            loop = asyncio.get_running_loop()
            submission = None
            graph_spans = []
            delays = []
            timer = None
            heartbeat_interval = .01

            def heartbeat(due):
                nonlocal timer
                observed = loop.time()
                delays.append((due, observed))
                due = observed + heartbeat_interval
                timer = loop.call_at(due, heartbeat, due)

            async def measured_graph_call(original, label, *args, **kwargs):
                started = perf_counter()
                try:
                    return await original(*args, **kwargs)
                finally:
                    graph_spans.append({"operation": label, "seconds": perf_counter() - started})

            def measured_start(owner, run_id):
                nonlocal submission, timer
                started = perf_counter()
                if submission is None:
                    submission = started
                    due = loop.time() + heartbeat_interval
                    timer = loop.call_at(due, heartbeat, due)
                try:
                    return original_start(owner, run_id)
                finally:
                    report.setdefault("owner_start_seconds", []).append(perf_counter() - started)

            async def measured_complete(finalizer, *args, **kwargs):
                start = loop.time()
                try:
                    return await original_complete(finalizer, *args, **kwargs)
                finally:
                    end = loop.time()
                    pending = end - timer.when() if timer is not None and start <= timer.when() <= end else 0.0
                    report.setdefault("finalization", []).append({"seconds": end - start,
                        "loop_lag_max_seconds": max(pending, max((observed - due for due, observed in delays
                            if start <= due <= end), default=0.0))})

            async def measured_run(driver):
                started, cpu = perf_counter(), process_time()
                try:
                    with attribution.instrument() if attribution else nullcontext():
                        return await original_run(driver)
                finally:
                    report["driver_seconds"] = perf_counter() - started
                    report["driver_cpu_seconds"] = process_time() - cpu
                    report["submission_to_terminal_seconds"] = perf_counter() - submission
                    report["graph_spans"] = graph_spans
                    if timer is not None:
                        delays.append((timer.when(), loop.time()))
                        timer.cancel()
                    ordered = sorted(max(0.0, observed - due) for due, observed in delays)
                    report["loop_lag_seconds"] = {"count": len(ordered), "max": max(ordered, default=0),
                        **{label: ordered[min(len(ordered) - 1, int((len(ordered) - 1) * q))]
                           if ordered else None for label, q in (("p50", .5), ("p95", .95), ("p99", .99))}}

            started = perf_counter()
            from langgraph.graph.state import CompiledStateGraph
            original_ainvoke, original_aupdate, original_aget = (
                CompiledStateGraph.ainvoke, CompiledStateGraph.aupdate_state, CompiledStateGraph.aget_state)

            async def ainvoke(graph, *args, **kwargs):
                return await measured_graph_call(original_ainvoke.__get__(graph, type(graph)), "ainvoke", *args, **kwargs)

            async def aupdate(graph, *args, **kwargs):
                return await measured_graph_call(original_aupdate.__get__(graph, type(graph)), "aupdate_state", *args, **kwargs)

            async def aget(graph, *args, **kwargs):
                return await measured_graph_call(original_aget.__get__(graph, type(graph)), "aget_state", *args, **kwargs)

            with patch.object(RunDriver, "_run", measured_run), patch.object(AgentExecutionOwner, "start", measured_start), \
                    patch.object(RunFinalizer, "complete", measured_complete), \
                    patch.object(CompiledStateGraph, "ainvoke", ainvoke), \
                    patch.object(CompiledStateGraph, "aupdate_state", aupdate), \
                    patch.object(CompiledStateGraph, "aget_state", aget):
                await self.test_last_logical_report_preserves_stream_originals_and_unique_terminal_result()
            report["test_body_seconds"] = perf_counter() - started
            report["requests"] = [role for role, _ in self.f.requests]
            report["closed_transports"] = [transport.close_count for transport in self.f.transports]

    started = perf_counter()
    setUpModule()
    report["module_setup_seconds"] = perf_counter() - started
    started = perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([Benchmark("test_benchmark")]))
    report["runner_seconds"] = perf_counter() - started
    report["functional_passed"] = result.wasSuccessful() and not result.skipped
    report["source_after"] = source_snapshot()
    report["source_unchanged"] = report["source_after"] == before
    if attribution:
        report["attribution"] = attribution.report()
    (options.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items()
                      if key not in {"applied_migrations", "attribution", "graph_spans"}}))
    return 0 if report["functional_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
