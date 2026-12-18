"""One actual Gateway/HITL ledger workflow with replaceable execution ports.

The controlled backend creates no process. Only the Windows factory supplies OS
execution evidence; neither factory's exit code is a business validation result.
"""

import asyncio
from dataclasses import asdict, replace
import os
import threading
import unittest
from unittest.mock import patch

from contracts.execution_v2 import execution_from_wire
from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.failure import RunFailureService
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.ports import ExecutionError
from devflow.runtime.processes import ProcessJournal
from devflow.runtime.supervision import RunSupervisor
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.executor import ToolExecutor
from tests.adapter_contracts.execution_factories import ControlledExecutionBackend
from tests.agent.test_human import compile_root
from tests.integration.test_process_gateway import ProcessFixture


class RuntimeExecutionAssertions(ProcessFixture):
    """Public runtime assertions stay identical for both injected factories."""

    def setUp(self):
        self.setup_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def new_journal(self):
        journal = ProcessJournal(self.scheduler, self.runs, self.catalog.metadata, self.store,
            binding=self.installed.binding, backend_factory=lambda verifier: self.execution_factory(verify_reservation=verifier))
        self.addCleanup(journal.close)
        return journal

    async def managed_approval(self):
        self.elapsed_ns = 0
        timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.elapsed_ns)
        timer.configure(self.identity)
        saver = await self.enterAsyncContext(open_checkpoint_store(self.data / "checkpoints.sqlite3"))
        coordinator = GraphCoordinator(self.scheduler,
            lambda identity: DurableGraphAdapter(compile_root(saver, self.human), saver, identity), human=self.human)

        def no_model(*args):
            raise AssertionError("The process contract must not dispatch a model")

        models = ModelGateway(self.db, self.scheduler, self.store, no_model,
            source_check=no_model, checkpoint_check=no_model)
        self.activity = RunActivityService(self.scheduler, timer, coordinator=coordinator,
            models=models, tools=self.gateway)
        prepared = self.prepare(self.arguments("pass"))
        self.gateway.plan(prepared)
        request = self.journal.stage_approval(self.human, self.display, self.identity,
            "process", request_id="approve_process")
        initial = {"identity": asdict(self.identity), "wait_request": asdict(request),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
        started = await coordinator.start(self.identity, "start", initial)
        preparing = await coordinator.advance(started, "prepare")
        waiting = await coordinator.advance(preparing, "enter")
        self.assertEqual(self.activity.checkpoint(self.identity)["interval"]["close_reason"], "human")
        binding = waiting.waits[0].binding
        current = self.human.get(self.identity, binding)
        self.human.decide(self.identity, binding, {"decision": "approve", "approval_revision": binding.revision,
            "expected_approval_version": current["version"], "expected_run_version": self.runs.get(self.run["id"])["version"]},
            idempotency_key="decision")
        await coordinator.resume(waiting, "consume", self.human.pending_intent(self.identity, binding))
        self.assertEqual(self.activity.checkpoint(self.identity)["total_ns"], 0)
        return prepared

    def budget_result_snapshot(self):
        with self.db.snapshot() as connection:
            return {table: [dict(row) for row in connection.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("tool_calls", "tool_observations", "process_results", "process_authorizations",
                    "artifacts", "run_events", "budget_accounts", "active_time_runs", "active_time_intervals")}

    async def assert_budget_result_replay(self, prepared, result, *, seconds):
        persisted = self.budget_result_snapshot()
        self.elapsed_ns += 5_000_000_000
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("Do not replay an exhausted call")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual(self.budget_result_snapshot(), persisted)
        with self.db.snapshot() as connection:
            call = connection.execute("SELECT status,adopted,reservation_id FROM tool_calls WHERE id='process'").fetchone()
            self.assertEqual((call["status"], call["adopted"]), (result.status, 0))
            self.assertIsNotNone(call["reservation_id"])
            self.assertEqual(connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0], seconds)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(tuple(connection.execute("SELECT status,result_message_id,stop_reason FROM runs").fetchone()),
                ("running", None, None))
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.completed'").fetchone()[0], 1)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def process_supervisor(self):
        failure = RunFailureService(self.scheduler, self.store, coordinator=self.activity.coordinator,
            models=self.activity.models, tools=self.gateway, projection_policy=ApprovalRedactionPolicy("process-budget-v1", 1))
        supervisor = RunSupervisor(self.activity, failure, self.identity, flush_interval=0.02, drain_timeout=1)
        self.addAsyncCleanup(supervisor.stop_and_drain)
        return failure, supervisor

    def assert_failure_retained(self):
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT status,result_message_id,stop_reason FROM runs").fetchone()
            self.assertIn(run["status"], ("recovering", "recovery_required"))
            self.assertEqual(run["stop_reason"], "RUN_ACTIVE_TIME_EXCEEDED")
            self.assertIsNone(run["result_message_id"])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)

    async def test_supervisor_retains_delayed_collection_until_unique_formal_failure(self):
        prepared = await self.managed_approval()
        failure, supervisor = self.process_supervisor()
        entered, release = threading.Event(), threading.Event()
        stopping, tail_measured = asyncio.Event(), asyncio.Event()
        original_collect, original_stop = self.journal.backend.collect, failure.signal_stop
        original_checkpoint = self.activity.checkpoint_in
        collected = []

        def collect(identity):
            output = original_collect(identity)
            collected.append(output)
            entered.set()
            if not release.wait(20):
                raise AssertionError("Process collection barrier was not released")
            return output

        def signal_stop(identity):
            original_stop(identity)
            stopping.set()

        def checkpoint(tx, identity):
            facts = original_checkpoint(tx, identity)
            if facts["total_ns"] == 64_000_000_000:
                tail_measured.set()
            return facts

        with patch.object(self.journal.backend, "collect", collect), \
             patch.object(self.journal.backend, "start", wraps=self.journal.backend.start) as start, \
             patch.object(failure, "signal_stop", signal_stop), \
             patch.object(self.activity, "checkpoint_in", checkpoint):
            execution = asyncio.create_task(self.gateway.execute(prepared))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                supervisor.start()
                self.elapsed_ns = 60_000_000_000
                await asyncio.wait_for(stopping.wait(), 10)
                self.assert_failure_retained()
                self.assertFalse(execution.done())
                passive = asyncio.create_task(supervisor.wait())
                await asyncio.sleep(0)
                passive.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await passive
                self.assertFalse(supervisor._task.done())
                self.elapsed_ns = 64_000_000_000
                await asyncio.wait_for(tail_measured.wait(), 10)
                self.assert_failure_retained()
                with self.db.snapshot() as connection:
                    self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
                    self.assertEqual(connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0], 64)
            finally:
                release.set()
                if supervisor._task is None:
                    self.gateway.signal_stop(self.identity)
                result = await execution
            await asyncio.wait_for(supervisor.wait(), 15)
            self.assertEqual(start.call_count, 1)
        self.assertEqual((result.status, result.adopted, len(collected)), ("succeeded", False, 1))
        receipt = await failure.settle_failure(self.identity)
        self.assertEqual(receipt["status"], "failed")
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT status,result_message_id,stop_reason,cancel_requested_at FROM runs").fetchone()
            self.assertEqual(tuple(run), ("failed", receipt["result_message_id"], "RUN_ACTIVE_TIME_EXCEEDED", None))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            events = connection.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchall()
            self.assertEqual(len(events), 1)
            self.assertEqual(loads(events[0][0])["validation_status"], "not_run")
            row = connection.execute("SELECT observation,outcome,disposed FROM process_results").fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("succeeded", 1))
            self.assertEqual(execution_from_wire("ProcessObservation", loads(row["observation"])),
                asdict(collected[0].observation))
            self.assertEqual(connection.execute("SELECT adopted FROM tool_observations").fetchone()[0], 0)
            interval = connection.execute("SELECT status,close_reason FROM active_time_intervals ORDER BY ordinal DESC LIMIT 1").fetchone()
            self.assertEqual(tuple(interval), ("closed", "terminal"))
            self.assertEqual(connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0], 64)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        persisted = self.budget_result_snapshot()
        self.elapsed_ns = 90_000_000_000
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("Terminal replay must not start")):
            self.assertEqual(await self.gateway.execute(prepared), result)
            self.assertEqual(await failure.settle_failure(self.identity), receipt)
            self.assertTrue(await supervisor.stop_and_drain())
        self.assertEqual(self.budget_result_snapshot(), persisted)

    async def test_supervisor_cannot_retire_unknown_disposal_or_infer_from_later_close(self):
        prepared = await self.managed_approval()
        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("EXECUTION_NOT_DRAINED")):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.result["reason_code"]), ("unknown", "PROCESS_DISPOSAL_UNVERIFIED"))
        failure, supervisor = self.process_supervisor()
        refused = asyncio.Event()
        original = failure.settle_failure

        async def settle(identity, *, timeout=5):
            try:
                return await original(identity, timeout=timeout)
            except AdmissionDenied as error:
                self.assertEqual(error.code, "FAILURE_DRAIN_UNVERIFIED")
                refused.set()
                raise

        with patch.object(failure, "settle_failure", settle):
            supervisor.start()
            self.elapsed_ns = 60_000_000_000
            await asyncio.wait_for(refused.wait(), 10)
            self.assert_failure_retained()
            self.assertFalse(await supervisor.stop_and_drain())
        await asyncio.wait_for(supervisor.wait(), 5)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT observation,outcome,disposed FROM process_results").fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("unknown", 0))
            self.assertEqual(loads(row["observation"])["state"], "stopped")
        persisted = self.budget_result_snapshot()
        self.journal.close()
        self.assertFalse(await supervisor.stop_and_drain())
        self.assert_failure_retained()
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("Unknown must not replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual(self.budget_result_snapshot(), persisted)

    async def test_active_limit_after_reservation_refuses_physical_claim_without_process_facts(self):
        prepared = await self.managed_approval()
        original = ToolExecutor.execute

        async def expired(executor, *args):
            with self.db.snapshot() as connection:
                call = connection.execute("SELECT status,reservation_id FROM tool_calls WHERE id='process'").fetchone()
                self.assertEqual(call["status"], "started")
                self.assertIsNotNone(call["reservation_id"])
                self.assertEqual(connection.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 1)
            self.elapsed_ns = 60_000_000_000
            return await original(executor, *args)

        with patch.object(ToolExecutor, "execute", expired), \
             patch.object(self.journal.backend, "start", side_effect=AssertionError("Exact budget limit must prevent start")), \
             patch.object(self.journal.backend, "dispose", wraps=self.journal.backend.dispose) as dispose:
            result = await self.gateway.execute(prepared)
            dispose.assert_called_once()
        self.assertEqual((result.result["kind"], result.result["reason_code"], result.adopted),
            ("not_started", "RUN_ACTIVE_TIME_EXCEEDED", False))
        self.assertIsNone(result.observation_id)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_observations").fetchone()[0], 0)
        await self.assert_budget_result_replay(prepared, result, seconds=60)

    async def test_completed_process_over_budget_preserves_original_facts_without_adoption(self):
        prepared = await self.managed_approval()
        original_collect = self.journal.backend.collect
        collected = []

        def collect(identity):
            output = original_collect(identity)
            collected.append(output)
            self.elapsed_ns = 61_000_000_000
            return output

        with patch.object(self.journal.backend, "collect", collect), \
             patch.object(self.journal.backend, "start", wraps=self.journal.backend.start) as start:
            result = await self.gateway.execute(prepared)
            self.assertEqual(start.call_count, 1)
        self.assertEqual((result.status, result.adopted), ("succeeded", False))
        self.assertEqual(len(collected), 1)
        self.assertIsNotNone(result.observation_id)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM process_results WHERE call_id='process'").fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("succeeded", 1))
            observation = execution_from_wire("ProcessObservation", loads(row["observation"]))
            self.assertEqual(observation, asdict(collected[0].observation))
            self.assertEqual((observation["state"], observation["tree_stopped"], observation["writers_drained"],
                observation["active_processes"], observation["exit_code"]), ("stopped", True, True, 0, 0))
            self.assertEqual(connection.execute("SELECT adopted FROM tool_observations").fetchone()[0], 0)
        for field in ("stdout", "stderr"):
            artifact = self.artifacts.get_artifact(row[field + "_ref"])
            self.assertEqual(self.store.read_internal(artifact.reference, run_id=self.run["id"]), getattr(collected[0], field))
        await self.assert_budget_result_replay(prepared, result, seconds=61)

    async def test_committed_approval_reservation_identity_drain_and_durable_reuse(self):
        prepared = self.prepare(self.arguments("pass"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
        await self.approve(prepared)
        original_start = self.journal.backend.start
        starts = []

        def start(spec, reservation):
            # The exact authorization and started reservation must commit before
            # either backend may accept the externally supplied spec.
            with self.db.snapshot() as connection:
                row = connection.execute("SELECT status,reservation_id FROM tool_calls WHERE id=?", (spec.call_id,)).fetchone()
                self.assertEqual((row["status"], row["reservation_id"]), ("started", spec.reservation_id))
                self.assertEqual(connection.execute("SELECT count(*) FROM process_authorizations WHERE call_id=?", (spec.call_id,)).fetchone()[0], 1)
            with self.assertRaisesRegex(ExecutionError, "RESERVATION_MISMATCH"):
                original_start(spec, replace(reservation, spec_digest="0" * 64))
            with self.assertRaisesRegex(ExecutionError, "EXECUTION_BINDING_MISMATCH"):
                original_start(replace(spec, workspace_id="foreign"), reservation)
            identity = original_start(spec, reservation)
            with self.assertRaisesRegex(ExecutionError, "PROCESS_IDENTITY_MISMATCH"):
                self.journal.backend.stop(replace(identity, creation_time_100ns=identity.creation_time_100ns + 1))
            starts.append((spec, identity))
            return identity

        with patch.object(self.journal.backend, "start", start):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.adopted), ("succeeded", True))
        self.assertEqual(len(starts), 1)
        spec, identity = starts[0]
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM process_results WHERE call_id=?", (spec.call_id,)).fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("succeeded", 1))
            observation = execution_from_wire("ProcessObservation", loads(row["observation"]))
            self.assertEqual(observation["identity"], vars(identity))
            self.assertEqual((observation["state"], observation["tree_stopped"], observation["writers_drained"],
                observation["active_processes"], observation["exit_code"]), ("stopped", True, True, 0, 0))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs WHERE id=?", (self.run["id"],)).fetchone()[0])
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")
        self.assertFalse(await self.gateway.drain_run(self.identity))
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "TOOL_RETIREMENT_UNVERIFIED"):
                self.gateway.retirement_check(tx, self.identity)
        self.gateway.signal_stop(self.identity)
        self.assertTrue(await self.gateway.drain_run(self.identity))
        with self.db.transaction() as tx:
            retirement = self.gateway.retirement_check(tx, self.identity)
            self.assertEqual(retirement["identity"], asdict(self.identity))
            self.assertEqual([(call["id"], call["status"], call["reservation_id"]) for call in retirement["calls"]],
                [("process", "succeeded", spec.reservation_id)])
        self.journal.close()
        self.journal = self.new_journal()
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("durable result must not replay")):
            self.assertEqual(await self.gateway.execute(self.prepare(self.arguments("pass"))), result)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 1)
        self.gateway.signal_stop(self.identity)
        self.assertFalse(await self.gateway.drain_run(self.identity))
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "TOOL_RETIREMENT_UNVERIFIED"):
                self.gateway.retirement_check(tx, self.identity)

    async def test_unconsumed_approval_rejects_both_factories_before_start(self):
        prepared = self.prepare(self.arguments("pass"))
        await self.approve(prepared, consume=False)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("approval not consumed")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        # The decision is received but not consumed, so the common Gateway's
        # pending-input/source barrier rejects before process authorization.
        self.assertEqual(result.result["reason_code"], "CONTEXT_SUPERSEDED")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)

    async def test_unverified_disposal_retains_unknown_call_and_workspace_claim(self):
        prepared = self.prepare(self.arguments("pass"))
        await self.approve(prepared)
        with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("EXECUTION_NOT_DRAINED")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.result["reason_code"], "PROCESS_DISPOSAL_UNVERIFIED")
        with self.db.snapshot() as connection:
            call = connection.execute("SELECT status,reservation_id FROM tool_calls WHERE id='process'").fetchone()
            self.assertEqual(call["status"], "unknown")
            self.assertIsNotNone(call["reservation_id"])
            row = connection.execute("SELECT outcome,disposed FROM process_results WHERE call_id='process'").fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("unknown", 0))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.run["id"],)).fetchone()[0], 1)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("unknown call must not replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        with self.assertRaisesRegex(AdmissionDenied, "PROCESS_NOT_STARTED_UNVERIFIED"):
            self.journal.release_unstarted(self.identity, "process")
        self.gateway.signal_stop(self.identity)
        self.assertFalse(await self.gateway.drain_run(self.identity))
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "TOOL_RETIREMENT_UNVERIFIED"):
                self.gateway.retirement_check(tx, self.identity)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_NOT_STARTED_UNVERIFIED"):
            await self.gateway.cancel_planned(self.identity, "process")
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")

    async def test_stopped_owner_retains_collection_across_timeout_and_cancelled_waiter(self):
        prepared = self.prepare(self.arguments("pass"))
        await self.approve(prepared)
        entered, release = threading.Event(), threading.Event()
        original_collect = self.journal.backend.collect

        def collect(identity):
            output = original_collect(identity)
            # Hold after physical completion so a later stop cannot rewrite the
            # command's verified outcome, even though adoption must be refused.
            entered.set()
            if not release.wait(15):
                raise AssertionError("collection barrier was not released")
            return output

        with patch.object(self.journal.backend, "collect", collect), \
             patch.object(self.journal.backend, "start", wraps=self.journal.backend.start) as start:
            execution = asyncio.create_task(self.gateway.execute(prepared))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                wrong = replace(self.identity, execution_epoch=self.identity.execution_epoch + 1)
                self.gateway.signal_stop(wrong)
                self.assertFalse(await self.gateway.drain_run(wrong, timeout=0))
                self.gateway.signal_stop(self.identity)
                self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.01))
                waiter = asyncio.create_task(self.gateway.drain_run(self.identity))
                await asyncio.sleep(0)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                self.assertFalse(execution.done())
                with self.db.transaction() as tx:
                    with self.assertRaisesRegex(AdmissionDenied, "TOOL_RETIREMENT_UNVERIFIED"):
                        self.gateway.retirement_check(tx, self.identity)
                    self.assertEqual(tx.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
                    self.assertEqual(tx.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
            finally:
                release.set()
                self.gateway.signal_stop(self.identity)
                drained = await self.gateway.drain_run(self.identity)
                result = await execution
            self.assertTrue(drained)
            self.assertEqual(start.call_count, 1)
        self.assertEqual((result.status, result.adopted), ("succeeded", False))
        self.assertEqual(await self.gateway.execute(prepared), result)
        with self.db.transaction() as tx:
            facts = self.gateway.retirement_check(tx, self.identity)
            self.assertEqual([(call["status"], call["adopted"]) for call in facts["calls"]], [("succeeded", 0)])
            row = tx.execute("SELECT outcome,disposed,observation FROM process_results").fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("succeeded", 1))
            observation = execution_from_wire("ProcessObservation", loads(row["observation"]))
            self.assertEqual((observation["tree_stopped"], observation["writers_drained"],
                observation["active_processes"], observation["exit_code"]), (True, True, 0, 0))
            self.assertEqual(tx.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertIsNone(tx.execute("SELECT result_message_id FROM runs").fetchone()[0])
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")

    async def test_unstarted_cleanup_retry_has_one_disposition_and_no_process_evidence(self):
        prepared = self.prepare(self.arguments("pass"))
        self.gateway.plan(prepared)
        self.gateway.signal_stop(self.identity)
        self.assertFalse(await self.gateway.drain_run(self.identity))
        fresh = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal)
        fresh.signal_stop(self.identity)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_NOT_STARTED_UNVERIFIED"):
            await fresh.cancel_planned(self.identity, "process")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("unreserved call cannot start")):
            with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("DISPOSAL_FAILED")):
                with self.assertRaisesRegex(ExecutionError, "DISPOSAL_FAILED"):
                    await self.gateway.cancel_planned(self.identity, "process")
            self.assertFalse(await self.gateway.drain_run(self.identity))
            with self.db.transaction() as tx:
                with self.assertRaisesRegex(AdmissionDenied, "TOOL_RETIREMENT_UNVERIFIED"):
                    self.gateway.retirement_check(tx, self.identity)
                call = tx.execute("SELECT status,reservation_id,result FROM tool_calls").fetchone()
                self.assertEqual((call["status"], call["reservation_id"]), ("cancelled", None))
                original_result = call["result"]
                artifact_count = tx.execute("SELECT count(*) FROM artifacts").fetchone()[0]
                workspace = loads(tx.execute("SELECT workspace FROM process_plans").fetchone()[0])
            with patch.object(self.journal.backend, "dispose", wraps=self.journal.backend.dispose) as dispose:
                first, second = await asyncio.gather(self.gateway.cancel_planned(self.identity, "process"),
                    self.gateway.cancel_planned(self.identity, "process"))
                self.assertEqual(first, second)
                self.assertEqual(await self.gateway.cancel_planned(self.identity, "process"), first)
                dispose.assert_called_once_with(workspace["execution_workspace_ref"])
            self.assertEqual(await self.gateway.execute(prepared), first)
        self.assertEqual((first.status, first.result["kind"], first.result["reason_code"]),
            ("cancelled", "not_started", "RUN_STOPPING"))
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertFalse(await fresh.drain_run(self.identity))
        with self.db.transaction() as tx:
            facts = self.gateway.retirement_check(tx, self.identity)
            self.assertEqual([(call["id"], call["status"], call["reservation_id"]) for call in facts["calls"]],
                [("process", "cancelled", None)])
            self.assertEqual(tx.execute("SELECT result FROM tool_calls").fetchone()[0], original_result)
            self.assertEqual(tx.execute("SELECT count(*) FROM artifacts").fetchone()[0], artifact_count)
            self.assertEqual(tx.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
            self.assertEqual(tx.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 0)
            self.assertEqual(tx.execute("SELECT count(*) FROM run_events WHERE type='tool.completed'").fetchone()[0], 1)
            self.assertEqual(tx.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertIsNone(tx.execute("SELECT result_message_id FROM runs").fetchone()[0])
            self.assertEqual(tx.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.runs.get(self.run["id"])["status"], "running")

    async def test_missing_capability_is_rejected_by_runtime_before_plan_or_start(self):
        backend = self.journal.backend
        capabilities = backend.capabilities()
        with self.assertRaisesRegex(ExecutionError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            backend.prepare(run_id=self.run["id"], workspace_id=self.run["workspace_id"],
                run_epoch=self.identity.execution_epoch, root=str(self.repo), execution_policy_digest="a" * 64,
                required_capabilities=("network_isolation",))
        unsupported = replace(capabilities, supported=tuple(value for value in capabilities.supported if value != "process_tree"))
        with patch.object(backend, "capabilities", return_value=unsupported), \
             patch.object(backend, "prepare", side_effect=AssertionError("unsupported backend must not prepare")), \
             patch.object(backend, "start", side_effect=AssertionError("unsupported backend must not start")):
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_CAPABILITY_UNAVAILABLE"):
                self.prepare(self.arguments("pass"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM process_plans").fetchone()[0], 0)


@unittest.skipUnless(os.name == "nt", "Production fixture requires actual Windows workspace identity")
class ControlledRuntimeExecutionTests(RuntimeExecutionAssertions, unittest.IsolatedAsyncioTestCase):
    execution_factory = staticmethod(ControlledExecutionBackend)


@unittest.skipUnless(os.name == "nt", "Actual Windows execution required")
class WindowsRuntimeExecutionTests(RuntimeExecutionAssertions, unittest.IsolatedAsyncioTestCase):
    execution_factory = staticmethod(WindowsExecutionBackend)


if __name__ == "__main__":
    unittest.main()
