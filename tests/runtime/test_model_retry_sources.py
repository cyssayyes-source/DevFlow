"""Retry supersession requires actual registered source and adoption lineage."""

import unittest

from devflow.runtime.model_retry import ModelRetryService
from devflow.application.common.errors import AdmissionDenied
from tests.runtime import test_agent_sources as source_support


class RetrySourceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = source_support.AgentSourceTests("test_four_actual_roles_keep_original_plan_and_current_evidence")
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterContext = self.enterContext
        self.f.enterAsyncContext = self.enterAsyncContext
        self.f.setUp()

    async def asyncSetUp(self):
        await self.f.asyncSetUp()

    def drop_guards(self, tx, table):
        # Corrupt only the temporary database, inside a rollback-only transaction.
        for row in tx.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name=?", (table,)).fetchall():
            tx.execute('DROP TRIGGER "' + row[0].replace('"', '""') + '"')

    async def test_missing_plan_is_refused_but_recorded_replan_is_positive_supersession(self):
        f = self.f
        await f.plan()
        await f.prepare_role("actor", "explain")
        basis = f.basis
        service = ModelRetryService(f.gateway, f.sources)
        with f.db.transaction() as tx:
            self.drop_guards(tx, "agent_plan_heads")
            tx.execute("DELETE FROM agent_plan_heads WHERE run_id=?", (basis.run_id,))
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_PLAN_SUPERSEDED"):
                f.sources.source_check(tx, basis, f.now)
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_PLAN_UNAVAILABLE"):
                service._positive_source_supersession(tx, basis, "AGENT_PLAN_SUPERSEDED", f.now)
        with f.db.transaction() as tx:
            tx.execute("UPDATE agent_plan_heads SET plan_id=NULL,plan_version=NULL,generation=generation+1 WHERE run_id=?",
                       (basis.run_id,))
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_PLAN_UNAVAILABLE"):
                service._positive_source_supersession(tx, basis, "AGENT_PLAN_SUPERSEDED", f.now)
        replan = await f.adopt_role("actor", {"kind": "replan_request", "rationale": "Revise the plan",
            "evidence_ids": []}, "explain")
        await f.ledger.record_replan(f.identity, replan)
        with f.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_PLAN_SUPERSEDED"):
                f.sources.source_check(tx, basis, f.now)
            service._positive_source_supersession(tx, basis, "AGENT_PLAN_SUPERSEDED", f.now)
            self.drop_guards(tx, "agent_plans")
            tx.execute("UPDATE agent_plans SET document='{}' WHERE run_id=?", (basis.run_id,))
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_PLAN_UNAVAILABLE"):
                service._positive_source_supersession(tx, basis, "AGENT_PLAN_SUPERSEDED", f.now)

    async def test_evidence_growth_requires_all_original_candidates_and_source_lineage(self):
        f = self.f
        await f.plan()
        first = await f.adopt_role("actor", {"kind": "step_candidate", "rationale": "First candidate",
            "evidence_ids": []}, "explain")
        await f.prepare_role("evaluator", "explain")
        basis = f.basis
        service = ModelRetryService(f.gateway, f.sources)
        await f.adopt_role("actor", {"kind": "step_candidate", "rationale": "Additional candidate",
            "evidence_ids": []}, "explain")
        with f.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_EVIDENCE_SUPERSEDED"):
                f.sources.source_check(tx, basis, f.now)
            service._positive_source_supersession(tx, basis, "AGENT_EVIDENCE_SUPERSEDED", f.now)
        with f.db.transaction() as tx:
            self.drop_guards(tx, "role_candidates")
            tx.execute("DELETE FROM role_candidates WHERE model_step_id=?", (first.source.model_step_id,))
            with self.assertRaisesRegex(AdmissionDenied, "AGENT_EVIDENCE_UNAVAILABLE"):
                service._positive_source_supersession(tx, basis, "AGENT_EVIDENCE_SUPERSEDED", f.now)
        with f.db.transaction() as tx:
            self.drop_guards(tx, "generic_context_assemblies")
            tx.execute("UPDATE generic_context_assemblies SET dispatch_hash=? WHERE assembly_id=?",
                       ("b" * 64, first.source.basis.sources.assembly_id))
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REGISTRATION_CORRUPT"):
                service._positive_source_supersession(tx, basis, "AGENT_EVIDENCE_SUPERSEDED", f.now)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM command_receipts WHERE scope LIKE 'model_retry:%'").fetchone()[0], 0)
