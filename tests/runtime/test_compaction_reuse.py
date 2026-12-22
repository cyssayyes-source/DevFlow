"""The adoption index is only a hint. Unrelated valid segments remain available."""

import json
import unittest
from unittest.mock import Mock, patch

from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION
from devflow.application.runs.history import ACTIVE_SELECTION
from devflow.runtime import compaction_reuse as reuse
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec


class SegmentIndexTests(unittest.TestCase):
    def setUp(self):
        self.config = {"context_selection": ACTIVE_SELECTION, "runtime_profile": {
            "model_binding": {"model": "test"}, "provider_binding": {"config": 1}}}
        self.run = {"graph_version": FALLBACK_GRAPH_VERSION, "session_id": "session", "workspace_id": "workspace",
                    "config_snapshot": json.dumps(self.config)}
        self.rows = []
        self.history = []
        self.heads = {}
        for turn in ("first", "next"):
            units = []
            for role in ("question", "result"):
                sid = turn + "_" + role
                self.heads[sid] = {"validity_version": 1, "status": "active"}
                self.history.append({"source_message_id": sid, "source_version": 1, "origin_run_id": turn,
                                     "source_input_entry_id": None, "origin_status": "failed",
                                     "validation_status": "not_run"})
                units.append({"message_id": sid, "message_version": 1, "origin_run_id": turn,
                              "origin_status": "failed", "validation_status": "not_run",
                              "source": {"validity_version": 1, "expires_at": None}})
            self.rows.append({"id": turn, "run_id": "archive", "units": json.dumps(units), "size_bytes": 100,
                              "instruction": json.dumps(FrozenModelDispatchSpec._compaction_instruction()),
                              **{name: json.dumps(value) for name, value in self.config["runtime_profile"].items()}})

    def available(self):
        tx = Mock()
        with patch.object(reuse.compaction, "adopted_turns", return_value=self.rows) as query, \
                patch.object(reuse.context_sources, "source_heads", return_value=self.heads):
            result = reuse.find_segments(tx, self.run, self.history)
        query.assert_called_once_with(tx, "session", "workspace")
        return [item.successor_id for item in result]

    def test_changed_origin_or_missing_version_invalidates_only_its_own_segment(self):
        self.assertEqual(self.available(), ["first", "next"])
        for key, value in (("source_version", 2), ("origin_status", "succeeded"),
                           ("validation_status", "passed"), ("source_input_entry_id", "later")):
            with self.subTest(key=key), patch.dict(self.history[0], {key: value}):
                self.assertEqual(self.available(), ["next"])
        self.heads["first_question"]["status"] = "stale"
        self.assertEqual(self.available(), ["next"])

    def test_binding_drift_and_overlapping_adoptions_do_not_duplicate_history(self):
        for key in ("model_binding", "provider_binding", "instruction"):
            with self.subTest(key=key), patch.dict(self.rows[0], {key: "{}"}):
                self.assertEqual(self.available(), ["next"])
        self.rows.append(self.rows[0] | {"id": "duplicate"})
        self.assertEqual(self.available(), ["first", "next"])
        self.history.reverse()
        self.assertEqual(self.available(), [])
