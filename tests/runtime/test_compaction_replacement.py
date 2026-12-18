"""Original whole-history replacement, measured without successor authority."""

import asyncio
from dataclasses import asdict
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime import compaction_replacement as replacement
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.runtime import test_compaction_ready as ready_support
from tests.runtime import test_stopped_compaction as source_support


class _Fixture(source_support._StoppedCompactionFixture):
    graph_version = ready_support.CompactionReadyTests.graph_version
    state_schema_version = ready_support.CompactionReadyTests.state_schema_version
    gateway_protocol = ready_support.CompactionReadyTests.gateway_protocol
    adapter_version = ready_support.CompactionReadyTests.adapter_version
    driver_factory = ready_support.CompactionReadyTests.driver_factory
    asyncSetUp = ready_support.CompactionReadyTests.asyncSetUp
    at_child = ready_support.CompactionReadyTests.at_child
    logical_receipt = ready_support.CompactionReadyTests.logical_receipt
    accounting = ready_support.CompactionReadyTests.accounting
    drain_gateway = ready_support.CompactionReadyTests.drain_gateway
    rebuild_runtime = ready_support.CompactionReadyTests.rebuild_runtime
    compaction_checkpoint = ready_support.CompactionReadyTests.compaction_checkpoint
    retry_checkpoint = ready_support.CompactionReadyTests.retry_checkpoint
    resolve_model_retry = ready_support.CompactionReadyTests.resolve_model_retry
    prepare_summary = ready_support.CompactionReadyTests.prepare_summary
    http_transport = ready_support.CompactionReadyTests.http_transport
    response = ready_support.CompactionReadyTests.response
    to_summary_result = ready_support.CompactionReadyTests.to_summary_result
    attempt = ready_support.CompactionReadyTests.attempt
    register_request = ready_support.CompactionReadyTests.register_request
    accepted_summary = ready_support.CompactionReadyTests.accepted_summary
    checkpoint_rows = ready_support.CompactionReadyTests.checkpoint_rows
    assert_original_send = ready_support.CompactionReadyTests.assert_original_send

    async def prepare_ready(self, *, final_step=False):
        await self.accepted_summary(final_step=final_step)
        self.ready = await self.ready_service.register(self.position)
        self.replacement = replacement.CompactionReplacementService(self.coordinator, self.runtime)

    def originals(self):
        return self.rows(*ready_support._ORIGINAL_TABLES, "compaction_ready")

    def assert_no_replacement(self):
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts "
                "WHERE scope='compaction_replacement:loop'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM artifacts WHERE kind IN "
                "('compaction_replacement_input','compaction_replacement_evaluation')").fetchone()[0], 0)


