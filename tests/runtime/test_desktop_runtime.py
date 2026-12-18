import asyncio
import json
import unittest

from devflow.api.desktop import DrainFacts
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.inputs import InputService
from devflow.application.runs.control import PauseCommand
from tests.support.run_queries import run_queries
from tests.runtime.support import RuntimeFixture


class DesktopRuntimeTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.setup_runtime()
        self.stops = 0

        async def stop():
            self.stops += 1
            return DrainFacts(True, True, True, True, True, True, True)

        self.lifecycle = DesktopLifecycle(self.db, self.health, self.lease, stop, instance_id="instance")

    async def test_queued_paused_shutdown_is_atomic_and_has_formal_result(self):
        run = self.new_run()
        self.scheduler.set_pause(PauseCommand(run["id"], 0, "pause", "pause"))
        self.lifecycle.reconcile()
        self.assertFalse(self.lifecycle.safe_to_exit())
        self.lifecycle.request_shutdown("exit")
        self.lifecycle.request_shutdown("exit")
        await self.lifecycle.wait_shutdown()
        evidence = self.lifecycle.shutdown_evidence("exit")
        self.assertTrue(self.lifecycle.safe_to_exit())
        self.assertEqual(evidence.active_runs, ())
        self.assertTrue(evidence.drain.reservations_settled)
        self.assertEqual(self.stops, 1)
        current = self.service.get(run["id"])
        self.assertEqual((current["status"], current["pause_status"], current["pause_generation"]), ("cancelled", "paused", 1))
        with self.db.snapshot() as connection:
            message = connection.execute("SELECT * FROM messages WHERE id=?", (current["result_message_id"],)).fetchone()
            self.assertEqual((message["run_id"], message["usage_class"]), (run["id"], "run_result"))
            self.assertEqual(connection.execute("SELECT count(*) FROM backend_lifecycle_evidence WHERE kind='shutdown'").fetchone()[0], 1)
            finished = connection.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'", (run["id"],)).fetchone()
            self.assertEqual(json.loads(finished[0])["result_message_id"], message["id"])

    async def test_reconcile_and_shutdown_never_release_started_claim_or_clear_pause(self):
        identity = self.scheduler.schedule(self.new_run()["id"])
        inputs = InputService(self.scheduler, self.store)
        inputs.guidance(identity.run_id, {"kind": "guidance", "text": "Keep this input"}, idempotency_key="guidance")
        self.scheduler.set_pause(PauseCommand(identity.run_id, 0, "pause", "pause"))
        self.lifecycle.reconcile()
        self.lifecycle.reconcile()
        current = self.service.get(identity.run_id)
        self.assertEqual((current["status"], current["pause_status"], current["pause_generation"]), ("recovery_required", "requested", 1))
        self.lifecycle.request_shutdown("exit")
        await self.lifecycle.wait_shutdown()
        self.assertFalse(self.lifecycle.safe_to_exit())
        evidence = self.lifecycle.shutdown_evidence("exit")
        self.assertEqual(evidence.active_runs[0].run_id, identity.run_id)
        self.assertFalse(evidence.drain.reservations_settled)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT execution_epoch FROM runs").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT status FROM run_input_entries").fetchone()[0], "received")

    async def test_queued_shutdown_disposes_inputs_atomically_without_losing_receipt(self):
        run = self.new_run()
        inputs = InputService(self.scheduler, self.store)
        request = {"kind": "guidance", "text": "Retain the original user message"}
        receipt = inputs.guidance(run["id"], request, idempotency_key="guidance")
        self.lifecycle.reconcile()
        self.lifecycle.request_shutdown("exit")
        await self.lifecycle.wait_shutdown()
        snapshot = run_queries(self.db).snapshot(run["id"])
        self.assertEqual(snapshot["run"]["status"], "cancelled")
        self.assertEqual(snapshot["run"]["applied_input_seq"], 0)
        self.assertEqual(snapshot["inputs"]["items"][0]["status"], "not_applied")
        self.assertEqual(snapshot["inputs"]["items"][0]["not_applied_reason"], "RUN_CANCELLED_BEFORE_START")
        self.assertEqual(inputs.guidance(run["id"], request, idempotency_key="guidance"), receipt)
        self.lifecycle.request_shutdown("exit")
        await self.lifecycle.wait_shutdown()
        with self.db.snapshot() as connection:
            message = connection.execute("SELECT content FROM messages WHERE source_input_entry_id=?",
                                         (receipt["input"]["id"],)).fetchone()
            self.assertEqual(message[0], request["text"])
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='input.not_applied'").fetchone()[0], 1)

    async def test_failed_intent_still_stops_without_claiming_durable_shutdown(self):
        def fail():
            raise OSError("injected persistence failure")

        self.lifecycle._cancel_intents = fail
        self.lifecycle.request_shutdown("exit")
        await self.lifecycle.wait_shutdown()
        self.assertEqual(self.stops, 1)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        evidence = self.lifecycle.shutdown_evidence("exit")
        self.assertFalse(evidence.drain.business_flushed)
        self.assertEqual(evidence.evidence_refs, ())

    async def test_same_request_retries_failed_stage_and_success_remains_idempotent(self):
        for stage in ("_cancel_intents", "_stop_local", "_record_shutdown"):
            with self.subTest(stage=stage):
                async def stop():
                    return DrainFacts(True, True, True, True, True, True, True)

                lifecycle = DesktopLifecycle(self.db, self.health, self.lease, stop, instance_id=stage)
                original = getattr(lifecycle, stage)
                attempts = 0

                def fail_once(*args):
                    nonlocal attempts
                    attempts += 1
                    if attempts == 1:
                        raise OSError("injected first failure")
                    return original(*args)

                setattr(lifecycle, stage, fail_once)
                lifecycle.request_shutdown(stage)
                await lifecycle.wait_shutdown()
                self.assertEqual(attempts, 1)
                self.assertEqual(lifecycle.shutdown_evidence(stage).evidence_refs, ())
                for _ in range(5):
                    lifecycle.request_shutdown(stage)
                await lifecycle.wait_shutdown()
                evidence = lifecycle.shutdown_evidence(stage)
                self.assertEqual(attempts, 2)
                self.assertTrue(evidence.drain.reservations_settled)
                self.assertTrue(evidence.evidence_refs)
                lifecycle.request_shutdown(stage)
                await lifecycle.wait_shutdown()
                self.assertEqual(attempts, 2)
                self.assertEqual(lifecycle.shutdown_evidence(stage), evidence)


if __name__ == "__main__":
    unittest.main()
