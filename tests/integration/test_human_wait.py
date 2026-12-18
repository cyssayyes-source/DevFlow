"""Business approvals against real nested LangGraph interrupts and SQLite writes."""

from dataclasses import asdict
import json
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.human import HumanWaitService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import WaitConsumption
from devflow.runtime.ports.control import PauseCommand
from devflow.runtime.ports.graph import WaitBinding
from tests.agent.test_human import compile_root
from tests.runtime.test_human import HumanFixture


class HumanWaitIntegrationTests(HumanFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_human()
        self.path = self.root / "checkpoints.sqlite3"
        self.number = 0

    def driver(self, saver):
        return DurableGraphAdapter(compile_root(saver, self.human), saver, self.identity)

    async def segment(self, saver, expected=None, *, inspect_binding=None, confirm=False):
        self.number += 1
        segment_id = "segment_" + str(self.number)
        initial = {"identity": asdict(self.identity), "wait_request": asdict(self.request),
                   "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
        request = {"initial": initial} if expected is None else {"expected": json.loads(encode_graph_document(expected))}
        reservation = self.scheduler.reserve(self.identity, segment_id=segment_id,
                                             operation="start" if expected is None else "advance", request=request)
        driver = self.driver(saver)
        if expected is None:
            position = await driver.start(initial)
        else:
            self.assertEqual(await driver.inspect(), expected)
            position = await driver.advance(expected)
        evidence = None if inspect_binding is None else await driver.inspect_wait(inspect_binding)
        drain = await driver.stop_and_drain(timeout=2)
        self.scheduler.settle(reservation, position, drain)
        if confirm:
            self.human.confirm_wait(self.identity, inspect_binding, evidence, segment_id)
        return position, evidence, segment_id

    async def prepare(self, saver):
        initial, _, _ = await self.segment(saver)
        prepared, _, _ = await self.segment(saver, initial)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT id,revision FROM approvals").fetchone()
        self.binding = WaitBinding("approval", row["id"], row["revision"])
        return prepared

    async def enter(self, saver, *, confirm=True):
        prepared = await self.prepare(saver)
        waiting, evidence, segment_id = await self.segment(saver, prepared, inspect_binding=self.binding, confirm=confirm)
        self.assertEqual(waiting.kind, "human_wait")
        self.assertTrue(waiting.waits[0].checkpoint_namespace)
        return waiting, evidence, segment_id

    async def resume(self, saver, waiting, *, confirm=True, pause_after=False):
        intent = self.human.pending_intent(self.identity, self.binding)
        reservation = self.reserve_resume_segment(waiting, intent, "resume")
        driver = self.driver(saver)
        self.assertEqual(await driver.inspect(), waiting)
        consumed = await driver.resume(waiting, intent)
        evidence = await driver.inspect_wait(self.binding)
        if pause_after:
            self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "pause", "pause"))
        self.scheduler.settle(reservation, consumed, await driver.stop_and_drain(timeout=2))
        if confirm:
            self.human.confirm_wait(self.identity, self.binding, evidence, "resume")
        return consumed, evidence, intent

    async def test_real_enter_restart_resume_and_confirm_without_repeating_graph_write(self):
        async with open_checkpoint_store(self.path) as saver:
            waiting, evidence, segment_id = await self.enter(saver, confirm=False)
            self.assertEqual(self.human.get(self.identity, self.binding)["status"], "preparing")
        self.human = HumanWaitService(self.scheduler, self.store)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), waiting)
            actual = await driver.inspect_wait(self.binding)
            self.assertEqual(actual, evidence)
            await driver.stop_and_drain(timeout=2)
            self.human.confirm_wait(self.identity, self.binding, actual, segment_id)
            self.human.confirm_wait(self.identity, self.binding, actual, segment_id)
            self.assertEqual(self.service.get(self.identity.run_id)["status"], "waiting_approval")
            response = self.human.decide(self.identity, self.binding, self.decision(self.binding), idempotency_key="approve")
            consumed, evidence, intent = await self.resume(saver, waiting, confirm=False)
            self.assertEqual(evidence.status, "consumed")
            self.assertEqual(evidence.intent_id, response["resume_intent_id"])
            self.assertEqual(self.service.get(self.identity.run_id)["blocking_approval_id"], self.binding.wait_id)
        self.human = HumanWaitService(self.scheduler, self.store)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), consumed)
            actual = await driver.inspect_wait(self.binding)
            await driver.stop_and_drain(timeout=2)
            self.human.confirm_wait(self.identity, self.binding, actual, "resume")
            self.human.confirm_wait(self.identity, self.binding, actual, "resume")
            self.assertIsNone(self.service.get(self.identity.run_id)["blocking_approval_id"])
            completed, _, _ = await self.segment(saver, consumed)
            self.assertEqual(completed.kind, "completion_candidate")
            self.assertEqual((await self.driver(saver).graph.aget_state(driver.config)).values["wait_route"], "proceed")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT status FROM human_resume_intents").fetchone()[0], "settled")

    async def test_new_input_before_entry_uses_real_unentered_path_then_releases(self):
        async with open_checkpoint_store(self.path) as saver:
            prepared = await self.prepare(saver)
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.identity.run_id,))
                tx.commit()
            unentered, evidence, segment_id = await self.segment(saver, prepared, inspect_binding=self.binding)
            self.assertFalse(unentered.waits)
            self.assertEqual(evidence.status, "unverified")
            self.assertEqual(self.human.get(self.identity, self.binding)["status"], "invalidated")
            self.assertEqual(self.service.get(self.identity.run_id)["blocking_approval_id"], self.binding.wait_id)
            self.human.confirm_wait(self.identity, self.binding, evidence, segment_id)
            completed, _, _ = await self.segment(saver, unentered)
            self.assertEqual(completed.kind, "completion_candidate")
            driver = self.driver(saver)
            self.assertEqual((await driver.graph.aget_state(driver.config)).values["wait_route"], "input_sync")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='approval.requested'").fetchone()[0], 0)

    async def test_entered_stale_wait_consumes_original_refresh_and_keeps_input_cursor(self):
        async with open_checkpoint_store(self.path) as saver:
            waiting, _, _ = await self.enter(saver)
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.identity.run_id,))
                tx.commit()
            self.human.reconcile_control(self.identity, self.binding)
            self.assertEqual(self.human.pending_intent(self.identity, self.binding).kind, "refresh")
            consumed, _, _ = await self.resume(saver, waiting)
            await self.segment(saver, consumed)
            driver = self.driver(saver)
            state = (await driver.graph.aget_state(driver.config)).values
            self.assertEqual(state["wait_route"], "input_sync")
            self.assertEqual(state["input_cursor"], {"applied_input_seq": 0, "context_revision": 0})

    async def test_consumption_confirmation_allowed_after_pause_and_before_post_wait(self):
        async with open_checkpoint_store(self.path) as saver:
            waiting, _, _ = await self.enter(saver)
            self.human.decide(self.identity, self.binding, self.decision(self.binding), idempotency_key="approve")
            consumed, evidence, intent = await self.resume(saver, waiting, confirm=False, pause_after=True)
            with self.db.snapshot() as connection:
                row = connection.execute("SELECT * FROM approvals").fetchone()
            entry = self.human._entry(row)
            consumption = WaitConsumption(self.binding, intent.intent_id, intent.kind, intent.payload_ref)
            with self.assertRaisesRegex(AdmissionDenied, "WAIT_CONSUMPTION_UNCONFIRMED"):
                await self.human.after_wait(self.identity, self.request, consumption, entry)
            self.human.confirm_wait(self.identity, self.binding, evidence, "resume")
            self.assertEqual(await self.human.after_wait(self.identity, self.request, consumption, entry), "paused")
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await self.segment(saver, consumed)
            self.assertIsNone(self.service.get(self.identity.run_id)["blocking_approval_id"])

    async def test_unknown_resume_reconciles_original_receipt_without_replay(self):
        async with open_checkpoint_store(self.path) as saver:
            waiting, _, _ = await self.enter(saver)
            self.human.decide(self.identity, self.binding, self.decision(self.binding), idempotency_key="approve")
            intent = self.human.pending_intent(self.identity, self.binding)
            reservation = self.reserve_resume_segment(waiting, intent, "resume")
            driver = self.driver(saver)
            consumed = await driver.resume(waiting, intent)
            await driver.stop_and_drain(timeout=2)
            self.scheduler.mark_unknown(reservation, error_code="GRAPH_OPERATION_UNVERIFIED")
        self.human = HumanWaitService(self.scheduler, self.store)
        self.assertEqual(self.human.pending_intent(self.identity, self.binding), intent)
        self.assertEqual(self.service.get(self.identity.run_id)["status"], "recovering")
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), consumed)
            evidence = await driver.inspect_wait(self.binding)
            self.scheduler.settle(reservation, consumed, await driver.stop_and_drain(timeout=2))
            self.human.confirm_wait(self.identity, self.binding, evidence, "resume")
        self.assertIsNone(self.service.get(self.identity.run_id)["blocking_approval_id"])
        self.assertEqual(self.service.get(self.identity.run_id)["status"], "recovering")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE operation='resume'").fetchone()[0], 1)

    async def test_production_coordinator_confirms_and_retries_only_business_window(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator = GraphCoordinator(self.scheduler, lambda identity: self.driver(saver), human=self.human)
            initial = {"identity": asdict(self.identity), "wait_request": asdict(self.request),
                       "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
            started = await coordinator.start(self.identity, "start", initial)
            prepared = await coordinator.advance(started, "prepare")
            self.assertEqual(self.human.pending_bindings(self.identity), ())
            waiting = await coordinator.advance(prepared, "enter")
            self.binding = waiting.waits[0].binding
            self.assertEqual(self.human.get(self.identity, self.binding)["status"], "pending")
            self.human.decide(self.identity, self.binding, self.decision(self.binding), idempotency_key="approve")
            intent = self.human.pending_intent(self.identity, self.binding)
            with patch.object(self.human, "confirm_wait", side_effect=AdmissionDenied("INJECTED_CONFIRM_FAILURE")):
                with self.assertRaisesRegex(AdmissionDenied, "INJECTED_CONFIRM_FAILURE"):
                    await coordinator.resume(waiting, "resume", intent)
            self.assertEqual(self.service.get(self.identity.run_id)["blocking_approval_id"], self.binding.wait_id)
            driver = self.driver(saver)
            unconfirmed = await driver.inspect()
            await driver.stop_and_drain(timeout=2)
            with self.assertRaisesRegex(AdmissionDenied, "WAIT_CONFIRMATION_REQUIRED"):
                await coordinator.advance(unconfirmed, "premature")
            with self.db.snapshot() as connection:
                self.assertIsNone(connection.execute("SELECT id FROM graph_segments WHERE id='premature'").fetchone())
            self.assertEqual(self.service.get(self.identity.run_id)["status"], "running")
            consumed = await coordinator.resume(waiting, "resume", intent)
            self.assertIsNone(self.service.get(self.identity.run_id)["blocking_approval_id"])
            completed = await coordinator.advance(consumed, "post")
            self.assertEqual(completed.kind, "completion_candidate")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE operation='resume'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT status FROM human_resume_intents").fetchone()[0], "settled")


if __name__ == "__main__":
    unittest.main()
