"""Repeat a fixed workspace-memory task through the authenticated desktop backend."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter
from traceback import extract_tb
from unittest import TestResult
from unittest.mock import patch

import httpx

from contracts.desktop_v1 import desktop_to_json
from contracts.validation import loads
from devflow.bootstrap import run_desktop
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.memory.context_source import WorkspaceExperienceSource
from devflow.runtime.models import ModelGateway
from devflow.tools.validation import canonical_bytes
from tests.agent.r1b_benchmark import lag_summary, source_snapshot
from tests.api.test_desktop import startup
from tests.models.live_probe import read_probe_secret
from tests.models.streaming_fixtures import WireStream, event
from tests.models.test_logical_http_success import LogicalHttpSuccessTests


SELECTOR = "test_math.CalculatorTests.test_handles_signed_totals"
FILE = "testing.txt"
FILE_BODY = f"Signed totals regression\nUnittest selector: {SELECTOR}\n"
TASK = ("Find the unittest selector for the signed totals regression in this workspace. "
        "Use project evidence as needed. Return only the fully qualified selector, "
        "without Markdown. Do not modify files or run commands.")
PLAN_FIRST = (" If your current context is sufficient, answer directly. If you need to inspect the project, "
              "first propose a one-step plan for the actor to read testing.txt. "
              "Do not issue native tool calls as the planner.")
LESSON = f"The selector for the signed totals regression is {SELECTOR}."
ENDPOINT = "https://api.deepseek.com"
MAX_TRIAL_LOOPS = 6
MAX_TRIAL_REQUESTS = 12
MAX_TRIAL_SECONDS = 180


def digest(value):
    return sha256(canonical_bytes(value)).hexdigest()


class EvalResult(TestResult):
    """Keep enough diagnostic location without serializing request data."""

    def __init__(self):
        super().__init__()
        self.diagnostics = []

    def _record(self, destination, test, error):
        frames = extract_tb(error[2])
        location = next((frame for frame in reversed(frames) if frame.filename == __file__), frames[-1])
        diagnostic = {"type": error[0].__name__, "function": location.name, "line": location.lineno}
        self.diagnostics.append(diagnostic)
        destination.append((test, diagnostic["type"]))

    def addError(self, test, err):
        self._record(self.errors, test, err)

    def addFailure(self, test, err):
        self._record(self.failures, test, err)


class RecordingTransport(httpx.AsyncBaseTransport):
    def __init__(self, run_id, role, inner, record):
        self.run_id, self.role, self.inner, self.record = run_id, role, inner, record

    async def handle_async_request(self, request):
        body = await request.aread()
        observation = self.record(self.run_id, self.role, body)
        started = perf_counter()
        try:
            response = await self.inner.handle_async_request(request)
            observation["http_status"] = response.status_code
            return response
        except httpx.HTTPError as error:
            observation["transport_error"] = type(error).__name__
            raise
        finally:
            observation["http_headers_seconds"] = perf_counter() - started

    async def aclose(self):
        await self.inner.aclose()


class RecallEval(LogicalHttpSuccessTests):
    def __init__(self, options, report):
        super().__init__("evaluate")
        self.options, self.report = options, report
        self.live = options.live
        self.trial = None
        self.task = TASK + PLAN_FIRST if options.plan_first else TASK

    def _setupAsyncioRunner(self):
        self._asyncioRunner = asyncio.Runner(debug=False)

    async def start_backend(self, enabled):
        self.ready.clear()
        with patch("devflow.bootstrap.write_listening_pipe", self.listening):
            self.boot = asyncio.create_task(run_desktop(self.data, desktop_to_json("StartupRequest", startup(
                required_capabilities=["desktop-profiles.v2", "desktop-generation.v2",
                                       "logical-observation.v1", "memory-candidates.v1"])),
                logical_agent=True, memory_recall=enabled, http_transport_factory=self.transport))
            await asyncio.wait_for(self.ready.wait(), 60)
        self.instance = {"instance_id": self.binding["instance_id"]}

    async def stop_backend(self):
        self.boot.cancel()
        with suppress(asyncio.CancelledError):
            await self.boot
        self.boot = None

    async def register_model(self, name, model, endpoint):
        await self.exchange("POST", "/desktop-profiles/v2/register", self.instance | {
            "idempotency_key": name, "proposal": {"config_id": name, "expected_version": None,
                "provider_id": "deepseek", "endpoint": endpoint, "credential_ref": "opaque",
                "model_id": model, "thinking": True, "streaming": True}})

    async def new_session(self, title):
        return (await self.exchange("POST", "/api/v2/sessions",
            {"workspace_id": self.workspace_id, "title": title}, expected=201))["id"]

    async def send(self, key, session_id, text, *, model, configuration, loops):
        prepared = await self.exchange("POST", "/desktop-generation/v2/prepare", self.instance | {
            "contract_version": "desktop-generation.v2", "session_id": session_id,
            "idempotency_key": key, "confirmation_scope": "original_main_send",
            "request": {"contract_version": "logical-run.v1", "text": text,
                "source_message_ids": [], "execution_mode": "controlled_local",
                "execution_limits": {"mode": "loop_only.v1", "max_loops": loops},
                "model": {"provider_id": "deepseek", "api_profile": "deepseek.chat-completions.v1",
                          "model_id": model, "configuration_ref": configuration}}})
        started = await self.exchange("POST", "/desktop-generation/v2/confirm", self.instance | {
            "intent": prepared["intent"], "confirmation_id": key, "secret": self.secret})
        run_id = started["run"]["id"]
        if self.trial is not None:
            self.trial["run_id"] = run_id
        route = "/logical-observation/v1/runs/" + run_id
        events = await self.finished_event(route)
        return run_id, events[-1]["payload"]

    async def memory(self, operation, **fields):
        return await self.exchange("POST", "/memory/v1/" + operation, self.instance | {
            "scope": "workspace", "workspace_id": self.workspace_id, **fields})

    async def seed(self):
        await self.register_model("seed", "offline", "https://example.invalid/v1")
        self.workspace_id = (await self.exchange("POST", "/api/v2/workspaces",
            {"name": "Recall evaluation", "root": str(self.workspace)}, expected=201))["id"]
        session_id = await self.new_session("Earlier attempt")
        run_id, terminal = await self.send("seed", session_id,
            "Find the signed totals unittest selector. Check the project test notes.", model="offline",
            configuration="seed", loops=1)
        self.assertEqual(terminal["status"], "succeeded")
        candidate = (await self.memory("candidate-propose", run_id=run_id, user_intent=True, source_paths=[FILE],
            details={"title": "Signed totals unittest selector", "content": LESSON,
                     "keywords": "signed totals unittest selector",
                     "applies_when": "When the signed totals regression still uses the documented selector."}))["candidate"]
        self.assertEqual(candidate["source"]["result_message_id"], terminal["result_message_id"])
        self.assertEqual((await self.memory("search", query="unittest"))["records"], [])
        record = (await self.memory("candidate-review", candidate_id=candidate["id"],
            action="accept", idempotency_key="accept-seed", user_intent=True))["record"]
        self.report["origin_status"] = candidate["source"]["run_status"]
        self.expected_source = "memory_reference_" + record["memory_id"].removeprefix("memory_")
        self.report["confirmed_revision"] = record["revision"]

    def transport(self, spec):
        document = spec.document()
        if self.trial is None:
            return httpx.MockTransport(self.fixed_response)
        inner = (httpx.AsyncHTTPTransport(retries=0, trust_env=False) if self.live
                 else httpx.MockTransport(self.fixed_response))
        return RecordingTransport(document["run_id"], document["role"], inner, self.record_request)

    def fixed_response(self, request):
        payload = {"kind": "final_report", "report": SELECTOR, "evidence_ids": []}
        base = {"id": "recall_fixed", "model": "offline", "object": "chat.completion.chunk"}
        frames = [event({**base, "choices": [{"index": 0, "delta": {"role": "assistant",
            "content": canonical_bytes(payload).decode(), "reasoning_content": "offline reasoning"}, "finish_reason": None}]}),
            event({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}),
            event({**base, "choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 7}}), event("[DONE]")]
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(frames))

    def record_request(self, run_id, role, wire):
        self.assertIsNotNone(self.trial)
        if len(self.trial["requests"]) >= MAX_TRIAL_REQUESTS:
            raise RuntimeError("Physical request limit reached")
        body = loads(wire)
        messages = body["messages"]
        references = []
        for message in messages:
            content = message.get("content")
            if isinstance(content, str) and content.startswith("Historical workspace experience. "):
                references.append(loads(content.split("\n", 1)[1])["source"]["source_id"])
        observation = {"run_id": run_id, "role": role, "bytes": len(wire),
            "system_sha256": digest([message for message in messages if message["role"] == "system"]),
            "tools_sha256": digest(body.get("tools", [])),
            "reference_count": len(references), "relevant_references": references.count(self.expected_source)}
        self.trial["requests"].append(observation)
        return observation

    def observe_sql(self, db, *, readonly=False):
        connection = self.connect(db, readonly=readonly)
        if db.path == self.db.path:
            connection.set_trace_callback(self.count_sql)
        return connection

    def count_sql(self, statement):
        trial = self.trial
        if trial is not None:
            trial["activity"]["business_sql_statements"] += 1
            if any(name in statement for name in ("memory_records", "memory_candidates", "memory_scope_settings")):
                trial["activity"]["memory_sql_statements"] += 1

    def observe_selection(self, original, source, *args, **kwargs):
        started = perf_counter()
        try:
            return original(source, *args, **kwargs)
        finally:
            if self.trial is not None:
                self.trial["selection_seconds"].append(perf_counter() - started)

    async def measure(self, key, enabled):
        session_id = await self.new_session(key)
        measured = {"recall_enabled": enabled, "requests": [], "selection_seconds": [], "provider_errors": [], "activity": Counter({
            "business_sql_statements": 0, "memory_sql_statements": 0, "json_decodes": 0})}
        self.report["trials"].append(measured)
        loop, lag = asyncio.get_running_loop(), []
        timer = None

        def heartbeat(due):
            nonlocal timer
            observed = loop.time()
            lag.append(observed - due)
            due = observed + .01
            timer = loop.call_at(due, heartbeat, due)

        due = loop.time() + .01
        timer = loop.call_at(due, heartbeat, due)
        start = perf_counter()
        self.trial = measured
        terminal = None
        try:
            async with asyncio.timeout(MAX_TRIAL_SECONDS):
                run_id, terminal = await self.send(key, session_id, self.task, model=self.options.model,
                    configuration="evaluation", loops=MAX_TRIAL_LOOPS)
        except (AssertionError, TimeoutError) as error:
            if not self.live or "run_id" not in measured:
                raise
            run_id = measured["run_id"]
            with self.db.snapshot() as reader:
                status = reader.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0]
            if isinstance(error, AssertionError) and status != "recovering":
                raise
            measured["observation_error"] = "run_recovering" if status == "recovering" else "terminal_timeout"
        finally:
            self.trial = None
            measured["send_to_observation_seconds"] = perf_counter() - start
            if terminal is not None:
                measured["send_to_terminal_seconds"] = measured["send_to_observation_seconds"]
            lag.append(loop.time() - timer.when())
            timer.cancel()
            measured["loop_lag_seconds"] = lag_summary(lag)
        self.assertTrue(all(request["run_id"] == run_id for request in measured["requests"]))
        self.assertTrue(all(request["reference_count"] == request["relevant_references"]
                            for request in measured["requests"]))
        self.assertEqual(bool(sum(request["reference_count"] for request in measured["requests"])), enabled)
        if not enabled:
            self.assertEqual((measured["activity"]["memory_sql_statements"], measured["selection_seconds"]), (0, []))
        with self.db.snapshot() as reader:
            attempts = reader.execute("SELECT status,error_code,usage FROM model_attempts WHERE run_id=? ORDER BY rowid",
                                      (run_id,)).fetchall()
            assemblies = reader.execute("SELECT manifest FROM generic_context_assemblies WHERE run_id=?",
                                        (run_id,)).fetchall()
            run = reader.execute("SELECT status,stop_reason FROM runs WHERE id=?", (run_id,)).fetchone()
            measured["tool_calls"] = reader.execute("SELECT count(*) FROM tool_calls WHERE run_id=?", (run_id,)).fetchone()[0]
        measured["usage"] = [loads(row["usage"]) if row["usage"] is not None else None for row in attempts]
        measured["attempt_outcomes"] = [{"status": row["status"], "error_code": row["error_code"]} for row in attempts]
        measured["input_measurements"] = [loads(row[0])["measurement"] for row in assemblies]
        measured["memory_precision"] = self.precision(measured["requests"])
        measured["run_status"] = run["status"]
        measured["stop_reason"] = run["stop_reason"]
        measured["terminal_status"] = terminal["status"] if terminal else None
        answer = await self.read_answer(run_id, session_id, terminal)
        measured["exact_selector"] = answer == SELECTOR
        measured["selector_present"] = SELECTOR in answer
        if not self.live:
            self.assertTrue(measured["exact_selector"])
        return terminal is not None

    @staticmethod
    def precision(requests):
        returned = sum(request["reference_count"] for request in requests)
        return sum(request["relevant_references"] for request in requests) / returned if returned else None

    async def read_answer(self, run_id, session_id, terminal):
        if terminal is None or terminal["status"] != "succeeded":
            return ""
        messages = await self.exchange("GET", f"/api/v2/sessions/{session_id}/messages?limit=50")
        result, = [item for item in messages["items"] if item["id"] == terminal["result_message_id"]]
        projection = await self.exchange("GET", f"/desktop/v1/runs/{run_id}/projections/{result['content_ref']}"
            f"?sha256={result['content_hash']}&offset=0&limit=4096")
        return projection["text"].strip()

    async def evaluate(self):
        (self.workspace / FILE).write_bytes(FILE_BODY.encode())
        self.connect = SqliteDatabase._connect
        decode = json.JSONDecoder.decode
        select = WorkspaceExperienceSource.select
        task_result = ModelGateway._task_result

        def connected(db, *, readonly=False):
            return self.observe_sql(db, readonly=readonly)

        def counted(decoder, *args, **kwargs):
            if self.trial is not None:
                self.trial["activity"]["json_decodes"] += 1
            return decode(decoder, *args, **kwargs)

        def selected(source, *args, **kwargs):
            return self.observe_selection(select, source, *args, **kwargs)

        def result(gateway, task, request, cancelled, timed_out):
            if self.trial is not None and not task.cancelled():
                error = task.exception()
                if error is not None:
                    frames = extract_tb(error.__traceback__)
                    self.trial["provider_errors"].append({"type": type(error).__name__,
                        "trace": [{"file": Path(frame.filename).name, "function": frame.name,
                                   "line": frame.lineno} for frame in frames[-5:]]})
            return task_result(gateway, task, request, cancelled, timed_out)

        with (patch.object(SqliteDatabase, "_connect", connected),
              patch.object(json.JSONDecoder, "decode", counted),
              patch.object(WorkspaceExperienceSource, "select", selected),
              patch.object(ModelGateway, "_task_result", result)):
            await self.start_backend(False)
            await self.seed()
            if self.live:
                self.secret = read_probe_secret(self.options.credential_file, "deepseek")
            await self.register_model("evaluation", self.options.model,
                                      ENDPOINT if self.live else "https://example.invalid/v1")
            current = False
            for pair in range(self.options.pairs):
                for enabled in (bool(pair % 2), not bool(pair % 2)):
                    if enabled != current:
                        await self.stop_backend()
                        await self.start_backend(enabled)
                        current = enabled
                    terminal = await self.measure(f"pair-{pair + 1}-{int(enabled)}", enabled)
                    if not terminal:
                        await self.stop_backend()
                        await self.start_backend(enabled)
            self.assertEqual(len({(trial["requests"][0]["system_sha256"], trial["requests"][0]["tools_sha256"])
                                  for trial in self.report["trials"]}), 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pairs", type=int, choices=range(1, 4), default=3)
    parser.add_argument("--live", action="store_true", help="Use the paid DeepSeek endpoint")
    parser.add_argument("--model", default=None)
    parser.add_argument("--credential-file", type=Path)
    parser.add_argument("--plan-first", action="store_true", help="Ask the planner to delegate any file reads")
    options = parser.parse_args()
    if options.live != (options.credential_file is not None) or options.model is not None and not options.live:
        parser.error("Live mode requires --live and --credential-file. --model only applies to live mode.")
    if os.name != "nt":
        parser.error("The original Windows Workspace runtime is required.")
    options.model = options.model or ("deepseek-flash" if options.live else "offline")
    options.output.mkdir(parents=True, exist_ok=False)
    report = {"provider": "deepseek", "model": options.model, "live": options.live,
        "pairs": options.pairs, "plan_first": options.plan_first, "source_before": source_snapshot(),
        "task_sha256": digest(TASK + PLAN_FIRST if options.plan_first else TASK),
        "workspace_fixture_sha256": sha256(FILE_BODY.encode()).hexdigest(), "trials": [],
        "max_trial_loops": MAX_TRIAL_LOOPS, "max_trial_physical_requests": MAX_TRIAL_REQUESTS,
        "usage_source": "provider_reported" if options.live else "scripted_fixture",
        "instrumentation": "Send-to-terminal SSE includes local HTTP and in-process SQL/JSON/loop instrumentation."}
    result = EvalResult()
    RecallEval(options, report).run(result)
    report["source_after"] = source_snapshot()
    report["completed"] = result.wasSuccessful() and report["source_before"] == report["source_after"]
    report["errors"] = len(result.errors)
    report["assertion_failures"] = len(result.failures)
    report["diagnostics"] = result.diagnostics
    for diagnostic in result.diagnostics:
        print(f"{diagnostic['type']} in {diagnostic['function']} at line {diagnostic['line']}", file=sys.stderr)
    (options.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Evaluation complete." if report["completed"] else "Evaluation incomplete. See report.json.")
    return 0 if report["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
