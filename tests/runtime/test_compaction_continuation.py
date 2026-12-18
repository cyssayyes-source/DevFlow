"""State12 selects only the original durable decision, without another send."""

import asyncio
from dataclasses import asdict
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.fallback_run import compile_compaction_fallback_run_graph, fallback
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.context.builder import canonical_bytes
from devflow.runtime.compaction_continuation import ActiveCompactionContinuation
from devflow.runtime.compaction_fallback import CompactionFallbackService
from devflow.runtime.compaction_successor import CompactionSuccessorService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.runtime import test_compaction_replacement as support
from tests.runtime import test_compaction_successor as successor_support


class _Fixture(support._Fixture):
    graph_version = FALLBACK_GRAPH_VERSION
    state_schema_version = FALLBACK_STATE_VERSION
    dispatch_timeout_seconds = 30

    def driver_factory(self, identity):
        if not hasattr(self, "continuation"):
            self.continuation = ActiveCompactionContinuation(self.coordinator, self.runtime)
        graph = compile_compaction_fallback_run_graph(self.runtime, self.saver,
            logical_runtime=self.runtime, retry_resolver=self, compaction_runtime=self.active,
            successor_runtime=self, adoption_runtime=self, fallback_runtime=self, max_tool_calls=1)
        self.driver = DurableGraphAdapter(graph, self.saver, identity)
        self.addAsyncCleanup(self.stop_driver, self.driver)
        return self.driver

    async def load_compaction_continuation(self, identity, request):
        return await self.continuation.load_compaction_continuation(identity, request)

    async def prepare_fallback_step(self, *args):
        raise AdmissionDenied("COMPACTION_FALLBACK_PREPARATION_NOT_CONNECTED")

    async def prepare_successor_step(self, *args):
        raise AssertionError("Route acceptance cannot prepare a successor")

    async def require_successor_adopted(self, *args):
        raise AssertionError("Route acceptance cannot adopt a successor")

    async def decide(self, *, rejected=False):
        if rejected:
            await self.prepare_summary()
            invalid = loads(self.summary_text)
            invalid["execution_observations"] = []
            self.summary_text = canonical_bytes(invalid).decode()
            await self.to_summary_result()
        else:
            await self.prepare_ready()
            await self.replacement.evaluate(self.position)
        self.original_position = self.position
        self.decision = await CompactionFallbackService(self.coordinator, self.runtime).register(self.position)
        return self.decision

    def immutable_rows(self):
        return self.rows("model_steps", "model_attempts", "model_retirements", "artifacts", "command_receipts",
            "budget_accounts", "role_candidates", "compaction_ready", "compaction_fallbacks",
            "compaction_candidate_fallbacks", "compaction_successors", "compaction_adoptions")


