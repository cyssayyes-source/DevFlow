"""Offline guards for the explicitly invoked live acceptance script."""

import importlib.util
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest


@unittest.skipUnless(importlib.util.find_spec("langfuse"), "Optional Langfuse SDK required")
class LiveTargetGuards(unittest.TestCase):
    def setUp(self):
        from tests.integrations.telemetry import live_target
        from tests.integrations.telemetry.test_sdk import model_event
        self.live = live_target
        self.event = model_event()

    def row(self):
        from devflow.runtime.telemetry import event_document, event_id, observation_id, trace_id
        event = self.event
        metadata = {key: json.dumps(value) for key, value in event_document(event).items()
                    if value is not None and key != "usage"}
        metadata.update(event_id=event_id(event), cost_quality="unknown")
        metadata.update({"usage_" + key: getattr(event.usage, key)
                         for key in ("input_tokens", "output_tokens", "cached_input_tokens", "measurement_quality")})
        data = {"id": observation_id(event.run_id, event.kind, event.entity_id),
                "traceId": trace_id(event.run_id), "type": "GENERATION",
                "startTime": event.identity_at, "metadata": metadata,
                "parentObservationId": observation_id(event.run_id, event.parent_kind, event.parent_id),
                "input": None, "output": None,
                "usageDetails": {"input": event.usage.input_tokens, "output": event.usage.output_tokens,
                                 "total": event.usage.input_tokens + event.usage.output_tokens}}
        return data, SimpleNamespace(id=data["id"], model_dump=lambda **kwargs: data)

    def test_exact_metadata_usage_and_original_ids_match(self):
        _, row = self.row()
        result = self.live.compare([row], [self.event])
        self.assertTrue(result["matched"])
        self.assertEqual(result["total_tokens"], 27)

    def test_missing_duplicate_stale_revision_and_wrong_usage_fail(self):
        data, row = self.row()
        self.assertFalse(self.live.compare([], [self.event])["matched"])
        self.assertFalse(self.live.compare([row, row], [self.event])["matched"])
        data["metadata"]["revision"] = "0"
        self.assertFalse(self.live.compare([row], [self.event])["matched"])
        data["metadata"]["revision"] = "1"
        data["usageDetails"]["input"] = 0
        self.assertFalse(self.live.compare([row], [self.event])["matched"])

    def test_resume_accepts_only_verified_subset_and_rejects_unknown_ids(self):
        data, row = self.row()
        expected = [self.event, replace(self.event, entity_id="attempt-2", attempt_id="attempt-2")]
        self.assertFalse(self.live.compare([row], expected)["matched"])
        self.assertTrue(self.live.compare([row], expected, partial=True)["matched"])
        self.assertTrue(self.live.compare([], expected, partial=True)["matched"])
        data["metadata"]["revision"] = "2"
        self.assertFalse(self.live.compare([row], expected, partial=True)["matched"])
        row.id = "unknown-id"
        self.assertFalse(self.live.compare([row], expected, partial=True)["matched"])

    def test_timestamp_precision_requires_exact_metadata_and_at_most_ms_truncation(self):
        self.event = replace(self.event, identity_at="2026-12-07T03:00:00.123456Z")
        data, row = self.row()
        data["startTime"] = "2026-12-07T03:00:00.123Z"
        result = self.live.compare([row], [self.event])
        self.assertTrue(result["matched"])
        self.assertFalse(result["observations"][0]["exact_start_time"])
        data["startTime"] = "2026-12-07T03:00:00.124Z"
        with self.assertRaisesRegex(AssertionError, "remote_identity_time_mismatch"):
            self.live.compare([row], [self.event])

    def test_remote_body_and_wrong_parent_are_not_accepted(self):
        data, row = self.row()
        data["input"] = "synthetic-secret"
        with self.assertRaisesRegex(AssertionError, "remote_body_present"):
            self.live.compare([row], [self.event])
        data["input"] = None
        data["parentObservationId"] = "wrong"
        with self.assertRaisesRegex(AssertionError, "remote_parent_mismatch"):
            self.live.compare([row], [self.event])

    def test_secret_parser_requires_one_key_in_explicit_bounded_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key.txt"
            path.write_text("Langfuse: sk-lf-test-only", encoding="utf-8")
            self.assertEqual(self.live.key_from_file(path), "sk-lf-test-only")
            path.write_text("sk-lf-first sk-lf-second", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "ambiguous_secret_file"):
                self.live.key_from_file(path)
            path.write_bytes(b"x" * 16385)
            with self.assertRaisesRegex(ValueError, "invalid_secret_file"):
                self.live.key_from_file(path)
