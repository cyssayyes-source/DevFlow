"""State12 selects and executes the registered useful successor explicitly."""

import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.compaction_link_documents import encode_compaction_link_document
from devflow.agent.fallback_run import compile_compaction_fallback_run_graph
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.runtime.compaction_continuation import ActiveCompactionContinuation
from devflow.runtime.compaction_execution import ActiveSuccessorAdoption
from devflow.runtime.compaction_fallback_steps import ActiveFallbackPreparation
from devflow.runtime.compaction_successor_records import require_successor_record
from devflow.runtime.compaction_successor_steps import ActiveSuccessorPreparation
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from tests.runtime import test_successor_execution as execution_support
from tests.runtime import test_successor_preparation_live as preparation_support


class State12SuccessorFixture(execution_support.SuccessorExecutionFixture):
    graph_version = FALLBACK_GRAPH_VERSION
    state_schema_version = FALLBACK_STATE_VERSION

    def driver_factory(self, identity):
        self.continuation = ActiveCompactionContinuation(self.coordinator, self.runtime)
        self.fallback_preparation = ActiveFallbackPreparation(self.coordinator, self.runtime)
        self.successor_active = ActiveSuccessorPreparation(self.coordinator, self.runtime)
        self.successor_adoption = ActiveSuccessorAdoption(self.coordinator, self.runtime)
        graph = compile_compaction_fallback_run_graph(self.runtime, self.saver,
            logical_runtime=self.runtime, retry_resolver=self, compaction_runtime=self.active,
            successor_runtime=self.successor_active, adoption_runtime=self.successor_adoption,
            fallback_runtime=self, max_tool_calls=1)
        self.driver = DurableGraphAdapter(graph, self.saver, identity)
        self.addAsyncCleanup(self.stop_driver, self.driver)
        return self.driver

    async def load_compaction_continuation(self, identity, request):
        return await self.continuation.load_compaction_continuation(identity, request)

    async def prepare_fallback_step(self, identity, fallback):
        return await self.fallback_preparation.prepare_fallback_step(identity, fallback)


class State12SuccessorTests(State12SuccessorFixture, unittest.IsolatedAsyncioTestCase):
    async def test_useful_route_sends_adopted_successor_and_registers_original_role(self):
        load = self.load_compaction_continuation
        routes = []

        async def checked_route(identity, request):
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_CONTINUATION_REQUIRED"):
                await self.coordinator.at_successor_route(identity, request,
                    lambda position: self.fail("State12 used the old successor route"))
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_CONTINUATION_REQUIRED"):
                await self.successor_active.load_compaction_successor(identity, request)
            result = await load(identity, request)
            routes.append(result)
            return result

        with patch.object(self, "load_compaction_continuation", side_effect=checked_route):
            await execution_support.SuccessorExecutionTests.test_original_adopted_successor_sends_and_registers_its_role_once(self)
        self.assertEqual(routes, [self.successor])
        root = await self.driver.graph.aget_state(self.driver.config)
        self.assertEqual(root.values["compaction_continuation_kind"], "successor")
        self.assertEqual(root.values["compaction_successor"], loads(encode_compaction_link_document(self.successor)))
        self.assertIsNone(root.values["compaction_fallback"])
        with self.db.transaction() as tx:
            original = require_successor_record(tx, self.identity, self.successor.request)
            self.assertEqual(self.sources.current_basis(tx, self.identity), original.basis)
            self.assertIsNone(tx.execute("SELECT 1 FROM compaction_fallbacks WHERE run_id=?",
                                         (self.identity.run_id,)).fetchone())

    async def test_retry_keeps_original_successor_link_input_and_logical_count(self):
        await execution_support.SuccessorExecutionTests.test_original_retry_reuses_step_and_adoption_without_counting_or_new_request(self)

    async def test_final_send_rechecks_current_sources(self):
        await execution_support.SuccessorExecutionTests.test_final_send_rechecks_current_sources_after_original_factory(self)

    async def test_cancelled_waiter_retains_original_close_and_retirement(self):
        await execution_support.SuccessorExecutionTests.test_cancelled_waiter_and_original_stop_join_successor_close_before_retirement(self)

    async def test_last_summary_slot_returns_typed_successor_limit_without_adoption(self):
        await preparation_support.SuccessorPreparationTests.test_summary_in_last_slot_produces_original_typed_limit_without_step_or_link(self)
        self.assertEqual(self.rows("compaction_adoptions")["compaction_adoptions"], [])


if __name__ == "__main__":
    unittest.main()
