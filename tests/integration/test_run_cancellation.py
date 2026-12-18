"""Same-owner cancellation with real business/checkpoint stores and runtime ports."""

import asyncio
from dataclasses import asdict, replace
import sqlite3
import os
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.tool_execution.ports import ExecutionError
from devflow.application.common.errors import IdempotencyConflict, StorageError
from tests.runtime.test_agent_runtime import AgentRuntimeFixture
from tests.models.streaming_fixtures import WireStream, event
from tests.agent.test_human import compile_root
from tests.integration.test_process_gateway import ProcessFixture


class RunCancellationTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        self.cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("cancel_projection_v1", 1))

    def request(self, key="cancel-original"):
        return self.cancellation.request_cancel(self.identity,
            expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key=key)

    def rows(self):
        with self.db.snapshot() as connection:
            return tuple(connection.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                "(SELECT count(*) FROM artifacts),(SELECT count(*) FROM command_receipts)").fetchone())

    async def test_paused_boundary_cancels_without_another_graph_action_and_replays_receipts(self):
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        version = self.service.get(self.run["id"])["version"]
        request = self.request()
        self.assertEqual(request["status"], "cancelling")
        with patch.object(self.coordinator, "advance", side_effect=AssertionError("no active graph operation")):
            result = await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])
        self.assertEqual(result["status"], "cancelled")
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            self.assertEqual((row["status"], row["result_message_id"]), ("cancelled", result["result_message_id"]))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        before = self.rows()
        self.assertEqual(self.cancellation.request_cancel(self.identity, expected_run_version=version,
            idempotency_key="cancel-original"), request)
        with patch.object(self.coordinator, "drain_run", side_effect=AssertionError("receipt avoids drains")):
            self.assertEqual(await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"]), result)
        self.assertEqual(self.rows(), before)

    async def test_stale_version_or_conflicting_key_does_not_accept_another_command(self):
        version = self.service.get(self.run["id"])["version"]
        with self.assertRaisesRegex(AdmissionDenied, "RUN_VERSION_CONFLICT"):
            self.cancellation.request_cancel(self.identity, expected_run_version=version + 1, idempotency_key="stale")
        await self.next_segment()
        request = self.request()
        with self.assertRaises(IdempotencyConflict):
            self.cancellation.request_cancel(self.identity, expected_run_version=1, idempotency_key=request["command_id"])
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_fresh_coordinator_cannot_attest_historical_execution(self):
        request = self.request()
        from devflow.runtime.dispatch import GraphCoordinator
        foreign = RunCancellationService(self.scheduler, self.store,
            coordinator=GraphCoordinator(self.scheduler, self.driver_factory), models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("cancel_projection_v1", 1))
        with self.assertRaisesRegex(AdmissionDenied, "CANCELLATION_DRAIN_UNVERIFIED"):
            await foreign.settle_cancel(self.identity, command_id=request["command_id"], timeout=0.1)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0])
        await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])

    async def test_pending_input_and_prepared_batch_abandoned_without_claiming_application(self):
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Unapplied requirement"}, idempotency_key="guidance")
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        self.assertIsNotNone(batch)
        request = self.request()
        result = await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])
        with self.db.snapshot() as connection:
            application = connection.execute("SELECT * FROM input_applications").fetchone()
            entry = connection.execute("SELECT * FROM run_input_entries").fetchone()
            self.assertEqual(application["status"], "abandoned")
            self.assertEqual(loads(application["evidence"])["terminal_evidence_ref"], result["evidence_ref"])
            self.assertEqual((entry["status"], entry["not_applied_reason"]), ("not_applied", "RUN_CANCELLED"))
            self.assertEqual(connection.execute("SELECT applied_input_seq FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], 0)

    async def test_storage_failure_during_intent_still_closes_original_gates(self):
        version = self.service.get(self.run["id"])["version"]
        with patch.object(self.db, "transaction", side_effect=StorageError("unavailable")):
            with self.assertRaises(StorageError):
                self.cancellation.request_cancel(self.identity, expected_run_version=version, idempotency_key="failed")
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        with self.assertRaises(AdmissionDenied):
            await self.next_segment()
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT cancel_requested_at FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_old_epoch_cannot_cancel_owned_run(self):
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_IDENTITY_CONFLICT"):
            self.cancellation.request_cancel(replace(self.identity, execution_epoch=2),
                expected_run_version=self.run["version"], idempotency_key="old-owner")
        self.assertEqual(self.service.get(self.run["id"])["status"], "running")

    async def test_saved_input_confirmation_is_completed_before_terminal_disposition(self):
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Already saved input"}, idempotency_key="saved-input")
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        segment_id = self.segment()
        with patch.object(self.runtime.inputs, "confirm_application", side_effect=StorageError("after checkpoint")):
            with self.assertRaises(StorageError):
                await self.coordinator.apply_inputs(self.position, segment_id, batch)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM graph_segments WHERE id=?", (segment_id,)).fetchone()[0], "settled")
            self.assertEqual(connection.execute("SELECT status FROM input_applications").fetchone()[0], "prepared")
        request = self.request()
        with patch.object(self.coordinator, "apply_inputs", side_effect=AssertionError("no repeated graph input")):
            await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM input_applications").fetchone()[0], "confirmed")
            self.assertEqual(connection.execute("SELECT status FROM run_input_entries").fetchone()[0], "applied")
            self.assertEqual(connection.execute("SELECT applied_input_seq FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='input.applied'").fetchone()[0], 1)

    async def question(self, answer):
        self.question_before_plan = True
        for _ in range(16):
            if self.position.kind == "human_wait":
                break
            await self.next_segment()
        else:
            self.fail("Real graph did not enter question")
        binding = self.position.waits[0].binding
        if answer:
            question = self.human.get(self.identity, binding)
            self.human.answer(self.identity, binding, {"question_revision": binding.revision,
                "expected_question_version": question["version"], "disposition": "submitted",
                "values": {"target": "Keep this answer"}}, idempotency_key="answer")
        with self.db.snapshot() as connection:
            original = dict(connection.execute("SELECT * FROM questions WHERE id=?", (binding.wait_id,)).fetchone())
            intent = connection.execute("SELECT * FROM question_resume_intents WHERE question_id=?", (binding.wait_id,)).fetchone()
            original_intent = None if intent is None else dict(intent)
        request = self.request()
        with patch.object(self.coordinator, "resume", side_effect=AssertionError("cancel does not resume")):
            await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])
        with self.db.snapshot() as connection:
            current = dict(connection.execute("SELECT * FROM questions WHERE id=?", (binding.wait_id,)).fetchone())
            intent = connection.execute("SELECT * FROM question_resume_intents WHERE question_id=?", (binding.wait_id,)).fetchone()
            self.assertEqual(None if intent is None else dict(intent), original_intent)
            self.assertEqual(current["status"], "answered" if answer else "withdrawn")
            for key in ("answer_input_id", "wait_position", "entry_dispatch_id", "settled"):
                self.assertEqual(current[key], original[key])
            self.assertIsNone(connection.execute("SELECT blocking_question_id FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0])
            if answer:
                entry = connection.execute("SELECT status,payload FROM run_input_entries WHERE id=?", (original["answer_input_id"],)).fetchone()
                self.assertEqual(entry["status"], "not_applied")
                self.assertIn("Keep this answer", entry["payload"])

    async def test_unanswered_question_withdraws_without_consumption(self):
        await self.question(False)

    async def test_answered_question_keeps_answer_and_original_unconsumed_intent(self):
        await self.question(True)

    async def test_failed_terminal_transaction_keeps_input_and_claim_then_retries_once(self):
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Retain on rollback"}, idempotency_key="rollback-input")
        request = self.request()
        with self.db.snapshot() as connection:
            events = connection.execute("SELECT count(*) FROM run_events").fetchone()[0]
        with patch.object(self.cancellation.messages, "create", side_effect=sqlite3.OperationalError("injected write failure")):
            with self.assertRaises(sqlite3.OperationalError):
                await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], "cancelling")
            self.assertEqual(connection.execute("SELECT status FROM run_input_entries").fetchone()[0], "received")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events").fetchone()[0], events)
            self.assertEqual(connection.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 0)
        result = await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])
        self.assertEqual(result["status"], "cancelled")

    async def test_second_barrier_rejects_control_change_after_evidence_preparation(self):
        request = self.request()
        publish = self.store.publish_projection

        def change(*args, **kwargs):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_STOPPING"):
                self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "late-pause", "pause"))
            self.cancellation.request_cancel(self.identity,
                expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key="late-cancel")
            return publish(*args, **kwargs)

        with patch.object(self.store, "publish_projection", side_effect=change):
            with self.assertRaisesRegex(AdmissionDenied, "CANCELLATION_BASIS_CHANGED"):
                await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])
        self.assertEqual(self.service.get(self.run["id"])["status"], "cancelling")
        await self.cancellation.settle_cancel(self.identity, command_id=request["command_id"])


class StreamingCancellationTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    streaming = True

    def setUp(self):
        self.setup_agent()
        self.wire = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def response(self, spec, request):
        self.requests.append((spec.document()["role"], request))
        self.wire = WireStream([event({"type": "response.created", "sequence_number": 0,
            "response": {"id": "cancel_stream", "model": "offline", "status": "in_progress", "output": []}},
            "response.created")], entered=asyncio.Event(), release=asyncio.Event())
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.wire)

    async def test_cancellation_retires_actual_inflight_sdk_and_commits_only_after_original_graph(self):
        await self.prepare_first_request()
        active = asyncio.create_task(self.next_segment())
        try:
            async with asyncio.timeout(15):
                while self.wire is None:
                    if active.done():
                        active.result()
                    await asyncio.sleep(0.01)
                await self.wire.entered.wait()
            cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
                models=self.gateway, tools=self.tool_gateway,
                projection_policy=ApprovalRedactionPolicy("cancel_projection_v1", 1))
            accepted = cancellation.request_cancel(self.identity,
                expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key="inflight")
            result = await cancellation.settle_cancel(self.identity, command_id=accepted["command_id"], timeout=10)
            await active
            self.assertEqual(result["status"], "cancelled")
            self.assertTrue(self.wire.closed)
            with self.db.snapshot() as connection:
                attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
                self.assertIsNotNone(attempt["local_retirement_ref"])
                self.assertGreater(attempt["charged_tokens"], 0)
                self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
                self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
        finally:
            self.gateway.signal_stop(self.identity)
            if self.wire is not None:
                self.wire.release.set()
            await asyncio.wait_for(asyncio.gather(active, return_exceptions=True), 15)


class BeforeDispatchCancellationTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()

    async def test_claimed_run_without_first_reservation_cancels_without_constructing_a_driver(self):
        def forbidden(identity):
            raise AssertionError("No driver was ever required")

        coordinator = GraphCoordinator(self.scheduler, forbidden, human=self.human, inputs=self.runtime.inputs)
        cancellation = RunCancellationService(self.scheduler, self.store, coordinator=coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("cancel_projection_v1", 1))
        accepted = cancellation.request_cancel(self.identity,
            expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key="before-first-dispatch")
        result = await cancellation.settle_cancel(self.identity, command_id=accepted["command_id"])
        self.assertEqual(result["status"], "cancelled")
        with self.db.snapshot() as connection:
            for table in ("graph_segments", "model_attempts", "tool_calls", "workspace_claims"):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 1)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
            await coordinator.start(self.identity, "forbidden", {"identity": asdict(self.identity)})


@unittest.skipUnless(os.name == "nt", "Actual Windows preparation and disposal")
class ProcessCancellationTests(ProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def waiting(self):
        prepared = self.prepare()
        self.gateway.plan(prepared)
        request = self.journal.stage_approval(self.human, self.display, self.identity, "process", request_id="cancel_process")
        saver = await self.enterAsyncContext(open_checkpoint_store(self.data / "checkpoints.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler,
            lambda identity: DurableGraphAdapter(compile_root(saver, self.human), saver, identity), human=self.human)
        position = await self.coordinator.start(self.identity, "start", {"identity": asdict(self.identity),
            "wait_request": asdict(request), "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        position = await self.coordinator.advance(position, "prepare")
        self.position = await self.coordinator.advance(position, "enter")

        def forbidden(*args):
            raise AssertionError("This approval path has no model request")

        models = ModelGateway(self.db, self.scheduler, self.store, forbidden,
            source_check=forbidden, checkpoint_check=forbidden)
        self.cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=models, tools=self.gateway, projection_policy=ApprovalRedactionPolicy("cancel_projection_v1", 1))
        return self.cancellation.request_cancel(self.identity,
            expected_run_version=self.runs.get(self.run["id"])["version"], idempotency_key="cancel-process")

    async def test_pending_process_approval_cancels_without_start_and_preserves_wait(self):
        accepted = await self.waiting()
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("cancel never starts process")):
            await self.cancellation.settle_cancel(self.identity, command_id=accepted["command_id"])
        with self.db.snapshot() as connection:
            approval = connection.execute("SELECT status,settled,wait_position FROM approvals").fetchone()
            self.assertEqual((approval["status"], approval["settled"]), ("invalidated", 0))
            self.assertIsNotNone(approval["wait_position"])
            call = connection.execute("SELECT status,reservation_id,result FROM tool_calls").fetchone()
            self.assertEqual((call["status"], call["reservation_id"]), ("cancelled", None))
            self.assertEqual(loads(call["result"])["kind"], "not_started")
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
        self.assertEqual(self.journal._prepared, {})

    async def test_disposal_failure_keeps_claim_and_retry_releases_only_original_preparation(self):
        accepted = await self.waiting()
        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("DISPOSAL_FAILED")):
            with self.assertRaises(ExecutionError):
                await self.cancellation.settle_cancel(self.identity, command_id=accepted["command_id"])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "cancelled")
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs").fetchone()[0])
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("retry never starts process")):
            outcome = await self.cancellation.settle_cancel(self.identity, command_id=accepted["command_id"])
        self.assertEqual(outcome["status"], "cancelled")
        self.assertEqual(self.journal._prepared, {})


if __name__ == "__main__":
    unittest.main()
