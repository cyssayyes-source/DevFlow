"""Owned role materialization keeps cancellation and live source checks intact."""

import asyncio
from threading import Event, get_ident
import unittest
from unittest.mock import patch

from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class RoleDecisionWorkerTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def adopted_outcome(self):
        _, step = await self.prepare_first_request()
        await self.next_segment()
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM model_steps WHERE id=?", (step.model_step_id,)).fetchone()
            self.assertEqual(row["status"], "completed")
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_decisions").fetchone()[0], 0)
            return ModelOutcome(row["id"], "accepted", row["accepted_attempt_id"], row["response_ref"])

    async def test_cancelled_caller_retains_worker_until_registration_and_replays_once(self):
        outcome = await self.adopted_outcome()
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), Event()
        threads, sessions = [], []
        original = self.runtime.ledger.register_decision

        def blocked(identity, decision, *, role):
            threads.append(get_ident())
            sessions.extend((self.db._read_session.get(), self.db._write_session.get()))
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(10):
                raise AssertionError("Decision worker was not released")
            return original(identity, decision, role=role)

        with patch.object(self.runtime.ledger, "register_decision", blocked):
            task = asyncio.create_task(self.runtime.load_role_decision(self.identity, outcome))
            try:
                await asyncio.wait_for(entered.wait(), 10)
                self.assertNotEqual(threads, [get_ident()])
                for _ in range(2):
                    task.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(task.done())
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                    with self.scheduler.health.lifecycle.hold_ingress():
                        pass
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertTrue(all(session is not None and session.closed for session in sessions))
        await asyncio.sleep(0)
        with self.scheduler.health.lifecycle.hold_ingress() as hold:
            hold.require_held()
        first = await self.runtime.load_role_decision(self.identity, outcome)
        self.assertEqual(await self.runtime.load_role_decision(self.identity, outcome), first)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_decisions").fetchone()[0], 1)
        self.assertEqual(len(self.requests), 1)

    async def test_revocation_after_materialization_blocks_decision_registration(self):
        outcome = await self.adopted_outcome()
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), Event()
        original = self.runtime.ledger.register_decision

        def blocked(identity, decision, *, role):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(10):
                raise AssertionError("Decision worker was not released")
            return original(identity, decision, role=role)

        with patch.object(self.runtime.ledger, "register_decision", blocked):
            task = asyncio.create_task(self.runtime.load_role_decision(self.identity, outcome))
            try:
                await asyncio.wait_for(entered.wait(), 10)
                with self.db.transaction() as tx:
                    trigger = tx.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                                         (self.identity.run_id,)).fetchone()[0]
                    self.sources.invalidate(tx, run_id=self.identity.run_id, source_id=trigger,
                        expected_validity_version=1, status="stale", reason="withdrawn",
                        actor="runtime", server_now=self.now)
                    tx.commit()
            finally:
                release.set()
                with self.assertRaises(AdmissionDenied):
                    await task
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM agent_decisions").fetchone()[0], 0)
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
