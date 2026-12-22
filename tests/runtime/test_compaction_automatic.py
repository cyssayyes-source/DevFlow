"""Selection boundaries do not split groups or invent space below the trigger."""

import unittest

from devflow.application.context.compaction_automatic import (
    CompactionPolicy, generation_reason, select_formal_units, turn_windows,
)


class AutomaticSelectionTests(unittest.TestCase):
    def manifest(self, identifiers, *, tokens=80):
        return {"capacity": {"input_limit_tokens": 100, "context_tokens": 120,
            "max_output_tokens": 10, "margin_tokens": 10}, "measurement": {"input_tokens": tokens},
            "units": [{"unit_id": identifier} for identifier in identifiers]}

    def test_trigger_uses_reserved_output_and_margin_without_rounding_down(self):
        sizes = {"old": 50, "recent": 50}
        policy = CompactionPolicy(80, 1)
        self.assertEqual(select_formal_units(self.manifest(sizes, tokens=79), sizes, policy), ())
        self.assertEqual(select_formal_units(self.manifest(sizes), sizes, policy), ("old",))
        document = self.manifest(sizes, tokens=40)
        document["capacity"]["context_tokens"] = 70
        self.assertEqual(select_formal_units(document, sizes, policy), ("old",))

    def test_retains_recent_complete_eligible_groups_and_stops_at_interruption(self):
        sizes = {f"formal_{index}": 50 for index in range(7)}
        ids = ["instruction", *list(sizes)[:2], "input", *list(sizes)[2:]]
        self.assertEqual(select_formal_units(self.manifest(ids), sizes, CompactionPolicy()),
                         ("formal_0", "formal_1"))
        self.assertEqual(select_formal_units(self.manifest(list(sizes)[-4:]),
            {key: sizes[key] for key in list(sizes)[-4:]}, CompactionPolicy()), ())

    def test_byte_and_unit_limits_keep_whole_prefix_without_truncation(self):
        sizes = {f"formal_{index}": 4096 for index in range(130)}
        selected = select_formal_units(self.manifest(sizes), sizes, CompactionPolicy(80, 0))
        self.assertEqual(selected, tuple(sizes)[:128])
        sizes = {"large": 512 * 1024 + 1, "small": 10}
        self.assertEqual(select_formal_units(self.manifest(sizes), sizes, CompactionPolicy(80, 0)), ())
        sizes = {"first": 512 * 1024, "last": 1}
        self.assertEqual(select_formal_units(self.manifest(sizes), sizes, CompactionPolicy(80, 0)), ("first",))


class ClosedTurnPolicyTests(unittest.TestCase):
    def manifest(self):
        groups = [{"kind": "history", "source_ids": [f"q{i}", f"a{i}"], "size_bytes": 10, "ordinal": i * 2 + 1,
                   "reason": "history", "preselected": True} for i in range(6)]
        units = [{"unit_id": sid, "source_ids": [sid], "ordinal": ordinal, "selected": True, "mandatory": False}
                 for ordinal, sid in enumerate(sid for group in groups for sid in group["source_ids"])]
        return {"selection": groups, "units": units, "measurement": {"input_tokens": 79}, "input_budget_tokens": 100}

    def test_soft_trigger_accounts_for_omitted_groups_and_leaves_recent_turns_untouched(self):
        manifest = self.manifest()
        self.assertEqual(turn_windows(manifest, CompactionPolicy(), 1), ())
        manifest["selection"].append({"kind": "replay", "source_ids": ["old_call", "old_result"],
                                     "size_bytes": 1, "reason": "duplicate_read", "preselected": False})
        self.assertFalse(turn_windows(manifest, CompactionPolicy(), 1))
        manifest["selection"][-1]["reason"] = "source_limit"
        window, = turn_windows(manifest, CompactionPolicy(), 1)
        self.assertEqual((window.pressure_tokens, window.target_tokens), (80, 60))
        self.assertEqual(window.groups, (("q0", "a0"), ("q1", "a1")))

    def test_reuse_and_hard_trim_are_boundaries_and_overlarge_turns_are_skipped(self):
        manifest = self.manifest()
        manifest["measurement"]["input_tokens"] = 100
        manifest["selection"][1]["kind"] = "summary"
        manifest["selection"][2]["size_bytes"] = 512 * 1024 + 1
        manifest["units"][8]["selected"] = False
        windows = turn_windows(manifest, CompactionPolicy(80, 0), 1)
        self.assertEqual([item.groups for item in windows], [(("q0", "a0"),), (("q3", "a3"),), (("q5", "a5"),)])

    def test_a_missing_source_turn_cannot_be_hidden_by_contiguous_assembly_ordinals(self):
        manifest = self.manifest()
        manifest["measurement"]["input_tokens"] = 100
        manifest["selection"][1]["ordinal"] += 2
        windows = turn_windows(manifest, CompactionPolicy(), 1)
        self.assertEqual([item.groups for item in windows], [(("q0", "a0"),), (("q1", "a1"),)])

    def test_no_charge_for_short_or_unknown_reuse_except_protected_continuity(self):
        inputs = dict(input_tokens=1000, output_limit=50, reuse_count=0, continuity_at_risk=False)
        self.assertIsNone(generation_reason(saved=500, **inputs))
        self.assertIsNone(generation_reason(saved=0, **(inputs | {"continuity_at_risk": True})))
        self.assertIsNone(generation_reason(saved=499, **(inputs | {"reuse_count": 3})))
        self.assertEqual(generation_reason(saved=500, **(inputs | {"reuse_count": 3})), "projected_savings")
        self.assertEqual(generation_reason(saved=500, **(inputs | {"continuity_at_risk": True})), "continuity")


if __name__ == "__main__":
    unittest.main()