class CompactionReplacementTests(_Fixture, unittest.IsolatedAsyncioTestCase):
    async def test_ready_required_then_no_benefit_replays_without_publication_or_send(self):
        await self.accepted_summary()
        self.replacement = replacement.CompactionReplacementService(self.coordinator, self.runtime)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_READY_REQUIRED"):
            await self.replacement.evaluate(self.position)
        self.assert_no_replacement()
        self.ready = await self.ready_service.register(self.position)
        before = self.originals()
        checkpoints = await self.checkpoint_rows()
        result = await self.replacement.evaluate(self.position)
        self.assertEqual(result.disposition, "no_benefit")
        self.assertGreater(result.replacement_measurement.request_bytes, result.original_measurement.request_bytes)
        self.assertEqual(self.originals(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        complete = self.rows(*before, "artifacts", "command_receipts")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("replacement republished")):
            replay = await replacement.CompactionReplacementService(self.coordinator, self.runtime).evaluate(self.position)
        self.assertEqual(replay, result)
        self.assertEqual(self.rows(*complete), complete)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_final_sql_fault_rolls_back_both_artifacts_and_receipt(self):
        await self.prepare_ready()
        before = self.rows(*self.originals(), "artifacts", "command_receipts")
        original = SqliteUnitOfWork.store_receipt
        reached = []

        def broken(tx, *args, **kwargs):
            result = original(tx, *args, **kwargs)
            if args[0] == "compaction_replacement:loop":
                reached.append(True)
                tx.execute("SELECT * FROM missing_replacement_commit_table")
            return result

        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=broken, autospec=True):
            with self.assertRaises(sqlite3.OperationalError):
                await self.replacement.evaluate(self.position)
        self.assertEqual(reached, [True])
        self.assert_no_replacement()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_pause_after_publication_refuses_commit_and_continue_reuses_original_ready(self):
        await self.prepare_ready()
        before = self.rows("model_steps", "model_attempts", "model_retirements", "compaction_ready", "artifacts")
        publish = self.store.publish_raw
        changed = []

        def pause(run_id, content):
            record = publish(run_id, content)
            if not changed:
                changed.append(True)
                self.scheduler.set_pause(PauseCommand("loop", 0, "replacement_pause", "pause"))
            return record

        with patch.object(self.store, "publish_raw", side_effect=pause):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await self.replacement.evaluate(self.position)
        self.assertEqual(changed, [True])
        self.assert_no_replacement()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.scheduler.set_pause(PauseCommand("loop", 1, "replacement_continue", "continue"))
        result = await self.replacement.evaluate(self.position)
        self.assertEqual(result.ready, self.ready)
        self.assert_original_send()

    async def test_source_invalidation_during_measurement_refuses_publication(self):
        await self.prepare_ready()
        before = self.rows("artifacts", "model_steps", "model_attempts", "compaction_ready")
        measure = replacement.measure_dispatch
        calls = []

        def invalidate(*args, **kwargs):
            result = measure(*args, **kwargs)
            calls.append(result)
            if len(calls) == 2:
                with self.db.transaction() as tx:
                    self.sources.invalidate(tx, run_id="loop", source_id="loop_trigger",
                        expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
                    tx.commit()
            return result

        with patch.object(replacement, "measure_dispatch", side_effect=invalidate):
            with self.assertRaises(AdmissionDenied):
                await self.replacement.evaluate(self.position)
        self.assertEqual(len(calls), 2)
        self.assert_no_replacement()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_cancelled_callers_keep_original_measurement_worker_and_read_gate(self):
        await self.prepare_ready()
        entered, release = Event(), Event()
        original = replacement.measure_dispatch

        def blocked(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                if not release.wait(25):
                    raise AssertionError("Original measurement was not released")
            return original(*args, **kwargs)

        with patch.object(replacement, "measure_dispatch", side_effect=blocked):
            caller = asyncio.create_task(self.replacement.evaluate(self.position))
            owner = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 15))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                for _ in range(2):
                    owner.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.advance(self.position, "replacement_busy")
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                self.assert_no_replacement()
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
        self.assertTrue(owner.cancelled())
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("cancelled result republished")):
            result = await self.replacement.evaluate(self.position)
        self.assertEqual(result.ready, self.ready)
        self.assert_original_send()

    async def test_damaged_receipt_faults_original_owner_without_republication(self):
        await self.prepare_ready()
        await self.replacement.evaluate(self.position)
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_replacement:loop'")
            tx.commit()
        before = self.rows(*self.originals(), "artifacts", "command_receipts")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("corrupt result republished")):
            with self.assertRaises(StorageError):
                await self.replacement.evaluate(self.position)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()


class UsefulCompactionReplacementTests(_Fixture, unittest.IsolatedAsyncioTestCase):
    history_padding = "Original historical detail remains unresolved. " * 180

    async def test_final_slot_useful_candidate_preserves_other_units_and_same_provider_measurement(self):
        await self.prepare_ready(final_step=True)
        before = self.originals()
        checkpoints = await self.checkpoint_rows()
        calls = []
        measure = replacement.measure_dispatch

        def measured(*args, **kwargs):
            result = measure(*args, **kwargs)
            calls.append((kwargs["provider"], canonical_bytes(args[1]), result))
            return result

        with patch.object(replacement, "measure_dispatch", side_effect=measured):
            result = await self.replacement.evaluate(self.position)
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0][0], calls[1][0])
        self.assertEqual(result.disposition, "useful")
        self.assertEqual(result.original_measurement.quality, "estimated")
        self.assertLess(result.replacement_measurement.input_tokens, result.original_measurement.input_tokens)
        self.assertLess(result.replacement_measurement.request_bytes, result.original_measurement.request_bytes)
        candidate = self.store.read_internal(result.input_ref, run_id="loop")
        evaluation = loads(self.store.read_internal(result.evaluation_ref, run_id="loop"))
        self.assertEqual(candidate, calls[1][1])
        self.assertEqual(self.store.read_internal(self.material.original.input_ref, run_id="loop"), calls[0][1])
        old, new = loads(calls[0][1]), loads(candidate)
        start, end = evaluation["original_message_interval"]
        self.assertEqual(new["messages"][:start], old["messages"][:start])
        self.assertEqual(new["messages"][start + 1:], old["messages"][end:])
        self.assertEqual({key: value for key, value in new.items() if key != "messages"},
                         {key: value for key, value in old.items() if key != "messages"})
        history = new["messages"][start]
        self.assertEqual(history["message"]["role"], "user")
        self.assertIsNone(history["continuation_ref"])
        self.assertEqual(history["message"]["content"].encode(), self.store.read_internal(self.ready.history_ref, run_id="loop"))
        self.assertEqual(evaluation["request"], asdict(self.ready.request))
        self.assertFalse(evaluation["adopted"])
        self.assertIsNone(evaluation["successor_step_id"])
        self.assertEqual(self.originals(), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assert_original_send()
