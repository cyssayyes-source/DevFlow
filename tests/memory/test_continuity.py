import unittest
from dataclasses import replace

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.memory import MemoryAccess, ShortTermMemoryAssembler
from devflow.memory.short_term_context import HistoryMismatch, check_history, history_interval
from devflow.runtime.compaction_adoption import CompactionAdoptionService
from devflow.runtime.compaction_successor_records import require_successor_record
from tests.runtime.test_successor_preparation_live import SuccessorPreparationFixture


class ContinuityTests(SuccessorPreparationFixture, unittest.IsolatedAsyncioTestCase):
    dispatch_timeout_seconds = 30

    async def test_only_adopted_current_history_is_a_recovery_hint(self):
        await self.pending()
        await self.at_child("successor_adoption_gate")
        assembler = ShortTermMemoryAssembler(self.db, access=MemoryAccess(workspace_ids=frozenset({"two"})))

        def snapshot():
            return assembler.snapshot(session_id="third", run_id=self.identity.run_id)

        before = snapshot()
        self.assertEqual(before.checkpoint_ref, self.position.checkpoint_id)
        self.assertEqual(before.summary_refs, ())
        await CompactionAdoptionService(self.coordinator, self.runtime).adopt(self.position)
        adopted = snapshot()
        self.assertEqual(adopted.summary_refs, (self.successor.history_ref.artifact_id,))
        self.assertEqual(adopted.summary_manifest_ref, self.successor.manifest_ref.artifact_id)
        self.assertNotEqual(before.source_hash, adopted.source_hash)
        self.assertEqual(before.selected_message_refs, adopted.selected_message_refs)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET context_revision=context_revision+1 WHERE id=?", (self.identity.run_id,))
            tx.commit()
        self.assertEqual(snapshot().summary_refs, ())

    async def test_history_must_match_frozen_sources_and_one_whole_interval(self):
        await self.pending()
        with self.db.transaction() as tx:
            selection = require_successor_record(tx, self.identity, self.successor.request).original.selection
        raw = self.store.read_internal(self.successor.history_ref, run_id=self.identity.run_id)
        check_history(selection, raw)
        truncated = loads(raw)
        truncated["excerpt_coverage"][0]["end_byte"] -= 1
        stale = loads(raw)
        stale["historical_source_guard"]["sources"][0]["validity_version"] += 1
        changed = loads(raw)
        changed["historical_source_guard"]["sources"][0]["sha256"] = "0" * 64
        for invalid in (canonical_bytes(truncated), canonical_bytes(stale), canonical_bytes(changed), raw[:-1]):
            with self.assertRaises(HistoryMismatch):
                check_history(selection, invalid)
        first = selection.units[0]
        second = replace(first, unit_id="second", ordinal=first.ordinal + 1)
        selection = replace(selection, units=(first, second))
        groups = [
            ({"unit_id": unit.unit_id, "ordinal": unit.ordinal, "mandatory": False,
              "source_ids": [unit.source.source_id], "unit_sha256": unit.unit_sha256},
             [{"message": {"role": "user", "tool_calls": []}, "continuation_ref": None}])
            for unit in selection.units
        ]
        unit, messages = groups[0]
        other = ({"unit_id": "unselected"}, messages * 2)
        self.assertEqual(history_interval(selection, [other, *groups, other]), (2, 4))
        tool = {"message": {"role": "user", "tool_calls": [{}]}, "continuation_ref": None}
        for case, invalid_groups in {
            "duplicate": groups + groups,
            "gap": [groups[0], other, groups[1]],
            "reversed": groups[::-1],
            "mandatory": [({**unit, "mandatory": True}, messages), groups[1]],
            "tool": [(unit, [tool]), groups[1]],
            "continuation": [(unit, [{**messages[0], "continuation_ref": "ref"}]), groups[1]],
            "multiple": [(unit, messages * 2), groups[1]],
        }.items():
            with self.subTest(case=case), self.assertRaises(HistoryMismatch):
                history_interval(selection, invalid_groups)
