from dataclasses import replace
from unittest import TestCase

from devflow.application.common.errors import AdmissionDenied
from devflow.application.context.role_selection import Candidate, select_groups


def turn(index, **changes):
    return replace(Candidate(f"turn_{index}", "history", index, (f"user_{index}", f"result_{index}"), 200, 2),
                   **changes)


def replay(index, **changes):
    return replace(Candidate(f"step_{index}", "replay", index, (f"response_{index}", f"group_{index}"), 250, 3),
                   **changes)


def select(*candidates, **options):
    settings = dict(role="actor", query="", step_id="current", dependencies=("prior",),
                    source_limit=128, byte_limit=1024 * 1024, message_limit=256)
    return select_groups(candidates, **(settings | options))


class RoleSelectionTests(TestCase):
    def test_reserves_required_tool_group_before_a_hundred_history_messages(self):
        turns = tuple(turn(i) for i in range(50))
        tools = tuple(replay(i, mandatory=True) for i in range(14))
        decisions = select(*turns, *tools, source_limit=125)
        self.assertEqual([item.reason for item in decisions[:2]], ["source_limit", "source_limit"])
        self.assertTrue(all(item.selected for item in decisions[2:]))
        self.assertTrue(all(item.reason == "mandatory" for item in decisions[-14:]))
        self.assertGreater(decisions[-1].priority, decisions[49].priority)

    def test_roles_prioritize_different_evidence_in_the_same_catalog(self):
        candidates = (turn(0, text="禁止修改签名"), replay(1, failed=True), replay(2, step_id="current"))
        for role, reason in (("planner", "constraint"), ("actor", "current_step"),
                             ("evaluator", "failed"), ("reporter", "constraint")):
            with self.subTest(role=role):
                decisions = select(*candidates, role=role, source_limit=2)
                self.assertEqual([item.reason for item in decisions if item.selected], [reason])
                self.assertTrue(all(item.priority >= 10 for item in decisions))

    def test_prior_step_and_explicit_references_outweigh_recency(self):
        cases = (("修复src/登录.py中的异常", r"src\登录.py"), ("检查 `配置/接口.py`", "配置/接口.py"),
                 ("update load_account()", "load_account"), ("check `prepare`", "prepare()"))
        for query, hint in cases:
            with self.subTest(query=query):
                choices = select(turn(0, text=hint), *(turn(i) for i in range(1, 6)),
                                 replay(1, step_id="prior"), query=query, source_limit=4)
                self.assertEqual([item.reason for item in choices if item.selected], ["reference", "dependency"])

    def test_old_user_constraints_survive_newer_turns_without_becoming_mandatory(self):
        for first in (turn(0, text="Do not change the schema"), turn(0, constrained=True)):
            with self.subTest(first=first):
                choices = select(first, *(turn(i) for i in range(1, 12)), source_limit=2)
                self.assertEqual([item.reason for item in choices if item.selected], ["constraint"])
                self.assertEqual(select(first, source_limit=1)[0].reason, "source_limit")

    def test_mixed_language_paths_keep_their_version_suffix(self):
        choices = select(turn(0, text="src/登录_v2.py"), turn(1, text="src/登录_v1.py"),
                         query=r"修复src\登录_v2.py中的异常", source_limit=2)
        self.assertEqual([item.reason for item in choices], ["reference", "source_limit"])

    def test_four_recent_turns_are_soft_and_tool_groups_do_not_displace_their_ordinals(self):
        candidates = (turn(0, text="登录流程"), replay(9), *(turn(i) for i in range(1, 5)))
        self.assertEqual([item.reason for item in select(*candidates, query="修复登录异常")],
                         ["relevant", "replay", "recent", "recent", "recent", "recent"])
        self.assertEqual([item.group_id for item in select(*candidates, message_limit=2) if item.selected],
                         ["turn_4"])

    def test_stable_tie_breaks_return_results_in_the_original_order(self):
        a, b, c = turn(1), turn(2, ordinal=1), turn(3)
        for candidates in ((a, b, c), (c, b, a), (b, a, c)):
            decisions = select(*candidates, source_limit=4)
            self.assertEqual([item.group_id for item in decisions], [item.group_id for item in candidates])
            self.assertEqual({item.group_id for item in decisions if item.selected}, {"turn_1", "turn_3"})

    def test_over_budget_turn_is_skipped_whole_and_smaller_turn_still_fits(self):
        optional = turn(1, size_bytes=5000)
        self.assertEqual([item.reason for item in select(turn(0), optional, byte_limit=200)], ["recent", "byte_limit"])
        for field in ("source_limit", "message_limit", "byte_limit"):
            with self.subTest(field=field):
                self.assertEqual(select(optional, **{field: 1})[0].reason, field)
                with self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_" + field.upper()):
                    select(replace(optional, mandatory=True), **{field: 1})

    def test_only_complete_equivalent_successful_reads_are_deduplicated(self):
        key = ("src/main.py", "sha_a", "1", "10")
        candidates = (replay(0, read_key=key), replay(1, read_key=key),
                      replay(2, read_key=(key[0], "sha_b", "1", "10")),
                      replay(3, read_key=(*key[:2], "11", "10")), replay(4, read_key=key, failed=True),
                      replay(5), replay(6))
        decisions = select(*candidates)
        self.assertEqual([item.reason for item in decisions if not item.selected], ["duplicate_read"])
        self.assertFalse(decisions[0].selected)
        self.assertTrue(all(item.selected for item in select(*(replace(item, mandatory=True) for item in candidates))))
        self.assertTrue(select(candidates[0], replace(candidates[1], size_bytes=1000), byte_limit=250)[0].selected)

    def test_invalid_groups_and_unknown_roles_fail_closed(self):
        valid = turn(1)
        for group in (valid, turn(2, kind="tool"), turn(2, ordinal=-1), turn(2, message_count=0),
                      turn(2, size_bytes=-1), turn(2, source_ids=())):
            with self.subTest(group=group), self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_SELECTION_INVALID"):
                select(valid, group)
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_SELECTION_INVALID"):
            select(valid, role="compactor")