class CompactionContinuationTests(_Fixture, unittest.IsolatedAsyncioTestCase):
    async def test_active_route_revalidates_existing_decision_and_replays_without_writes(self):
        original = await self.decide()
        before = self.immutable_rows()
        load = self.continuation.load_compaction_continuation
        observed = []

        async def twice(identity, request):
            first = await load(identity, request)
            with patch.object(self.store, "publish_raw", side_effect=AssertionError("Route published bytes")):
                second = await ActiveCompactionContinuation(self.coordinator, self.runtime).load_compaction_continuation(
                    identity, request)
            self.assertEqual(first, second)
            observed.append(first)
            self.assertEqual(self.immutable_rows(), before)
            return first

        with patch.object(self.continuation, "load_compaction_continuation", side_effect=twice):
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("fallback",))
        root = await self.driver.graph.aget_state(self.driver.config)
        selected = fallback(root.values["compaction_fallback"])
        self.assertEqual(observed, [selected])
        self.assertEqual((selected.result, selected.original_input_ref, selected.decision_ref),
                         (original.result, original.original_input_ref, original.decision_ref))
        self.assertEqual(root.values["model_request"], asdict(original.result.request.original_request))
        self.assertEqual(self.immutable_rows(), before)
        self.assert_original_send()
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await load(self.identity, original.result.request)

    async def test_invalid_candidate_route_preserves_original_rejection_and_ordinary_input(self):
        original = await self.decide(rejected=True)
        self.assertEqual(original.disposition, "candidate_invalid")
        before = self.immutable_rows()
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Route republished rejection")):
            await self.next_segment()
        root = await self.driver.graph.aget_state(self.driver.config)
        selected = fallback(root.values["compaction_fallback"])
        self.assertEqual(selected.decision_ref, original.decision_ref)
        self.assertEqual(selected.original_input_ref, self.material.original.input_ref)
        self.assertEqual(self.immutable_rows(), before)
        self.assert_original_send()

    async def test_missing_decision_refuses_without_registering_or_sending(self):
        await self.prepare_ready()
        before = self.immutable_rows()
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_CONTINUATION_REQUIRED"):
            await self.next_segment()
        self.assertEqual(self.immutable_rows(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_pause_during_revalidation_refuses_route_without_new_facts(self):
        await self.decide()
        before = self.immutable_rows()
        verify = self.continuation.fallback.verify_registered

        def paused(value):
            verify(value)
            self.scheduler.set_pause(PauseCommand("loop", 0, "route_pause", "pause"))

        with patch.object(self.continuation.fallback, "verify_registered", side_effect=paused):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
                await self.next_segment()
        for table in ("model_steps", "model_attempts", "model_retirements", "artifacts", "compaction_fallbacks"):
            self.assertEqual(self.immutable_rows()[table], before[table])
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()

    async def test_corrupt_decision_receipt_faults_before_route(self):
        await self.decide()
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_fallback:loop'")
            tx.commit()
        before = self.immutable_rows()
        with self.assertRaises(StorageError):
            await self.next_segment()
        self.assertEqual(self.immutable_rows(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assert_original_send()

    async def test_cancelled_dispatch_retains_reader_until_original_worker_ends(self):
        await self.decide()
        before = self.immutable_rows()
        entered, release = Event(), Event()
        verify = self.continuation.fallback.verify_registered

        def blocked(value):
            entered.set()
            if not release.wait(30):
                raise AssertionError("Original route worker was not released")
            verify(value)

        with patch.object(self.continuation.fallback, "verify_registered", side_effect=blocked):
            caller = asyncio.create_task(self.next_segment())
            owner = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 20))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
                self.coordinator.stop_all()
                self.assertFalse(await self.coordinator.drain_for_termination(self.identity, timeout=0.01))
            finally:
                release.set()
                await asyncio.gather(caller, *(() if owner is None else (owner,)), return_exceptions=True)
                self.assertTrue(await self.coordinator.drain_for_termination(self.identity, timeout=20))
        self.assertFalse(await self.coordinator.drain_run(self.identity, timeout=0.01))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status='unknown'").fetchone()[0], 1)
        self.assertEqual(self.immutable_rows(), before)
        self.assert_original_send()

    async def test_material_receipt_corruption_during_revalidation_faults(self):
        await self.decide()
        service = self.continuation.fallback.inspector.material
        bind = service._bind_material

        def corrupt(loaded):
            material = bind(loaded)
            with self.db.transaction() as tx:
                tx.execute("UPDATE command_receipts SET request_hash=? WHERE scope='compaction_material:loop'",
                           ("0" * 64,))
                tx.commit()
            return material

        before = self.immutable_rows()
        with patch.object(service, "_bind_material", side_effect=corrupt):
            with self.assertRaisesRegex(StorageError, "COMPACTION_FALLBACK_CORRUPT"):
                await self.next_segment()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        for table in ("model_steps", "model_attempts", "model_retirements", "artifacts", "compaction_fallbacks"):
            self.assertEqual(self.immutable_rows()[table], before[table])
        self.assert_original_send()


class UsefulCompactionContinuationTests(_Fixture, unittest.IsolatedAsyncioTestCase):
    history_padding = successor_support.CompactionSuccessorTests.history_padding

    async def test_registered_successor_routes_before_preparation_and_adoption(self):
        await self.prepare_ready()
        measured = await self.replacement.evaluate(self.position)
        self.assertEqual(measured.disposition, "useful")
        successor = await CompactionSuccessorService(self.coordinator, self.runtime).register(self.position)
        before = self.immutable_rows()
        self.assertEqual(before["compaction_adoptions"], [])
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("Route republished successor")):
            await self.next_segment()
        self.assertEqual(self.position.next_nodes, ("successor",))
        root = await self.driver.graph.aget_state(self.driver.config)
        self.assertEqual(root.values["compaction_continuation_kind"], "successor")
        self.assertIsNone(root.values["compaction_fallback"])
        self.assertEqual(root.values["model_request"], asdict(successor.compaction.original_request))
        self.assertEqual(self.immutable_rows(), before)
        self.assert_original_send()


if __name__ == "__main__":
    unittest.main()
