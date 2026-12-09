"""One real agent lineage traversal verifies its shared replay ancestors once."""

from collections import Counter
import unittest
from unittest.mock import patch

from devflow.runtime.ports.admission import AdmissionDenied
from tests.runtime import test_agent_sources as source_support


class LineageReplayScopeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = self.f = source_support.AgentSourceTests("test_four_actual_roles_keep_original_plan_and_current_evidence")
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        f.setUp()

    async def asyncSetUp(self):
        await self.f.asyncSetUp()

    async def lineage(self):
        f = self.f
        _, plan = await f.plan()
        actor = await f.adopt_role("actor", {"kind": "step_candidate", "rationale": "Original explanation",
            "evidence_ids": []}, "explain")
        return plan, actor.source.basis

    async def test_complete_lineage_loads_shared_source_once_and_does_not_reuse_between_calls(self):
        _, basis = await self.lineage()
        f, replay = self.f, self.f.sources.replay
        with f.db.transaction() as tx:
            for check in (f.sources.ledger_source_check, f.sources.replay_source_check):
                with self.subTest(check=check.__name__):
                    for _ in range(2):
                        with patch.object(replay, "_load_stored", wraps=replay._load_stored) as load:
                            check(tx, basis, f.now)
                        counts = Counter(call.args[2] for call in load.call_args_list)
                        self.assertTrue(counts)
                        self.assertTrue(all(count == 1 for count in counts.values()), dict(counts))
                        self.assertIsNone(replay._traversal.get())

    async def test_ancestor_revocation_is_rechecked_in_same_transaction_after_success(self):
        plan, basis = await self.lineage()
        f, replay = self.f, self.f.sources.replay
        with f.db.transaction() as tx:
            f.sources.ledger_source_check(tx, basis, f.now)
            ancestor_id = tx.execute("SELECT source_ref FROM agent_context_bindings WHERE assembly_id=?",
                (plan.basis.sources.assembly_id,)).fetchone()[0]
            ancestor = next(source for source in plan.basis.sources.sources if source.source_id == ancestor_id)
            f.sources.invalidate(tx, run_id=f.run["id"], source_id=ancestor_id,
                expected_validity_version=ancestor.validity_version, status="stale",
                reason="Original ancestor withdrawn", actor="runtime", server_now=f.now)
            for check in (f.sources.ledger_source_check, f.sources.replay_source_check):
                with self.subTest(check=check.__name__), self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
                    check(tx, basis, f.now)
                self.assertIsNone(replay._traversal.get())


if __name__ == "__main__":
    unittest.main()
