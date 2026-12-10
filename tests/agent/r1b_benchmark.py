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
from tests.models.test_logical_owner_success import DeepSeekLogicalOwnerSuccessTests, setUpModule


def source_snapshot():
    root = Path(__file__).resolve().parents[2]
    backend = root / "backend" / "src"
    if not Path(RunDriver._run.__code__.co_filename).resolve().is_relative_to(backend):
        raise RuntimeError("Benchmark must import DevFlow from the measured source tree")
    digest = sha256()
    for directory in (backend, root / "backend" / "migrations", root / "contracts", root / "tests"):
        for path in sorted(directory.rglob("*")):
            if path.is_file() and path.suffix in {".py", ".json", ".sql"}:
                digest.update(path.relative_to(root).as_posix().encode() + b"\0")
                digest.update(sha256(path.read_bytes()).digest())
    return {"source_tree_sha256": digest.hexdigest()}


def lag_summary(delays):
    ordered = sorted(max(0.0, delay) for delay in delays)
    return {"count": len(ordered), "max": max(ordered, default=0),
        **{label: ordered[int((len(ordered) - 1) * quantile)] if ordered else None
           for label, quantile in (("p50", .5), ("p95", .95), ("p99", .99))}}


def http_scenario(report, *, debug):
    from tests.models.test_logical_http_success import LogicalHttpSuccessTests

    class Benchmark(LogicalHttpSuccessTests):
        def _setupAsyncioRunner(self):
            self._asyncioRunner = asyncio.Runner(debug=debug)

        async def test_benchmark(self):
            self.ready_timer_start = perf_counter()
            self.send = None
            self.run_id = None
            self.delays = []
            self.timer = None
            report["sends"] = []
            try:
                await self.test_default_logical_http_generation_reaches_original_formal_success()
            finally:
                if self.timer is not None:
                    self.timer.cancel()
                report["requests"] = [role for role, _ in self.requests]
                report["closed_transports"] = [transport.close_count for transport in self.transports]

        def listening(self, *args, **kwargs):
            report["bootstrap_and_fixture_seconds"] = perf_counter() - self.ready_timer_start
            super().listening(*args, **kwargs)

        def heartbeat(self, due):
            loop = asyncio.get_running_loop()
            observed = loop.time()
            self.delays.append(observed - due)
            due = observed + .01
            self.timer = loop.call_at(due, self.heartbeat, due)

        async def exchange(self, method, route, body=None, *, expected=200):
            started = perf_counter()
            if route == "/desktop-generation/v2/prepare" and self.send is None:
                self.send = started
                self.timing = {"interleaved_fixture_steps": bool(report["sends"]), "prepare_seconds": []}
                report["sends"].append(self.timing)
                loop = asyncio.get_running_loop()
                due = loop.time() + .01
                self.delays.clear()
                self.timer = loop.call_at(due, self.heartbeat, due)
            result = await super().exchange(method, route, body, expected=expected)
            if route == "/desktop-generation/v2/prepare":
                self.timing["prepare_seconds"].append(perf_counter() - started)
            if route == "/desktop-generation/v2/confirm":
                self.timing["confirm_seconds"] = perf_counter() - started
                self.timing["send_to_confirm_seconds"] = perf_counter() - self.send
                self.run_id = result["run"]["id"]
            return result

        async def finished_event(self, route):
            events = await super().finished_event(route)
            if self.run_id is not None and route.endswith("/" + self.run_id):
                self.timing["send_to_terminal_sse_seconds"] = perf_counter() - self.send
                self.delays.append(asyncio.get_running_loop().time() - self.timer.when())
                self.timing["loop_lag_seconds"] = lag_summary(self.delays)
                self.timer.cancel()
                self.timer = self.run_id = self.send = None
            return events

    return Benchmark("test_benchmark")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--profile", action="store_true", help="Diagnostic spans; never acceptance timing")
    mode.add_argument("--http", action="store_true", help="Measure real authenticated local prepare, confirm and terminal SSE")
    parser.add_argument("--debug", action="store_true", help="Match IsolatedAsyncioTestCase debug mode")
    options = parser.parse_args()
    options.output.mkdir(parents=True, exist_ok=False)
    before = source_snapshot()
    report = {"source_before": before, "benchmark_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "python": platform.python_version(), "platform": platform.platform(), "cpus": os.cpu_count(),
        "profiled": options.profile, "asyncio_debug": options.debug,
        "scope": ("Authenticated HTTP prepare to terminal SSE on an already-listening backend. "
                  "The original four-response send is followed by the existing second-turn history scenario."
                  if options.http else "Internal Owner entry to driver terminal outcome, with the original four responses and assertions."),
        "configured_model_wait_seconds": 0,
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
                    report["loop_lag_seconds"] = lag_summary(observed - due for due, observed in delays)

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
    scenario = http_scenario(report, debug=options.debug) if options.http else Benchmark("test_benchmark")
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([scenario]))
    report["runner_seconds"] = perf_counter() - started
    report["functional_passed"] = result.wasSuccessful() and not result.skipped
    report["source_after"] = source_snapshot()
    report["source_unchanged"] = report["source_after"] == before
    if attribution:
        report["attribution"] = attribution.report()
    (options.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items()
                      if key not in {"applied_migrations", "attribution", "graph_spans"}}))
    return 0 if report["functional_passed"] and report["source_unchanged"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
