"""Reopen a production facade at the original unsent model checkpoint.

The RunGraph, role/source services, Gateways and both SQLite stores are actual
implementations. SDK HTTP replies and the composition root are test fixtures.
This tests a stopped same-epoch driver, not process death or A6 epoch takeover.
"""

import asyncio
from dataclasses import asdict
import unittest

from contracts.validation import loads
from devflow.agent.role_instructions import role_instruction
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.artifacts import ArtifactRef
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class AgentRuntimeRecoveryContract(AgentRuntimeFixture):
    def setUp(self):
        self.verified_steps = []
        self.drivers = []
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def driver_factory(self, identity):
        driver = super().driver_factory(identity)
        self.drivers.append(driver)
        return driver

    async def checkpoint_check(self, identity, step):
        driver = self.driver
        await driver.verify_prepared_step(identity, step)
        self.verified_steps.append((driver, step.model_step_id))

    def coordinator_for(self, saver):
        self.saver = saver
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory,
            human=self.human, inputs=self.runtime.inputs)
        return self.coordinator

    def original_facts(self, request_id):
        with self.db.snapshot() as connection:
            request = dict(connection.execute("SELECT * FROM agent_role_requests WHERE id=?", (request_id,)).fetchone())
            step = dict(connection.execute("SELECT * FROM model_steps WHERE request_id=?", (request_id,)).fetchone())
            assembly = dict(connection.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=?", (request_id,)).fetchone())
            instruction = dict(connection.execute(
                "SELECT * FROM agent_role_configurations WHERE run_id=? AND role='planner'", (self.run["id"],)).fetchone())
        return request, step, assembly, instruction

    async def test_rebuilt_facade_sends_from_original_checkpoint_and_completes_four_roles(self):
        checkpoint = self.root / "facade_recovery.sqlite3"
        with self.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()[0]

        async with open_checkpoint_store(checkpoint) as saver:
            coordinator = self.coordinator_for(saver)
            self.position = await coordinator.start(self.identity, self.segment(), {
                "identity": asdict(self.identity), "trigger_ref": trigger,
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            })
            for _ in range(8):
                if any(task.node == "request_once" for task in self.position.tasks):
                    break
                await self.next_segment()
            else:
                self.fail("First nested model request checkpoint was not reached")

            original_position = self.position
            with self.db.snapshot() as connection:
                requests = connection.execute("SELECT id FROM agent_role_requests").fetchall()
                self.assertEqual(len(requests), 1)
                request_id = requests[0]["id"]
                self.assertEqual(connection.execute("SELECT count(*) FROM model_steps").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
            original = self.original_facts(request_id)
            input_reference = ArtifactRef(**loads(original[1]["request"])["input_ref"])
            original_input = self.store.read_internal(input_reference, run_id=self.run["id"])
            instruction = role_instruction("planner")
            self.assertEqual(loads(original_input)["messages"][0]["message"], {
                "role": "system", "content": instruction.content.decode(), "tool_calls": [],
                "tool_call_id": None, "tool_outcome": None,
            })
            self.assertEqual((self.requests, self.credential_reads, self.transports, self.verified_steps), ([], [], [], []))
            drain = await self.driver.stop_and_drain(timeout=5)
            self.assertTrue(drain.driver_stopped and drain.writers_stopped)
            self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))
            self.assertEqual(await self.driver.inspect(), original_position)
            self.assertTrue(await coordinator.drain_cleanup())
            self.assertTrue(await self.gateway.drain(timeout=5))

        original_drivers = tuple(self.drivers)
        original_runtime, original_gateway = self.runtime, self.gateway
        self.rebuild_runtime()
        self.assertIsNot(self.runtime, original_runtime)
        self.assertIsNot(self.gateway, original_gateway)
        self.assertEqual(self.original_facts(request_id), original)
        self.assertEqual(self.store.read_internal(input_reference, run_id=self.run["id"]), original_input)

        async with open_checkpoint_store(checkpoint) as saver:
            coordinator = self.coordinator_for(saver)
            inspection = self.driver_factory(self.identity)
            self.assertEqual(await inspection.inspect(), original_position)
            self.assertTrue((await inspection.stop_and_drain(timeout=5)).writers_stopped)
            self.position = original_position
            for _ in range(35):
                if self.position.kind == "completion_candidate":
                    break
                await self.next_segment()
            else:
                self.fail("Reopened production facade did not reach completion candidate")
            self.assertEqual(self.position.next_nodes, ("completion_gate",))
            values = (await self.driver.graph.aget_state(self.driver.config)).values
            self.assertTrue(await coordinator.drain_cleanup())

        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "evaluator", "reporter"])
        self.assertEqual(len(self.verified_steps), 4)
        self.assertEqual(len({step_id for _, step_id in self.verified_steps}), 4)
        self.assertEqual(self.verified_steps[0][1], request_id)
        self.assertTrue(all(driver not in original_drivers for driver, _ in self.verified_steps))
        self.assertEqual(len(self.transports), 4)
        self.assertEqual(len(self.credential_reads), 4)
        for role, request in self.requests:
            body = loads(request.content)
            first_message = body["input" if self.provider_id == "openai" else "messages"][0]
            self.assertEqual(first_message["role"], "system")
            self.assertEqual(first_message["content"], role_instruction(role).content.decode())
            self.assertEqual(body["stream"], self.streaming)
            if self.provider_id == "deepseek":
                self.assertEqual(body["thinking"], {"type": "enabled" if self.thinking else "disabled"})

        final = self.original_facts(request_id)
        self.assertEqual((final[0], final[2], final[3]), (original[0], original[2], original[3]))
        for key in ("id", "request_id", "role", "request", "request_hash", "basis", "input_artifact_id",
                    "input_hash", "input_bound", "counter_version", "expected_output_schema"):
            self.assertEqual(final[1][key], original[1][key], key)
        self.assertEqual(self.store.read_internal(input_reference, run_id=self.run["id"]), original_input)
        with self.db.snapshot() as connection:
            for table, expected in (("agent_role_requests", 4), ("model_steps", 4), ("model_attempts", 4),
                    ("role_candidates", 4), ("agent_plans", 1), ("agent_step_acceptances", 1),
                    ("agent_completion_candidates", 1), ("tool_calls", 0)):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], expected, table)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts WHERE status<>'completed' OR local_retirement_ref IS NULL").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status<>'settled'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT status FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0], "running")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
            self.assertEqual(values["completion"], connection.execute("SELECT id FROM agent_completion_candidates").fetchone()[0])


class OpenAIRecoveryTests(AgentRuntimeRecoveryContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class OpenAIStreamingRecoveryTests(OpenAIRecoveryTests):
    streaming = True


class DeepSeekRecoveryTests(AgentRuntimeRecoveryContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


class DeepSeekStreamingRecoveryTests(DeepSeekRecoveryTests):
    streaming = True
    thinking = True


if __name__ == "__main__":
    unittest.main()
