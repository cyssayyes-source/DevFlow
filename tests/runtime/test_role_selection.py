"""Exercise pre-acquisition limits and replay identity checks with bounded catalogs."""

from dataclasses import replace
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock

from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.role_selection import Candidate
from devflow.application.runs.history import ACTIVE_SELECTION, SHADOW_SELECTION
from devflow.context.ports import CapacityPolicy, SourceVersion
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.role_selection import plan_selection
from devflow.runtime.sources import AcquiredSource


def source(sid, content=b"text", kind="artifact"):
    return AcquiredSource("r", kind, SourceVersion(sid, "w", 1, 1, "a" * 64), content, "{}")


def history(index):
    return dict(ordinal=index, source_message_id=f"h{index}", source_version=1,
                role="assistant" if index % 2 else "user", origin_run_id=f"r{index // 2}",
                content_bytes=42, quoted_size=44, hint=None, source_input_entry_id=None)


def selection(mode, rows, replays=()):
    state = b'{"step_id":"now","plan":{"value":{"steps":[{"step_id":"now","depends_on":["past"],"objective":"go"}]}},"role":"actor"}'
    fixed = (source("instruction"), source("trigger", kind="trigger"), source("correction", kind="input"),
             source("state", state))
    return plan_selection(mode, rows, replays, fixed, CapacityPolicy(32768, 24000, 4096, 1024), 1)


class RoleSelectionTests(unittest.TestCase):
    def test_current_inputs_and_required_pair_have_space_before_loading_any_history(self):
        rows = [history(i) for i in range(100)]
        rows[0]["hint"] = "必须保留首次约束"
        rows[2]["source_input_entry_id"] = "correction"
        rows[-1]["quoted_size"] = 70000
        replays = tuple(Candidate(f"s{i}", "replay", i, (f"a{i}", f"b{i}"), 30, 2, step_id="past",
                                  mandatory=i == 0) for i in range(20))
        plan = selection(ACTIVE_SELECTION, rows, replays)
        chosen = plan.admitted("history") + plan.admitted("replay")
        self.assertEqual(sum(len(group.source_ids) for group in chosen), 124)
        self.assertEqual(len(plan.admitted("replay")), 20)
        self.assertEqual(plan.decisions["s0"].reason, "mandatory")
        self.assertEqual(plan.decisions["s1"].reason, "dependency")
        self.assertEqual(plan.decisions["run_r49"].reason, "byte_limit")
        self.assertEqual(plan.decisions["run_r0"].reason, "constraint")
        self.assertEqual(plan.decisions["run_r1"].reason, "constraint")
        self.assertNotIn(rows[0]["hint"], str(plan.manifest()))
        self.assertEqual(len(selection(SHADOW_SELECTION, rows, replays).admitted("history")), 50)

    def test_overestimated_required_group_and_omitted_replay_never_load_optional_bodies(self):
        mandatory = Candidate("s", "replay", 0, ("a", "b"), 120000, 2, mandatory=True)
        plan = selection(ACTIVE_SELECTION, [history(0), history(1)], (
            mandatory, replace(mandatory, group_id="other", source_ids=("c", "d"), mandatory=False)))
        self.assertEqual(plan.admitted("history"), ())
        self.assertEqual(plan.admitted("replay"), (mandatory,))
        service, identity = Mock(), Mock()
        acquire = service.sources.replay.acquire
        acquire.return_value.sources = (source("a").source, source("b").source)
        now = datetime.now(timezone.utc)
        AgentRuntimeService._replays(service, identity, now, plan)
        acquire.assert_called_once_with(identity, "s", server_now=now)
        acquire.return_value.sources = (source("a").source,)
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_BINDING_MISMATCH"):
            AgentRuntimeService._replays(service, identity, now, plan)

    def test_escaping_an_artifact_cannot_leave_an_orphaned_trigger(self):
        plan = selection(ACTIVE_SELECTION, [history(0), history(1)])
        checked, retained = plan.check_projections((source("h0"), source("h1", b'"' * 40000)))
        self.assertEqual(retained, ())
        self.assertEqual(checked.decisions["run_r0"].reason, "byte_limit")
