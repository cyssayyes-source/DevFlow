"""Actual stopped RunGraph candidates and atomic formal-result publication."""

import asyncio
from dataclasses import asdict
from threading import Event
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.run_graph import compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.finalization import RunFinalizer
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.agent.test_run_source_composition import SourceRunRuntime
from tests.runtime import test_agent_sources as source_support


class FinalizationTests(IsolatedAsyncioTestCase):
    def setUp(self):
        f = self.fixture = source_support.AgentSourceTests("test_four_actual_roles_keep_original_plan_and_current_evidence")
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        f.setUp()
        self.runtime = SourceRunRuntime(f)
        self.serial = 0

        async def checkpoint_check(identity, step):
            await f.driver.verify_prepared_step(identity, step)
        f.checkpoint_check = checkpoint_check

    async def asyncSetUp(self):
        await self.fixture.asyncSetUp()

    def driver(self, identity):
        f = self.fixture
        f.driver = DurableGraphAdapter(compile_run_graph(self.runtime, f.saver, max_tool_calls=1), f.saver, identity)
        self.addAsyncCleanup(f.stop_driver, f.driver)
        return f.driver

    def segment(self):
        self.serial += 1
        return "finalize_segment_" + str(self.serial)

    async def ready(self):
        f = self.fixture
        f.saver = await self.enterAsyncContext(open_checkpoint_store(f.root / "finalize.sqlite3"))
        exposure = f.sources.prepare_exposure(f.run["id"], model_profile=f.profile, role="planner", tools=())
        with f.db.transaction() as tx:
            registered = f.sources.register_exposure(tx, f.identity, exposure, server_now=f.now)
            trigger = tx.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (f.run["id"],)).fetchone()[0]
            tx.commit()
        f.sources.refresh_control_context(f.identity, "initial_finalization_control",
                                          dispatch=f.dispatch_spec(registered, role="planner"))
        coordinator = GraphCoordinator(f.scheduler, self.driver, inputs=self.runtime.inputs)
        position = await coordinator.start(f.identity, self.segment(), {
            "identity": asdict(f.identity), "trigger_ref": trigger,
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        for _ in range(40):
            if position.kind == "completion_candidate":
                break
            segment = self.segment()
            position = await coordinator.advance(position, segment)
        else:
            self.fail("Actual graph did not reach completion")
        with f.db.snapshot() as db:
            self.candidate = db.execute("SELECT id FROM agent_completion_candidates").fetchone()[0]
            self.segment_id = db.execute("SELECT id FROM graph_segments ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        self.position = position
        self.finalizer = RunFinalizer(f.scheduler, f.ledger, f.store,
            verify_completion=f.driver.verify_completion_candidate,
            projection_policy=ApprovalRedactionPolicy("final_result_v1", 1, known_secrets=("Explanation",)))

    async def finish(self):
        return await self.finalizer.complete(self.fixture.identity, segment_id=self.segment_id, candidate_id=self.candidate)

    def assert_active(self):
        f = self.fixture
        with f.db.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT status,result_message_id FROM runs WHERE id=?", (f.run["id"],)).fetchone()),
                             ("running", None))
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts WHERE kind='run_terminal_evidence'").fetchone()[0], 0)

    async def test_exact_boundary_atomic_result_and_idempotent_replay(self):
        await self.ready()
        f = self.fixture
        with self.assertRaisesRegex(AdmissionDenied, "CANDIDATE_REQUIRED"):
            await self.finalizer.complete(f.identity, segment_id=self.segment_id, candidate_id="wrong_completion")
        with self.assertRaisesRegex(AdmissionDenied, "BOUNDARY_REQUIRED"):
            await self.finalizer.complete(f.identity, segment_id="wrong_segment", candidate_id=self.candidate)
        self.assert_active()
        from devflow.runtime import finalization
        event = finalization._event

        def fail_finished(tx, run_id, kind, payload, now):
            if kind == "run.finished":
                raise StorageError("injected terminal transaction failure")
            return event(tx, run_id, kind, payload, now)

        with patch.object(finalization, "_event", side_effect=fail_finished), self.assertRaises(StorageError):
            await self.finish()
        self.assert_active()
        outcome = await self.finish()
        with f.db.snapshot() as db:
            row = db.execute("SELECT * FROM messages WHERE id=?", (outcome["result_message_id"],)).fetchone()
            self.assertEqual(row["usage_class"], "run_result")
            self.assertEqual(row["role"], "assistant")
            self.assertIsNone(row["content"])
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            counts = tuple(db.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                                      "(SELECT count(*) FROM model_attempts),(SELECT count(*) FROM artifacts)").fetchone())
        self.assertEqual(f.store.read_projection(row["content_ref"], run_id=f.run["id"]), b"[redacted] complete")
        self.finalizer._verify = None  # A receipt replay requires no graph or provider access.
        self.assertEqual(await self.finish(), outcome)
        with f.db.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                "(SELECT count(*) FROM model_attempts),(SELECT count(*) FROM artifacts)").fetchone()), counts)
        self.assertEqual(len(f.http_calls), 4)

    async def test_single_planner_answer_uses_atomic_formal_result_finalization(self):
        prepare = self.runtime.prepare_role_request

        async def direct(identity, role, trigger_ref, step_id):
            self.assertEqual(role, "planner")
            request = await prepare(identity, role, trigger_ref, step_id)
            self.fixture.payload = {"kind": "final_report", "report": "Direct answer", "evidence_ids": []}
            return request

        self.runtime.prepare_role_request = direct
        await self.ready()
        outcome = await self.finish()
        f = self.fixture
        self.assertEqual(len(f.http_calls), 1)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_plans").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            row = db.execute("SELECT status,result_message_id FROM runs WHERE id=?", (f.run["id"],)).fetchone()
            self.assertEqual(tuple(row), ("succeeded", outcome["result_message_id"]))
        self.assertEqual(await self.finish(), outcome)

    async def test_pause_then_input_race_retains_completion_and_claim(self):
        await self.ready()
        f = self.fixture
        verify = self.finalizer._verify

        async def pause_after_check(position, candidate):
            await verify(position, candidate)
            with f.db.snapshot() as db:
                generation = db.execute("SELECT pause_generation FROM runs WHERE id=?", (f.run["id"],)).fetchone()[0]
            f.scheduler.set_pause(PauseCommand(f.run["id"], generation, "pause-finalization", "pause"))
        self.finalizer._verify = pause_after_check
        with self.assertRaises(AdmissionDenied):
            await self.finish()
        self.assert_active()
        f.scheduler.set_pause(PauseCommand(f.identity.run_id, 1, "resume-finalization", "continue"))

        async def input_after_check(position, candidate):
            await verify(position, candidate)
            InputService(f.scheduler, f.store).guidance(f.run["id"],
                {"kind": "guidance", "text": "Revise the conclusion"}, idempotency_key="new-final-input")
        self.finalizer._verify = input_after_check
        with self.assertRaisesRegex(AdmissionDenied, "COMPLETION_INPUT_PENDING"):
            await self.finish()
        self.assert_active()

    async def test_original_source_revocation_prevents_success(self):
        await self.ready()
        f = self.fixture
        verify = self.finalizer._verify
        source = self.runtime.decisions[0].source.basis.sources.sources[0]

        async def revoke_after_check(position, candidate):
            await verify(position, candidate)
            with f.db.transaction() as tx:
                f.sources.invalidate(tx, run_id=f.run["id"], source_id=source.source_id,
                    expected_validity_version=source.validity_version, status="stale", reason="revoked",
                    actor="runtime", server_now=f.now)
                tx.commit()
        self.finalizer._verify = revoke_after_check
        with self.assertRaises(AdmissionDenied):
            await self.finish()
        self.assert_active()

    async def test_cancelled_finalization_waits_for_storage_worker(self):
        await self.ready()
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), Event()
        observe = self.finalizer.validation.observe_completion

        def blocked(identity):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(10):
                raise AssertionError("Finalization observation was not released")
            return observe(identity)

        gate = self.fixture.scheduler.health.lifecycle
        with patch.object(self.finalizer.validation, "observe_completion", side_effect=blocked):
            task = asyncio.create_task(self.finish())
            try:
                await asyncio.wait_for(entered.wait(), 10)
                for _ in range(2):
                    task.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(task.done())
                with self.assertRaises(AdmissionDenied), gate.hold_ingress():
                    self.fail("Maintenance entered with a retained finalization worker")
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assert_active()
