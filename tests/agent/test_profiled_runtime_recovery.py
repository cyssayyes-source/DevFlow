"""Consume fixed Run profiles and stopped boundaries through real dual stores.

Workspace observation and SDK HTTP are fixtures. This covers stopped same-epoch
reconstruction, not process takeover, a production pump, or paid model calls.
"""

import asyncio
from dataclasses import asdict
import unittest

from contracts.validation import loads
from devflow.agent.role_instructions import role_instruction
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunService
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class ProfiledRecoveryContract(AgentRuntimeFixture):
    def setUp(self):
        self.setup_agent()
        self.legacy_run = self.run
        self.service = self.reopen_service()
        self.frozen_profile = FrozenRunProfile.create(
            profile_id="b_profiled_recovery", profile_version=1,
            provider_binding=self.binding, model_binding=self.model,
            catalog=self.catalog, actor_tools=self.actor_tools, capabilities=self.capabilities,
            graph_version="b-profiled-recovery-v1", state_schema_version=3, max_tool_calls=1,
            max_output_tokens=777, timeout_seconds=13, streaming=self.streaming,
            capacity=self.capacity, estimate_policy=self.policy,
            requirements=self.requirements, loop_policy=self.loop_policy,
        )
        request = {
            "text": "Explain the original requirement", "execution_mode": "controlled_local",
            "model": {key: self.profile[key] for key in ("provider_id", "model_id", "api_profile")}
                | {"configuration_ref": self.binding.config_id},
            "budget": {"max_model_attempts": 20, "max_attempts_per_step": 2,
                "max_total_tokens": 1000000, "max_output_tokens_per_attempt": 1000,
                "max_active_seconds": 600, "deadline_seconds": 3600, "max_graph_steps": 100},
        }
        self.run = self.service.create_profiled("third", request, idempotency_key="profile-recovery",
            profiles=TrustedRunProfiles((self.frozen_profile,)))
        self.assertEqual(self.run["status"], "queued")
        self.service = self.reopen_service()
        self.assertEqual(self.service.create_profiled("third", request, idempotency_key="profile-recovery",
            profiles=TrustedRunProfiles(())), self.run)
        self.assertEqual(self.service.runtime_profile(self.run["id"]), self.frozen_profile)
        self.identity = self.scheduler.schedule(self.run["id"])
        self.rebuild_runtime()
        self.runtime.configure_from_run(self.identity, self.service)
        self.verified_steps = []
        self.boundaries = []

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def reopen_service(self):
        return RunService(self.db, self.catalog_manager.metadata,
            observe_root=self.service._observe_root, health=self.scheduler.health)

    def rows(self, table):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(
                f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid", (self.run["id"],))]

    def stored_configuration(self):
        return (self.service.configuration(self.run["id"]), self.rows("agent_configurations"),
            self.rows("agent_role_configurations"), self.rows("context_tool_exposures"))

    def assert_profile_configuration(self):
        profile = self.frozen_profile.document()
        self.assertEqual(self.identity.graph_version, profile["graph_version"])
        self.assertEqual(self.identity.state_schema_version, profile["state_schema_version"])
        configuration = self.rows("agent_configurations")
        self.assertEqual(len(configuration), 1)
        for key in ("requirements", "loop_policy"):
            self.assertEqual(loads(configuration[0][key]), profile[key])
        roles = self.rows("agent_role_configurations")
        self.assertEqual({row["role"] for row in roles}, {"planner", "actor", "evaluator", "reporter"})
        for row in roles:
            dispatch = loads(row["dispatch_spec"])
            self.assertEqual(dispatch["run_id"], self.run["id"])
            self.assertEqual(dispatch["role"], row["role"])
            for key in ("provider_binding", "model_binding", "tool_catalog", "max_output_tokens",
                    "timeout_seconds", "streaming", "capacity", "estimate_policy"):
                self.assertEqual(dispatch[key], profile[key], (row["role"], key))
            instruction = profile["role_instructions"][row["role"]]
            self.assertEqual(row["instruction_hash"], instruction["sha256"])
            self.assertEqual(row["instruction_version"], instruction["version"])
            self.assertEqual(row["expected_output_schema"], instruction["expected_schema"])

    async def checkpoint_check(self, identity, step):
        await self.driver.verify_prepared_step(identity, step)
        self.verified_steps.append((self.driver, step.model_step_id))

    def coordinator_for(self, saver):
        self.saver = saver
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory,
            human=self.human, inputs=self.runtime.inputs)
        return self.coordinator

    async def read_boundary(self):
        facts = await self.driver.inspect_stopped_boundary(self.position)
        self.assertEqual(facts.position, self.position)
        self.assertEqual(facts.control_status, "not_control")
        self.assertIsNone(facts.control_reason)
        self.assertIsNone(facts.model_retry)
        if self.position.kind != "completion_candidate":
            self.assertIsNone(facts.completion_candidate_ref)
        self.boundaries.append(facts)
        return facts

    async def next_segment(self):
        await super().next_segment()
        return await self.read_boundary()

    async def test_profile_reopen_preserves_four_role_dispatch_and_exact_boundaries(self):
        self.assert_profile_configuration()
        original_configuration = self.stored_configuration()
        checkpoint = self.root / "profiled_recovery.sqlite3"
        with self.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                (self.run["id"],)).fetchone()[0]

        async with open_checkpoint_store(checkpoint) as saver:
            coordinator = self.coordinator_for(saver)
            self.position = await coordinator.start(self.identity, self.segment(), {
                "identity": asdict(self.identity), "trigger_ref": trigger,
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            })
            await self.read_boundary()
            for _ in range(8):
                if any(task.node == "request_once" for task in self.position.tasks):
                    break
                await self.next_segment()
            else:
                self.fail("Original unsent request was not reached")
            original_position = self.position
            original_boundary = await self.read_boundary()
            steps = self.rows("model_steps")
            self.assertEqual(len(steps), 1)
            original_step = steps[0]
            reference = ArtifactRef(**loads(original_step["request"])["input_ref"])
            original_input = self.store.read_internal(reference, run_id=self.run["id"])
            self.assertEqual((self.requests, self.credential_reads, self.transports, self.verified_steps),
                ([], [], [], []))
            self.assertEqual(self.rows("model_attempts"), [])
            self.assertTrue(await coordinator.drain_cleanup())
            self.assertTrue(await self.gateway.drain(timeout=5))
            original_driver = self.driver

        original_runtime = self.runtime
        self.service = self.reopen_service()
        self.rebuild_runtime()
        self.runtime.configure_from_run(self.identity, self.service)
        self.assertIsNot(self.runtime, original_runtime)
        self.assert_profile_configuration()
        self.assertEqual(self.stored_configuration(), original_configuration)
        self.assertEqual(self.rows("model_steps"), [original_step])
        self.assertEqual(self.store.read_internal(reference, run_id=self.run["id"]), original_input)

        async with open_checkpoint_store(checkpoint) as saver:
            coordinator = self.coordinator_for(saver)
            inspection = self.driver_factory(self.identity)
            self.assertEqual(await inspection.inspect(), original_position)
            self.assertTrue((await inspection.stop_and_drain(timeout=5)).writers_stopped)
            self.assertEqual(await inspection.inspect_stopped_boundary(original_position), original_boundary)
            self.position = original_position
            for _ in range(35):
                if self.position.kind == "completion_candidate":
                    break
                await self.next_segment()
            else:
                self.fail("Rebuilt profiled Run did not reach its completion candidate")
            facts = await self.read_boundary()
            await self.driver.verify_completion_candidate(self.position, facts.completion_candidate_ref)
            self.assertTrue(await coordinator.drain_cleanup())

        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "evaluator", "reporter"])
        self.assertEqual(len(self.transports), 4)
        self.assertEqual(len(self.credential_reads), 4)
        self.assertEqual(len(self.verified_steps), 4)
        self.assertEqual(len({step for _, step in self.verified_steps}), 4)
        self.assertEqual(self.verified_steps[0][1], original_step["id"])
        self.assertTrue(all(driver is not original_driver for driver, _ in self.verified_steps))
        for role, request in self.requests:
            body = loads(request.content)
            messages = body["input" if self.provider_id == "openai" else "messages"]
            self.assertEqual(messages[0]["role"], "system")
            self.assertEqual(messages[0]["content"], role_instruction(role).content.decode())
            self.assertIs(body["stream"], self.streaming)
            self.assertEqual(body["max_output_tokens" if self.provider_id == "openai" else "max_tokens"], 777)
            self.assertEqual(body.get("tools", []), [])
            if self.provider_id == "deepseek":
                self.assertEqual(body["thinking"], {"type": "enabled" if self.thinking else "disabled"})
        self.assertEqual(self.stored_configuration(), original_configuration)
        final_step = self.rows("model_steps")[0]
        for key in ("id", "request", "request_hash", "basis", "input_hash", "input_bound", "counter_version"):
            self.assertEqual(final_step[key], original_step[key], key)
        self.assertEqual(self.store.read_internal(reference, run_id=self.run["id"]), original_input)
        for table, count in (("model_steps", 4), ("model_attempts", 4), ("role_candidates", 4),
                ("agent_plans", 1), ("agent_step_acceptances", 1),
                ("agent_completion_candidates", 1), ("tool_calls", 0)):
            self.assertEqual(len(self.rows(table)), count, table)
        self.assertTrue(all(row["status"] == "completed" and row["local_retirement_ref"] is not None
            for row in self.rows("model_attempts")))
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        self.assertEqual(facts.completion_candidate_ref, self.rows("agent_completion_candidates")[0]["id"])
        self.assertEqual(self.service.get(self.run["id"])["status"], "running")
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'",
                (self.run["id"],)).fetchone()[0], 0)
        self.assertEqual(self.service.get(self.legacy_run["id"])["status"], "running")


class OpenAIProfiledRecoveryTests(ProfiledRecoveryContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class OpenAIStreamingProfiledRecoveryTests(OpenAIProfiledRecoveryTests):
    streaming = True


class DeepSeekProfiledRecoveryTests(ProfiledRecoveryContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


class DeepSeekStreamingProfiledRecoveryTests(DeepSeekProfiledRecoveryTests):
    streaming = True
    thinking = True


if __name__ == "__main__":
    unittest.main()
