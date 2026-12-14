import unittest

from devflow.memory import MemoryAccess, ShortTermMemoryAssembler
from devflow.runtime.compaction_adoption import CompactionAdoptionService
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
        self.assertEqual(len(adopted.summary_refs), 1)
        self.assertIsNotNone(adopted.summary_manifest_ref)
        self.assertNotEqual(before.source_hash, adopted.source_hash)
        self.assertEqual(before.selected_message_refs, adopted.selected_message_refs)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET context_revision=context_revision+1 WHERE id=?", (self.identity.run_id,))
            tx.commit()
        self.assertEqual(snapshot().summary_refs, ())
