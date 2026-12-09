"""Selection boundaries do not split groups or invent space below the trigger."""

import unittest

from devflow.runtime.compaction_automatic import select_formal_units
from devflow.runtime.compaction_policy import CompactionPolicy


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


if __name__ == "__main__":
    unittest.main()
