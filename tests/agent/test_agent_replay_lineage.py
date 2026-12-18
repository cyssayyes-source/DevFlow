"""Original derived role lineage remains revocable when replay is prepared."""

import unittest
from dataclasses import asdict

from tests.support.skills import skill_registry
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.human import HumanWaitService
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.agent_sources import AgentSourceService
from tests.integration.test_input_application import application_graph
from tests.runtime import test_agent_sources as source_support


class AgentReplayLineageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture = source_support.AgentSourceTests(
            "test_four_actual_roles_keep_original_plan_and_current_evidence")
        f = self.fixture
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        f.setUp()

    async def asyncSetUp(self):
        await self.fixture.asyncSetUp()

    async def test_original_replay_survives_confirmed_input_change_without_new_authority(self):
        f = self.fixture
        await f.plan()
        actor = await f.adopt_role("actor", {"kind": "step_candidate",
            "rationale": "Original explanation", "evidence_ids": []}, "explain")
        acquired = f.sources.replay.acquire(f.identity, actor.source.model_step_id, server_now=f.now)
        material = f.sources.replay.material(f.run["id"], (acquired.response_ref,), server_now=f.now)
        human = HumanWaitService(f.scheduler, f.store)
        inputs = InputService(f.scheduler, f.store, human)
        inputs.guidance(f.run["id"], {"kind": "guidance", "text": "Reconsider the explanation"},
                        idempotency_key="replay-confirmed-guidance")
        async with open_checkpoint_store(f.root / "replay_inputs.sqlite3") as saver:
            coordinator = GraphCoordinator(f.scheduler, lambda identity: DurableGraphAdapter(
                application_graph(saver, human, inputs), saver, identity), human=human, inputs=inputs)
            origin = await coordinator.start(f.identity, "replay_inputs_start", {
                "identity": asdict(f.identity), "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            batch = inputs.prepare_application(f.identity, origin)
            await coordinator.apply_inputs(origin, "replay_inputs_apply", batch)
            self.assertTrue(await coordinator.drain_cleanup())
        with f.db.snapshot() as connection:
            self.assertEqual(tuple(connection.execute(
                "SELECT received_input_seq,applied_input_seq,context_revision FROM runs WHERE id=?",
                (f.run["id"],)).fetchone()), (1, 1, 1))
        reopened = AgentSourceService(f.scheduler, f.store,
            skill_sources=skill_registry(f.scheduler.database), catalog=f.native.metadata)
        for label, sources in (("existing", f.sources), ("reopened", reopened)):
            with self.subTest(service=label):
                self.assertEqual(sources.replay.acquire(f.identity, actor.source.model_step_id, server_now=f.now), acquired)
                current_material = sources.replay.material(f.run["id"], (acquired.response_ref,), server_now=f.now)
                self.assertEqual(current_material, material)
                with f.db.transaction() as tx:
                    with self.assertRaises(AdmissionDenied):
                        sources.source_check(tx, actor.source.basis, f.now)
                    tx.commit()
        self.assertEqual((actor.source.basis.applied_input_seq, actor.source.basis.context_revision), (0, 0))
        self.assertEqual(len(f.http_calls), 2)

    async def test_replay_rejects_revoked_parent_plan_source_of_adopted_actor(self):
        f = self.fixture
        _, plan = await f.plan()
        actor = await f.adopt_role("actor", {"kind": "step_candidate",
            "rationale": "Ready for evaluation", "evidence_ids": []}, "explain")
        replay = f.sources.replay
        acquired = replay.acquire(f.identity, actor.source.model_step_id, server_now=f.now)
        material = replay.material(f.run["id"], (acquired.response_ref,), server_now=f.now)
        self.assertTrue(material.artifacts)
        unit = acquired.unit(unit_id="original-actor", ordinal=0, mandatory=True)
        with f.db.transaction() as tx:
            run = f.sources._run(tx, f.run["id"])
            original = replay._binding(tx, run, actor.source.model_step_id, f.now)
            source_id = tx.execute("SELECT source_ref FROM agent_context_bindings WHERE assembly_id=?",
                                  (plan.basis.sources.assembly_id,)).fetchone()[0]
        parent = next(item for item in plan.basis.sources.sources if item.source_id == source_id)
        self.assertNotIn(parent.source_id, {item.source_id for item in actor.source.basis.sources.sources})
        with f.db.transaction() as tx:
            f.sources.invalidate(tx, run_id=f.run["id"], source_id=parent.source_id,
                expected_validity_version=parent.validity_version, status="stale", reason="Parent plan revoked",
                actor="runtime", server_now=f.now)
            tx.commit()
        with f.db.transaction() as tx:
            with self.assertRaises(AdmissionDenied):
                f.sources.ledger_source_check(tx, actor.source.basis, f.now)
        with f.db.snapshot() as connection:
            before = [tuple(row) for row in connection.execute("SELECT * FROM model_replay_sources")]
        reopened = AgentSourceService(f.scheduler, f.store,
            skill_sources=skill_registry(f.scheduler.database), catalog=f.native.metadata)
        for label, sources in (("existing", f.sources), ("reopened", reopened)):
            service = sources.replay
            with self.subTest(service=label, boundary="acquire"), self.assertRaises(AdmissionDenied):
                service.acquire(f.identity, actor.source.model_step_id, server_now=f.now)
            with self.subTest(service=label, boundary="material"), self.assertRaises(AdmissionDenied):
                service.material(f.run["id"], (acquired.response_ref,), server_now=f.now)
            with f.db.transaction() as tx:
                run = sources._run(tx, f.run["id"])
                with self.subTest(service=label, boundary="expected"), self.assertRaises(AdmissionDenied):
                    service.expected(tx, run, list(unit.source_ids), f.now)
                with self.subTest(service=label, boundary="binding"), self.assertRaises(AdmissionDenied):
                    service._binding(tx, run, actor.source.model_step_id, f.now)
                tx.commit()
        with f.db.snapshot() as connection:
            self.assertEqual([tuple(row) for row in connection.execute("SELECT * FROM model_replay_sources")], before)
        self.assertEqual(original["response_ref"]["artifact_id"], actor.source.response_ref)
        self.assertEqual(len(f.http_calls), 2)


if __name__ == "__main__":
    unittest.main()
