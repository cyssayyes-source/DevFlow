"""Approval ledger regression with explicit SQL loop-only configuration.

Graph positions retain the existing HumanFixture's ledger evidence boundary;
this is not native execution or actual approval-graph acceptance.
"""

from datetime import timedelta
import unittest

from devflow.application.common.errors import StorageError
from tests.runtime import test_human as support
from tests.runtime.loop_limits_support import insert_loop_run


class HumanOptionalLimitsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = support.HumanTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        create = self.f.new_run

        def create_loop():
            template = create()
            return {"id": insert_loop_run(self.f.db, template["id"])}

        self.f.new_run = create_loop
        self.f.setUp()

    async def test_no_cumulative_deadline_does_not_expire_original_pending_approval(self):
        f = self.f
        binding, _, waiting = await f.pending()
        later = f.scheduler.clock() + timedelta(days=365 * 20)
        f.scheduler.clock = lambda: later
        decision = f.decision(binding)
        response = f.human.decide(f.identity, binding, decision, idempotency_key="no_deadline")
        self.assertEqual(response["approval"]["decision"], "approve")
        intent = f.human.pending_intent(f.identity, binding)
        self.assertEqual(intent.target, waiting.waits[0])
        self.assertEqual(f.human.decide(f.identity, binding, decision, idempotency_key="no_deadline"), response)
        with f.db.snapshot() as db:
            self.assertIsNone(db.execute("SELECT deadline_at FROM run_configurations WHERE run_id=?",
                                         (f.identity.run_id,)).fetchone()[0])
            self.assertEqual(db.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_null_deadline_does_not_hide_corrupt_original_limits(self):
        f = self.f
        binding, _, _ = await f.pending()
        with f.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_configuration")
            tx.execute("UPDATE run_configurations SET config_hash=? WHERE run_id=?",
                       ("0" * 64, f.identity.run_id))
            run = f.human.require_wait_run(tx, f.identity)
            row = f.human._approval(tx, f.identity, binding)
            before = list(tx.execute("SELECT * FROM approvals")), list(tx.execute("SELECT * FROM human_resume_intents"))
            with self.assertRaisesRegex(StorageError, "RUN_LIMITS_CORRUPT"):
                f.human._reason(tx, f.identity, run, row)
            self.assertEqual((list(tx.execute("SELECT * FROM approvals")),
                              list(tx.execute("SELECT * FROM human_resume_intents"))), before)
        self.assertEqual(f.human.get(f.identity, binding)["status"], "pending")
        self.assertEqual(f.human.decide(f.identity, binding, f.decision(binding),
                                      idempotency_key="after_rollback")["approval"]["decision"], "approve")


if __name__ == "__main__":
    unittest.main()
