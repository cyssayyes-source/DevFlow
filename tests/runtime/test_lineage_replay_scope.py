"""One real agent lineage traversal verifies its shared replay ancestors once."""

from collections import Counter
from dataclasses import replace
from datetime import timedelta
import unittest
from unittest.mock import patch

from devflow.application.common.errors import AdmissionDenied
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

    async def acceptance(self):
        f = self.f
        await self.lineage()
        evaluator = await f.adopt_role("evaluator", {"kind": "accept_step", "rationale": "Checked explanation",
            "criterion_ids": ["coherent"], "evidence_ids": []}, "explain")
        await f.ledger.accept_step(f.identity, evaluator)
        await f.prepare_role("reporter")
        return evaluator.source.basis, f.basis

    async def test_acceptance_and_current_checks_reuse_replay_only_at_the_same_time(self):
        accepted, current = await self.acceptance()
        f, replay = self.f, self.f.sources.replay
        with f.db.transaction() as tx:
            for check, arguments in ((f.sources.source_check, (current,)),
                                     (f.sources.acceptance_check, (accepted, current))):
                with self.subTest(check=check.__name__):
                    later = f.now + timedelta(seconds=1)
                    with replay.verification(tx, f.now), \
                            patch.object(f.sources, "_load_lineage", wraps=f.sources._load_lineage) as lineage:
                        check(tx, *arguments, f.now)
                        first = lineage.call_count
                        self.assertGreater(first, 0)
                        check(tx, *arguments, f.now)
                        self.assertEqual(lineage.call_count, first)
                    self.assertIsNone(replay._traversal.get())
                    with patch.object(f.scheduler, "clock", side_effect=AssertionError("Use operation time")), \
                            patch.object(f.sources, "_load_lineage", wraps=f.sources._load_lineage) as lineage:
                        check(tx, *arguments, later)
                    self.assertTrue(lineage.call_count)
                    self.assertEqual({call.args[2] for call in lineage.call_args_list}, {later})
                    self.assertIsNone(replay._traversal.get())

    async def test_acceptance_rechecks_revocation_and_rejects_changed_current_basis(self):
        accepted, current = await self.acceptance()
        f, replay = self.f, self.f.sources.replay
        with f.db.transaction() as tx:
            f.sources.acceptance_check(tx, accepted, current, f.now)
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_BASIS_MISMATCH"):
                f.sources.acceptance_check(tx, accepted, replace(current, evidence_digest="0" * 64), f.now)
            self.assertIsNone(replay._traversal.get())
            ancestor_id = tx.execute("SELECT source_ref FROM agent_context_bindings WHERE assembly_id=?",
                (accepted.sources.assembly_id,)).fetchone()[0]
            ancestor = next(source for source in accepted.sources.sources if source.source_id == ancestor_id)
            f.sources.invalidate(tx, run_id=f.run["id"], source_id=ancestor_id,
                expected_validity_version=ancestor.validity_version, status="stale",
                reason="Original acceptance source withdrawn", actor="runtime", server_now=f.now)
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_SOURCE_INVALIDATED"):
                f.sources.acceptance_check(tx, accepted, current, f.now)
            self.assertIsNone(replay._traversal.get())

    async def test_complete_lineage_loads_shared_source_once_and_does_not_reuse_between_calls(self):
        _, basis = await self.lineage()
        f, replay = self.f, self.f.sources.replay
        with f.db.transaction() as tx:
            for check in (f.sources.ledger_source_check, f.sources.replay_source_check):
                with self.subTest(check=check.__name__):
                    for _ in range(2):
                        with patch.object(f.sources, "_load_lineage", wraps=f.sources._load_lineage) as load:
                            check(tx, basis, f.now)
                        counts = Counter(call.args[1].sources.assembly_id for call in load.call_args_list)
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

    async def test_nested_lineage_reuses_full_basis_only_until_sql_changes(self):
        _, basis = await self.lineage()
        f, replay = self.f, self.f.sources.replay
        with f.db.transaction() as tx, replay.verification(tx, f.now):
            with patch.object(f.sources, "_load_lineage", wraps=f.sources._load_lineage) as load:
                f.sources.ledger_source_check(tx, basis, f.now)
                first = load.call_count
                self.assertGreater(first, 0)
                f.sources.ledger_source_check(tx, basis, f.now)
                self.assertEqual(load.call_count, first)
                tx.execute("SAVEPOINT lineage_probe")
                f.sources.ledger_source_check(tx, basis, f.now)
                self.assertGreater(load.call_count, first)
                tx.execute("ROLLBACK TO lineage_probe")
                with self.assertRaisesRegex(AdmissionDenied, "AGENT_CONTEXT_BASIS_MISMATCH"):
                    f.sources.ledger_source_check(tx, replace(basis, evidence_digest="0" * 64), f.now)


if __name__ == "__main__":
    unittest.main()
