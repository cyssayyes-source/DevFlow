"""Actual root preparation refuses fixed mandatory overflow before model I/O."""

import asyncio
from dataclasses import asdict
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import ContextError
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.context import CapacityPolicy
from devflow.application.common.errors import IdempotencyConflict
from devflow.tools.validation import canonical_bytes
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class FacadeCapacityContract(AgentRuntimeFixture):
    streaming = True

    def setUp(self):
        original = AgentRuntimeService.configure

        def configure(runtime, identity, *, requirements, loop_policy, dispatches):
            self.capacity = CapacityPolicy(1100, 100, 1000, 0)
            self.specs = tuple(FrozenModelDispatchSpec(canonical_bytes({**spec.document(),
                "capacity": asdict(self.capacity)})) for spec in dispatches)
            original(runtime, identity, requirements=requirements, loop_policy=loop_policy, dispatches=self.specs)

        with patch.object(AgentRuntimeService, "configure", new=configure):
            self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_mandatory_capacity_refusal_preserves_sources_and_fixed_configuration(self):
        await self.open_graph()
        with self.db.snapshot() as connection:
            original = [dict(row) for row in connection.execute("SELECT * FROM agent_role_configurations ORDER BY role")]
        expanded = []
        for row in original:
            value = loads(row["dispatch_spec"])
            value["capacity"] = asdict(CapacityPolicy(100000, 90000, 1000, 1000))
            expanded.append(FrozenModelDispatchSpec(canonical_bytes(value)))
        with self.assertRaises(IdempotencyConflict):
            self.runtime.configure(self.identity, requirements=self.requirements,
                loop_policy=self.loop_policy, dispatches=tuple(expanded))
        with self.assertRaisesRegex(ContextError, "Mandatory context or replay units exceed") as refused:
            for _ in range(8):
                await self.next_segment()
        self.assertEqual(refused.exception.code, "CONTEXT_LIMIT_EXCEEDED")
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))
        self.assertTrue(await self.coordinator.drain_cleanup())
        drain = await self.driver.stop_and_drain(timeout=5)
        self.assertTrue(drain.driver_stopped and drain.writers_stopped)
        self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))
        with self.db.snapshot() as connection:
            current = [dict(row) for row in connection.execute("SELECT * FROM agent_role_configurations ORDER BY role")]
            self.assertEqual(current, original)
            for table in ("generic_context_assemblies", "model_steps", "model_attempts", "tool_calls", "agent_completion_candidates"):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status='unknown'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM budget_accounts").fetchone()[0], 0)
        self.rebuild_runtime()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_NOT_READY"):
            self.runtime.configure(self.identity, requirements=self.requirements,
                loop_policy=self.loop_policy, dispatches=tuple(expanded))
        with self.db.snapshot() as connection:
            self.assertEqual([dict(row) for row in connection.execute("SELECT * FROM agent_role_configurations ORDER BY role")], original)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))


class OpenAIFacadeCapacityTests(FacadeCapacityContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekFacadeCapacityTests(FacadeCapacityContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
