"""Adversarial metadata boundaries and stable business correlations."""

from dataclasses import replace
import json
import unittest

from devflow.integrations.telemetry.ports import NoopTelemetry, TelemetryEvent
from devflow.runtime.telemetry import (
    MAX_EVENT_BYTES, decode_event, encode_event, event_document, event_id,
    observation_id, project_committed, trace_id, validate_event,
    offer_committed, project_control, project_graph_segment, project_model_attempt,
    project_run, project_tool_call, project_wait,
)


def fact(kind="model", **changes):
    value = {"run_id": "run_original", "kind": kind, "entity_id": "attempt_original",
        "revision": 1, "phase": "completed", "occurred_at": "2026-12-07T00:00:00.000001Z", "identity_at": "2026-12-07T00:00:00Z",
        "parent_kind": "graph", "parent_id": "segment_original", "graph_segment_id": "segment_original",
        "execution_epoch": 3, "node": "request_once", "model_step_id": "step_original",
        "attempt_id": "attempt_original", "provider": "openai", "model": "offline",
        "profile": "openai.responses.v1", "adopted": True,
        "usage": {"input_tokens": 13, "output_tokens": 7, "cached_input_tokens": 2,
                  "measurement_quality": "measured"}}
    value.update(changes)
    return value


class ProjectionTests(unittest.TestCase):
    def test_all_kinds_keep_original_identity_without_inventing_time_or_cost(self):
        samples = [
            {"kind": "run", "entity_id": "run_original", "phase": "succeeded"},
            {"kind": "graph", "entity_id": "segment_original", "graph_segment_id": "segment_original", "phase": "settled"},
            {"kind": "tool", "entity_id": "call_original", "call_id": "call_original", "phase": "succeeded"},
            {"kind": "wait", "entity_id": "wait_original", "wait_id": "wait_original", "phase": "consumed"},
            {"kind": "control", "entity_id": "pause_original", "phase": "paused"},
        ]
        for sample in samples:
            with self.subTest(kind=sample["kind"]):
                event = project_committed({"run_id": "run_original", "revision": 1,
                    "occurred_at": "2026-12-07T00:00:00Z", "identity_at": "2026-12-07T00:00:00Z", **sample})
                self.assertEqual(decode_event(encode_event(event)), event)
                self.assertIsNone(event.duration_ms)
                self.assertIsNone(event.usage)
                self.assertNotIn("cost", event_document(event))

    def test_revision_replaces_absolute_usage_on_same_observation(self):
        original = project_committed(fact())
        correction = project_committed(fact(revision=2, adopted=False,
            usage={"input_tokens": 10, "output_tokens": 5, "cached_input_tokens": 0,
                   "measurement_quality": "measured"}))
        self.assertEqual(observation_id(original.run_id, original.kind, original.entity_id),
                         observation_id(correction.run_id, correction.kind, correction.entity_id))
        self.assertNotEqual(event_id(original), event_id(correction))
        self.assertEqual(correction.usage.input_tokens + correction.usage.output_tokens, 15)
        self.assertEqual(event_id(original), event_id(decode_event(encode_event(original))))
        retry = project_committed(fact(entity_id="attempt_retry", attempt_id="attempt_retry"))
        self.assertNotEqual(observation_id(retry.run_id, retry.kind, retry.entity_id),
                            observation_id(original.run_id, original.kind, original.entity_id))
        self.assertEqual(trace_id(retry.run_id), trace_id(original.run_id))

    def test_snapshot_owns_usage_and_rejects_all_unapproved_content_fields(self):
        source = fact()
        event = project_committed(source)
        source["usage"]["input_tokens"] = 999
        self.assertEqual(event.usage.input_tokens, 13)
        for name in ("prompt", "input", "output", "code", "arguments", "result", "restricted_raw",
                     "continuation", "credential", "path", "cost", "metadata"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                project_committed(fact(**{name: "SECRET_SENTINEL"}))

    def test_ascii_field_limits_reject_paths_credentials_and_free_text(self):
        for name in ("run_id", "entity_id", "node", "provider", "model", "profile"):
            for value in ("x" * 129, "contains spaces", "C:\\private\\source.py", "/private/path", "Bearer secret", "\u4e2d\u6587", "secret\nline"):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    project_committed(fact(**{name: value}))

    def test_malformed_identity_and_unknown_phases_are_rejected(self):
        cases = [dict(revision=True), dict(revision=0), dict(duration_ms=-1), dict(duration_ms=float("nan")),
            dict(execution_epoch=0), dict(phase="response body"), dict(error_code="Error: token secret"),
            dict(occurred_at="2026-12-07T00:00:00+08:00"), dict(occurred_at="2026-02-30T00:00:00Z"),
            dict(parent_id=None), dict(parent_kind="run", parent_id="another_run"),
            dict(attempt_id="different_attempt"), dict(model_step_id=None), dict(adopted=1)]
        for changes in cases:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                project_committed(fact(**changes))

    def test_unknown_usage_stays_unknown_and_budget_charges_are_not_usage(self):
        event = project_committed(fact(usage={"input_tokens": None, "output_tokens": None,
            "cached_input_tokens": None, "measurement_quality": "unknown"}))
        self.assertIsNone(event.usage.input_tokens)
        self.assertIsNone(event.usage.output_tokens)
        for usage in [dict(input_tokens=1, output_tokens=2, cached_input_tokens=2, measurement_quality="measured"),
                      dict(input_tokens=None, output_tokens=2, cached_input_tokens=0, measurement_quality="measured"),
                      dict(input_tokens=True, output_tokens=2, cached_input_tokens=0, measurement_quality="measured"),
                      dict(input_tokens=1, output_tokens=2, cached_input_tokens=0, measurement_quality="measured", charged_tokens=1000)]:
            with self.subTest(usage=usage), self.assertRaises(ValueError):
                project_committed(fact(usage=usage))

    def test_forged_dto_and_non_model_usage_cannot_bypass_projection(self):
        good = project_committed(fact())
        with self.assertRaises(ValueError):
            validate_event(replace(good, phase="raw body"))
        with self.assertRaises(ValueError):
            validate_event(replace(good, kind="tool", call_id=good.entity_id))
        with self.assertRaises(ValueError):
            encode_event(TelemetryEvent("run_original", "run", "run_original", 1,
                "succeeded", "2026-12-07T00:00:00Z", "2026-12-07T00:00:00Z", duration_ms=float("inf")))

    def test_independent_duration_is_never_computed_from_wall_timestamps(self):
        event = project_committed(fact(started_at="2026-12-01T00:00:00Z", ended_at="2026-12-07T00:00:00Z", duration_ms=20))
        self.assertEqual(event.duration_ms, 20)
        self.assertIsNone(project_committed(fact(started_at=event.started_at, ended_at=event.ended_at)).duration_ms)

    def test_wire_limit_and_identity_domains(self):
        with self.assertRaises(ValueError):
            decode_event(b" " * (MAX_EVENT_BYTES + 1))
        with self.assertRaises(ValueError):
            decode_event(json.dumps([fact()]).encode())
        with self.assertRaises(ValueError):
            decode_event(b'{"run_id":"first","run_id":"second"}')
        self.assertRegex(trace_id("run_original"), r"^[a-f0-9]{32}$")
        self.assertRegex(observation_id("run_original", "tool", "same"), r"^[a-f0-9]{16}$")
        self.assertNotEqual(observation_id("run_original", "tool", "same"), observation_id("run_original", "model", "same"))
        self.assertNotEqual(observation_id("run_original", "tool", "same"), observation_id("run_other", "tool", "same"))

    def test_default_sink_is_noop(self):
        sink = NoopTelemetry()
        self.assertFalse(sink.offer(project_committed(fact())))
        self.assertEqual(sink.stats().accepted, 0)
        self.assertTrue(sink.close().closed)
        self.assertTrue(sink.stats().closed)

    def test_projection_selects_only_committed_metadata_and_keeps_fixed_timestamp(self):
        timestamp = "2026-12-07T00:00:00+00:00"
        attempt = {"id": "attempt_original", "run_id": "run_original", "model_step_id": "step_original",
            "execution_epoch": 1, "status": "completed", "reserved_at": timestamp, "started_at": timestamp,
            "local_finished_at": timestamp, "local_retirement_ref": "retirement_original",
            "request": "SECRET_SENTINEL", "result": "SECRET_SENTINEL", "credential_ref": "SECRET_SENTINEL"}
        profile = {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1",
                   "endpoint": "https://SECRET_SENTINEL.invalid"}
        first = project_model_attempt(attempt, profile=profile, usage=fact()["usage"], revision=1,
            occurred_at=timestamp, adopted=True)
        second = project_model_attempt(attempt, profile=profile, usage=fact()["usage"], revision=2,
            occurred_at="2026-12-08T00:00:00Z", adopted=True)
        self.assertEqual(first.identity_at, "2026-12-07T00:00:00.000000Z")
        self.assertEqual(first.identity_at, second.identity_at)
        self.assertNotEqual(first.occurred_at, second.occurred_at)
        self.assertNotIn(b"SECRET_SENTINEL", encode_event(first))
        self.assertIsNone(first.duration_ms)
        attempt["started_at"] = None
        self.assertEqual(project_model_attempt(attempt, profile=profile, usage=fact()["usage"], revision=1,
            occurred_at=timestamp, adopted=False).identity_at, first.identity_at)
        attempt["local_retirement_ref"] = None
        with self.assertRaises(ValueError):
            project_model_attempt(attempt, profile=profile, usage=fact()["usage"], revision=1,
                occurred_at=timestamp, adopted=False)

    def test_other_owner_projections_keep_original_fact_boundaries(self):
        timestamp = "2026-12-07T00:00:00Z"
        shared = {"run_id": "run_original", "execution_epoch": 1, "created_at": timestamp,
                  "request": "SECRET_SENTINEL", "result": "SECRET_SENTINEL"}
        tool = project_tool_call({**shared, "id": "call_original", "status": "succeeded", "adopted": 1,
            "started_at": timestamp, "finished_at": timestamp}, revision=1, occurred_at=timestamp,
            model_step_id="step_original", attempt_id="attempt_original")
        self.assertEqual((tool.parent_kind, tool.parent_id), ("model", "attempt_original"))
        self.assertIsNone(tool.usage)
        run = project_run({**shared, "id": "run_original", "version": 3, "status": "running"}, occurred_at=timestamp)
        self.assertEqual(run.phase, "running")
        graph = project_graph_segment({**shared, "id": "segment_original", "status": "settled",
            "reserved_at": timestamp, "finished_at": timestamp}, revision=1, occurred_at=timestamp)
        self.assertEqual(graph.phase, "settled")
        wait = project_wait({**shared, "id": "wait_original", "call_id": "call_original"},
            revision=3, phase="consumed", occurred_at=timestamp)
        self.assertEqual((wait.parent_kind, wait.parent_id), ("tool", "call_original"))
        control = project_control({**shared, "id": "control_original"}, revision=2,
            phase="paused", occurred_at=timestamp)
        for event in (tool, run, graph, wait, control):
            self.assertNotIn(b"SECRET_SENTINEL", encode_event(event))
        with self.assertRaises(ValueError):
            project_tool_call({**shared, "id": "call_original", "status": "started", "adopted": 0},
                revision=1, occurred_at=timestamp)

    def test_optional_sink_failure_does_not_escape(self):
        class BrokenSink:
            def offer(self, event):
                raise RuntimeError("SECRET_SENTINEL")

        self.assertFalse(offer_committed(BrokenSink(), project_committed(fact())))
