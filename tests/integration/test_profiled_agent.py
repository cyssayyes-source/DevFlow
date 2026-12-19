"""Consume a persisted trusted profile with real services and offline SDK HTTP.

The fixture retains an unrelated legacy Run. The profiled Run has its own real
workspace, and only its first model request is sent; this is not a public pump.
"""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import os
import sqlite3
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.role_instructions import role_instruction
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunCreationError, RunService
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_agent_runtime as agent_fixture


@unittest.skipUnless(os.name == "nt", "Uses the real Windows workspace identity")
class ProfiledAgentTests(agent_fixture.AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"

    def setUp(self):
        self.setup_agent()
        self.legacy_run = self.run
        self.legacy_identity = self.identity
        self.setup_native_read()
        self.service = self.run_service()
        self.frozen_profile = FrozenRunProfile.create(
            profile_id="profiled_agent", profile_version=1,
            provider_binding=self.binding, model_binding=self.model, catalog=self.catalog,
            actor_tools=self.actor_tools, capabilities=self.capabilities,
            graph_version="agent-runtime-v2", state_schema_version=3, max_tool_calls=1,
            max_output_tokens=1000, timeout_seconds=10, streaming=False,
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
        self.run = self.service.create_profiled(self.session_id, request, idempotency_key="profiled-agent",
            profiles=TrustedRunProfiles((self.frozen_profile,)))
        self.identity = self.scheduler.schedule(self.run["id"])
        self.rebuild_runtime()
        self.verified_steps = []

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def run_service(self):
        return RunService(self.db, self.catalog_manager.metadata,
            observe_root=self.service._observe_root, health=self.scheduler.health)

    def facts(self):
        with self.db.snapshot() as connection:
            database = sha256("\n".join(connection.iterdump()).encode()).hexdigest()
        blobs = {path.name: sha256(path.read_bytes()).hexdigest()
                 for path in (self.root / "artifacts").iterdir() if path.is_file()}
        return database, blobs

    def rows(self, table):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(
                f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid", (self.run["id"],))]

    def assert_original_configuration(self):
        profile = self.frozen_profile.document()
        self.assertEqual(self.service.runtime_profile(self.run["id"]), self.frozen_profile)
        rows = self.rows("agent_role_configurations")
        self.assertEqual({row["role"] for row in rows}, {"planner", "actor", "evaluator", "reporter"})
        exposures = {row["exposure_id"]: row for row in self.rows("context_tool_exposures")}
        self.assertEqual(len(exposures), 4)
        specs = []
        for row in rows:
            role = row["role"]
            spec = FrozenModelDispatchSpec(row["dispatch_spec"].encode())
            specs.append(spec)
            document = spec.document()
            self.assertEqual(document["run_id"], self.run["id"])
            self.assertEqual(document["role"], role)
            self.assertEqual(spec.sha256, row["dispatch_hash"])
            for key in ("provider_binding", "model_binding", "tool_catalog", "max_output_tokens",
                        "timeout_seconds", "streaming", "capacity", "estimate_policy"):
                self.assertEqual(document[key], profile[key], (role, key))
            exposure = exposures[document["tool_exposure_ref"]["artifact_id"]]
            self.assertEqual(loads(exposure["profile"]), profile["model_binding"]["profile"])
            content = loads(exposure["exposure"])
            self.assertEqual(content["role"], role)
            expected_tools = profile["actor_tools"] if role in {"planner", "actor"} else []
            self.assertEqual([{"provider_name": entry["provider_name"], "tool": entry["tool"]}
                              for entry in content["entries"]], expected_tools)
            instruction = role_instruction(role)
            self.assertEqual((row["instruction_hash"], row["instruction_version"], row["expected_output_schema"]),
                (instruction.sha256, instruction.version, instruction.expected_schema))
            with self.db.transaction() as tx:
                stored_spec, reference = self.runtime._settings(tx, self.identity, role)
            self.assertEqual(stored_spec, spec)
            self.assertEqual(self.store.read_internal(reference, run_id=self.run["id"]), instruction.content)
        return tuple(specs)

    async def checkpoint_check(self, identity, step):
        await self.driver.verify_prepared_step(identity, step)
        self.verified_steps.append((self.driver, step.model_step_id))

    def coordinator_for(self, saver):
        self.saver = saver
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory,
            human=self.human, inputs=self.runtime.inputs)
        return self.coordinator

    def unconfigured_exposures(self):
        with patch.object(self.runtime.ledger, "configure", side_effect=RuntimeError("configuration interrupted")):
            with self.assertRaisesRegex(RuntimeError, "configuration interrupted"):
                self.runtime.configure_from_run(self.identity, self.service)
        exposures = self.rows("context_tool_exposures")
        self.assertEqual(len(exposures), 4)
        self.assertEqual(self.rows("agent_role_configurations"), [])
        self.assertEqual(self.rows("agent_configurations"), [])
        return exposures

    async def test_profile_configures_replays_and_dispatches_after_service_and_saver_rebuild(self):
        self.runtime.configure_from_run(self.identity, self.service)
        self.assert_original_configuration()
        original_configuration = self.rows("agent_role_configurations")
        original = self.facts()
        self.runtime.configure_from_run(self.identity, self.service)
        self.assertEqual(self.facts(), original)
        checkpoint = self.root / "profiled_agent.sqlite3"
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspaces").fetchone()[0], 3)
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                (self.run["id"],)).fetchone()[0]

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
                self.fail("The original unsent request checkpoint was not reached")
            original_position = self.position
            steps = self.rows("model_steps")
            self.assertEqual(len(steps), 1)
            original_step = steps[0]
            reference = ArtifactRef(**loads(original_step["request"])["input_ref"])
            original_input = self.store.read_internal(reference, run_id=self.run["id"])
            self.assertEqual((self.requests, self.credential_reads, self.transports, self.verified_steps), ([], [], [], []))
            self.assertEqual(self.rows("model_attempts"), [])
            drain = await self.driver.stop_and_drain(timeout=5)
            self.assertTrue(drain.driver_stopped and drain.writers_stopped)
            self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))
            self.assertTrue(await coordinator.drain_cleanup())
            self.assertTrue(await self.gateway.drain(timeout=5))
            original_driver = self.driver

        before_rebuild = self.facts()
        original_runtime = self.runtime
        self.service = self.run_service()
        self.rebuild_runtime()
        self.assertIsNot(self.runtime, original_runtime)
        self.runtime.configure_from_run(self.identity, self.service)
        self.assertEqual(self.facts(), before_rebuild)
        self.assertEqual(self.rows("agent_role_configurations"), original_configuration)
        self.assertEqual(self.store.read_internal(reference, run_id=self.run["id"]), original_input)

        async with open_checkpoint_store(checkpoint) as saver:
            coordinator = self.coordinator_for(saver)
            inspection = self.driver_factory(self.identity)
            self.assertEqual(await inspection.inspect(), original_position)
            self.assertTrue((await inspection.stop_and_drain(timeout=5)).writers_stopped)
            self.position = original_position
            await self.next_segment()
            self.assertTrue(await coordinator.drain_cleanup())

        self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.credential_reads), 1)
        self.assertEqual(len(self.transports), 1)
        self.assertEqual(len(self.verified_steps), 1)
        self.assertIsNot(self.verified_steps[0][0], original_driver)
        self.assertEqual(self.verified_steps[0][1], original_step["id"])
        role, request = self.requests[0]
        self.assertEqual(role, "planner")
        body = loads(request.content)
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertEqual(body["messages"][0]["content"], role_instruction("planner").content.decode())
        self.assertEqual(body["max_tokens"], 1000)
        self.assertIs(body["stream"], False)
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertEqual([(tool["type"], tool["function"]["name"]) for tool in body["tools"]],
            [("function", "read_note")])
        attempts = self.rows("model_attempts")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["status"], "completed")
        self.assertIsNotNone(attempts[0]["local_retirement_ref"])
        current_step = self.rows("model_steps")[0]
        self.assertEqual(current_step["accepted_attempt_id"], attempts[0]["id"])
        for key in ("id", "request", "request_hash", "basis", "input_hash", "input_bound", "counter_version"):
            self.assertEqual(current_step[key], original_step[key], key)
        self.assertEqual(self.rows("tool_calls"), [])
        self.assertEqual(self.service.get(self.run["id"])["status"], "running")
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertEqual(self.service.get(self.legacy_run["id"])["status"], "running")

    async def test_direct_configuration_cannot_replace_profiled_dispatch_settings(self):
        self.runtime.configure_from_run(self.identity, self.service)
        specs = self.assert_original_configuration()
        original = self.facts()
        for field in ("max_output_tokens", "thinking", "streaming"):
            with self.subTest(field=field):
                changed = specs[0].document()
                if field == "thinking":
                    changed["model_binding"][field] = True
                else:
                    changed[field] = 999 if field == "max_output_tokens" else True
                replacement = FrozenModelDispatchSpec(canonical_bytes(changed))
                with self.assertRaisesRegex(AdmissionDenied, "AGENT_RUN_PROFILE_MISMATCH"):
                    self.runtime.configure(self.identity, requirements=self.requirements, loop_policy=self.loop_policy,
                        dispatches=(replacement, *specs[1:]))
                self.assertEqual(self.facts(), original)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))

    async def test_interrupted_configuration_reuses_original_registered_exposures(self):
        exposures = self.unconfigured_exposures()
        self.service = self.run_service()
        self.rebuild_runtime()
        with patch.object(self.sources, "prepare_exposure", side_effect=AssertionError("Must reuse original exposure")):
            self.runtime.configure_from_run(self.identity, self.service)
        self.assertEqual(self.rows("context_tool_exposures"), exposures)
        self.assert_original_configuration()
        original = self.facts()
        self.runtime.configure_from_run(self.identity, self.service)
        self.assertEqual(self.facts(), original)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))

    async def test_maintenance_after_last_instruction_rolls_back_role_registration(self):
        exposures = self.unconfigured_exposures()
        original_artifacts = self.rows("artifacts")
        original_configuration = self.service.configuration(self.run["id"])
        register = self.runtime.registry.register
        staged = []

        def hold_after_registration(tx, record, **kwargs):
            result = register(tx, record, **kwargs)
            staged.append(record.reference.artifact_id)
            if len(staged) == 4:
                count = tx.execute("SELECT count(*) FROM artifacts WHERE run_id=? AND kind='context_instruction'",
                    (self.run["id"],)).fetchone()[0]
                self.assertEqual(count, 4)
                self.scheduler.health.hold("profile_commit_race")
            return result

        self.addCleanup(self.scheduler.health.release, "profile_commit_race")
        with patch.object(self.runtime.registry, "register", side_effect=hold_after_registration):
            with self.assertRaisesRegex(AdmissionDenied, "BACKEND_NOT_READY"):
                self.runtime.configure_from_run(self.identity, self.service)
        self.assertEqual(len(staged), 4)
        self.assertEqual(self.rows("agent_role_configurations"), [])
        self.assertEqual(self.rows("artifacts"), original_artifacts)
        self.assertEqual(self.rows("context_tool_exposures"), exposures)
        self.assertEqual(self.service.configuration(self.run["id"]), original_configuration)
        self.assertEqual(len(self.rows("agent_configurations")), 1)
        health = self.scheduler.health.snapshot()
        self.assertEqual(health.status, "healthy")
        self.assertEqual(health.maintenance_reasons, frozenset({"profile_commit_race"}))
        self.assertFalse(self.gateway._closed)
        self.assertFalse(self.tool_gateway._closed)
        self.scheduler.health.release("profile_commit_race")
        self.runtime.configure_from_run(self.identity, self.service)
        self.assert_original_configuration()
        self.assertEqual(self.rows("context_tool_exposures"), exposures)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))

    async def test_sql_fault_during_instruction_registration_closes_original_owners(self):
        exposures = self.unconfigured_exposures()
        original_artifacts = self.rows("artifacts")
        original_configuration = self.service.configuration(self.run["id"])
        health_before = self.scheduler.health.snapshot()
        register = self.runtime.registry.register
        staged = []

        def fault_after_registration(tx, record, **kwargs):
            result = register(tx, record, **kwargs)
            staged.append(record.reference.artifact_id)
            if len(staged) == 4:
                tx.execute("SELECT * FROM missing_profile_instruction_table").fetchall()
            return result

        with patch.object(self.runtime.registry, "register", side_effect=fault_after_registration):
            with self.assertRaisesRegex(sqlite3.OperationalError, "missing_profile_instruction_table"):
                self.runtime.configure_from_run(self.identity, self.service)
        self.assertEqual(len(staged), 4)
        self.assertEqual(self.rows("agent_role_configurations"), [])
        self.assertEqual(self.rows("artifacts"), original_artifacts)
        self.assertEqual(self.rows("context_tool_exposures"), exposures)
        self.assertEqual(self.service.configuration(self.run["id"]), original_configuration)
        self.assertEqual(len(self.rows("agent_configurations")), 1)
        health = self.scheduler.health.snapshot()
        self.assertEqual(health.status, "storage_fault")
        self.assertEqual(health.reason_code, "AGENT_CONFIGURATION_STORAGE_FAILED")
        self.assertEqual(health.revision, health_before.revision + 1)
        self.assertTrue(self.gateway._closed)
        self.assertTrue(self.tool_gateway._closed)
        self.assertEqual(self.rows("graph_segments"), [])
        self.assertEqual(self.rows("model_steps"), [])
        self.assertEqual(self.rows("tool_calls"), [])
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))

    async def test_legacy_profile_refusal_does_not_close_healthy_owners(self):
        before = self.facts()
        with self.assertRaisesRegex(RunCreationError, "RUN_PROFILE_REQUIRED"):
            self.runtime.configure_from_run(self.legacy_identity, self.service)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.scheduler.health.snapshot().status, "healthy")
        self.assertFalse(self.gateway._closed)
        self.assertFalse(self.tool_gateway._closed)

    async def test_policy_commit_rechecks_maintenance_before_configuration(self):
        self.unconfigured_exposures()
        execute = SqliteUnitOfWork.execute

        def hold_after_loop_state(tx, sql, parameters=()):
            result = execute(tx, sql, parameters)
            if sql.startswith("INSERT INTO agent_loop_states"):
                self.scheduler.health.hold("policy_commit_race")
            return result

        self.addCleanup(self.scheduler.health.release, "policy_commit_race")
        with patch.object(SqliteUnitOfWork, "execute", hold_after_loop_state):
            with self.assertRaisesRegex(AdmissionDenied, "BACKEND_NOT_READY"):
                self.runtime.configure_from_run(self.identity, self.service)
        for table in ("agent_configurations", "agent_plan_heads", "agent_loop_states", "agent_role_configurations"):
            self.assertEqual(self.rows(table), [], table)
        self.assertEqual(self.scheduler.health.snapshot().status, "healthy")
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))


if __name__ == "__main__":
    unittest.main()
