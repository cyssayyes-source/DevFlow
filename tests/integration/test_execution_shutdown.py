"""Desktop exit uses the original Agent owner, cancellation and cleanup."""

import asyncio
from contextlib import closing
from dataclasses import asdict
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from devflow.api.desktop import DrainFacts
from devflow.conversations.service import ConversationService
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.capture import RuntimeCapture
from devflow.tools.readonly import ReadOnlyTools
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.integration import test_execution_owner as owner_fixture


class _Fixture:
    def __init__(self, case):
        self.case = case

    def __getattr__(self, name):
        value = getattr(owner_fixture.ExecutionOwnerTests, name, None)
        return value.__get__(self, type(self)) if callable(value) else (
            value if value is not None else getattr(self.case, name))


@unittest.skipUnless(os.name == "nt", "Uses the original registered Windows backend")
class ExecutionShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = _Fixture(self)
        await self.f.asyncSetUp()
        self.final_closes = 0

    def lifecycle(self, owner):
        self.shutdown = ExecutionShutdown(owner)

        async def final_close():
            self.final_closes += 1
            self.assertTrue(await owner.stop_and_drain())
            await self.f.saver.close()
            return DrainFacts(True, True, True, True, True, True, True)

        return DesktopLifecycle(self.f.db, self.f.health, self.f.lease, final_close,
            instance_id=self.f.backend.instance_id, execution=self.shutdown)

    def assert_terminal(self):
        f = self.f
        self.assertEqual(f.runs.get(f.run["id"])["status"], "cancelled")
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertEqual(len([r for r in f.rows("run_events") if r["type"] == "run.finished"]), 1)
        self.assertEqual(len([r for r in f.rows("messages") if r["usage_class"] == "run_result"]), 1)

    async def test_queued_shutdown_never_constructs_driver_and_replays_without_stores(self):
        f = self.f
        owner = f.build()
        lifecycle = self.lifecycle(owner)
        lifecycle.reconcile()
        lifecycle.request_shutdown("queued-exit")
        await lifecycle.wait_shutdown()
        self.assert_terminal()
        self.assertEqual((owner._handles, f.http_requests, f.credential_reads), ({}, [], []))
        evidence = lifecycle.shutdown_evidence("queued-exit")
        self.assertTrue(evidence.drain.reservations_settled)
        self.assertEqual(evidence.active_runs, ())
        before = f.durable()
        lifecycle.request_shutdown("queued-exit")
        await lifecycle.wait_shutdown()
        self.assertEqual(f.durable(), before)
        self.assertEqual(self.final_closes, 1)
        with self.assertRaisesRegex(AdmissionDenied, "SHUTDOWN_REQUEST_IDENTITY_CHANGED"):
            await self.shutdown.stop("replacement")

    async def test_partial_configuration_shutdown_uses_original_claim_without_graph_start(self):
        f = self.f
        owner = f.build()
        with patch.object(owner.runtime, "configure_from_run", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                owner.start(f.run["id"])
        driver = owner.get(f.run["id"])
        lifecycle = self.lifecycle(owner)
        lifecycle.request_shutdown("partial-exit")
        await lifecycle.wait_shutdown()
        self.assert_terminal()
        self.assertIs(owner.get(f.run["id"]), driver)
        self.assertIsNone(driver._task)
        self.assertEqual(f.rows("graph_segments"), [])
        self.assertEqual((f.http_requests, f.credential_reads), ([], []))
        self.assertTrue(lifecycle.shutdown_evidence("partial-exit").drain.reservations_settled)

    async def test_unowned_started_history_cannot_close_stores_or_release_claim(self):
        f = self.f
        owner = f.build()
        identity = f.scheduler.schedule(f.run["id"])
        lifecycle = self.lifecycle(owner)
        lifecycle.request_shutdown("unowned-exit")
        await lifecycle.wait_shutdown()
        self.assertEqual(self.final_closes, 0)
        self.assertFalse(lifecycle.shutdown_evidence("unowned-exit").drain.reservations_settled)
        self.assertEqual(len(f.rows("workspace_claims")), 1)
        self.assertEqual(f.runs.get(identity.run_id)["status"], "cancelling")
        self.assertEqual(owner._handles, {})
        f.saver._require_open()
        self.assertEqual(f.health.snapshot().status, "healthy")

    async def test_inflight_timeout_and_cancelled_wait_keep_original_close_then_formal_shutdown(self):
        f = self.f
        owner, driver, attempt = await f.start_request()
        lifecycle = self.lifecycle(owner)
        self.assertFalse(await self.shutdown.stop("active-exit", timeout=0.03))
        await asyncio.wait_for(f.transports[0].closing.wait(), 10)
        original = self.shutdown._task
        waiting = asyncio.create_task(self.shutdown.stop("active-exit", timeout=5))
        await asyncio.sleep(0)
        waiting.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiting
        self.assertIs(self.shutdown._task, original)
        self.assertEqual(self.final_closes, 0)
        self.assertEqual(len(f.rows("workspace_claims")), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in f.rows("run_events")))
        with f.db.snapshot() as db:
            receipts = tuple(db.execute("SELECT * FROM command_receipts WHERE scope=?", ("cancel:" + f.run["id"],)))
        self.assertEqual(len(receipts), 1)
        f.transports[0].release_close.set()
        lifecycle.request_shutdown("active-exit")
        await lifecycle.wait_shutdown()
        if not lifecycle.shutdown_evidence("active-exit").drain.reservations_settled:
            lifecycle.request_shutdown("active-exit")
            await lifecycle.wait_shutdown()
        self.assert_terminal()
        self.assertEqual(self.final_closes, 1)
        self.assertEqual(f.rows("model_attempts")[0]["id"], attempt["id"])
        self.assertIsNotNone(f.rows("model_attempts")[0]["local_retirement_ref"])
        self.assertIsNone(f.rows("model_steps")[0]["accepted_attempt_id"])
        self.assertEqual((len(f.http_requests), f.transports[0].close_count), (1, 1))
        self.assertIs(owner.get(f.run["id"]), driver)

    async def test_requested_pause_zero_graph_shutdown_preserves_control_and_never_sends(self):
        f = self.f
        owner = f.build()
        driver = owner.start(f.run["id"])
        f.scheduler.set_pause(PauseCommand(f.run["id"], 0, idempotency_key="pause", action="pause"))
        lifecycle = self.lifecycle(owner)
        lifecycle.request_shutdown("paused-exit")
        await lifecycle.wait_shutdown()
        self.assert_terminal()
        self.assertEqual(f.runs.get(f.run["id"])["pause_generation"], 1)
        self.assertEqual(f.runs.get(f.run["id"])["pause_status"], "requested")
        self.assertEqual((f.http_requests, f.credential_reads), ([], []))
        self.assertEqual(f.rows("graph_segments"), [])
        self.assertTrue(driver._task.done())

    def partial_owner(self):
        f = self.f
        owner = f.build()
        with patch.object(owner.runtime, "configure_from_run", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                owner.start(f.run["id"])
        return owner

    async def test_original_planned_call_is_disposed_before_final_retirement(self):
        f = self.f
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        repo = Path(temporary.name)
        (repo / "note.txt").write_text("not executed", encoding="utf-8")
        observe = lambda value: WorkspaceRoot(str(Path(value).absolute()), WindowsWorkspace(value).root_identity)
        workspace = workspace_registration_service(f.db, observe_root=observe).create(name="external", root=str(repo))
        session = ConversationService(f.db).create_session(workspace_id=workspace["id"], title="Planned")["id"]
        f.run = f.create_run(f.profiled, "planned-exit", session)
        owner = self.partial_owner()
        identity = owner.get(f.run["id"]).identity
        source = f.store.publish_raw(identity.run_id, b'{"fixed_plan":"read note.txt"}')
        with f.db.transaction() as tx:
            SqliteArtifactRegistry(f.db).register(tx, source, kind="fixed_plan", created_at=f.now.isoformat())
            tx.commit()
        prepared = owner.tools.prepare(identity, "planned_read", f.actor_tools[0][1],
            {"path": "note.txt", "start_line": 1, "max_lines": 1}, based_input_seq=0,
            context_revision=0, source_ref=asdict(source.reference))
        # This fixed-plan fixture exercises disposal, not model proposal authorization.
        with patch.object(owner.tools, "_call_check", None):
            owner.tools.plan(prepared)
        self.assertEqual(f.rows("tool_calls")[0]["status"], "planned")
        self.assertIsNone(f.rows("tool_calls")[0]["reservation_id"])
        lifecycle = self.lifecycle(owner)
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must not execute")):
            lifecycle.request_shutdown("planned-exit")
            await lifecycle.wait_shutdown()
        self.assert_terminal()
        call = f.rows("tool_calls")[0]
        self.assertEqual((call["id"], call["status"], call["adopted"], call["reservation_id"]),
            ("planned_read", "cancelled", 0, None))
        self.assertEqual(f.rows("tool_observations"), [])
        self.assertEqual(f.rows("graph_segments"), [])
        self.assertEqual((f.http_requests, f.credential_reads, self.final_closes), ([], [], 1))

    async def test_single_shutdown_request_follows_delayed_publication_after_passive_timeout(self):
        f = self.f
        owner = self.partial_owner()
        lifecycle = self.lifecycle(owner)
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original_publish = f.store.publish_projection
        original_stop = self.shutdown.stop
        calls = []

        def blocked(*args, **kwargs):
            entered.set()
            try:
                if not release.wait(20):
                    raise AssertionError("test publication barrier not released")
                return original_publish(*args, **kwargs)
            finally:
                finished.set()

        async def short_stop(request_id, **kwargs):
            result = await original_stop(request_id, timeout=0.03)
            calls.append(result)
            return result

        with patch.object(f.store, "publish_projection", side_effect=blocked), \
                patch.object(self.shutdown, "stop", side_effect=short_stop):
            lifecycle.request_shutdown("single-request")
            async with asyncio.timeout(10):
                while not entered.is_set() or not calls:
                    await asyncio.sleep(0.01)
            self.assertFalse(calls[0])
            self.assertFalse(lifecycle._shutdown_task.done())
            waiter = asyncio.create_task(lifecycle.wait_shutdown())
            await asyncio.sleep(0)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertFalse(lifecycle._shutdown_task.done())
            self.assertEqual(self.final_closes, 0)
            self.assertEqual(len(f.rows("workspace_claims")), 1)
            f.saver._require_open()
            release.set()
            await asyncio.wait_for(lifecycle.wait_shutdown(), 15)
        self.assertTrue(finished.is_set())
        self.assert_terminal()
        self.assertEqual(self.final_closes, 1)
        self.assertTrue(lifecycle.shutdown_evidence("single-request").drain.reservations_settled)
        self.assertTrue(calls[-1])

    async def test_intent_commit_failure_rolls_back_and_keeps_stores_and_claim(self):
        f = self.f
        owner = self.partial_owner()
        lifecycle = self.lifecycle(owner)
        before = f.durable()
        with patch.object(SqliteUnitOfWork, "commit", side_effect=sqlite3.OperationalError("intent commit")):
            lifecycle.request_shutdown("rollback-exit")
            await lifecycle.wait_shutdown()
        self.assertEqual(f.durable(), before)
        self.assertEqual(self.final_closes, 0)
        self.assertEqual(len(f.rows("workspace_claims")), 1)
        self.assertTrue(owner._closed)
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        f.saver._require_open()

    async def test_corrupt_original_cancel_receipt_faults_before_any_terminal_commit(self):
        f = self.f
        owner = self.partial_owner()
        lifecycle = self.lifecycle(owner)
        self.shutdown._intents("corrupt-exit")
        with f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=?", ("cancel:" + f.run["id"],))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "SHUTDOWN_CANCELLATION_RECEIPT_CORRUPT"):
            await self.shutdown.stop("corrupt-exit")
        self.assertEqual(self.final_closes, 0)
        self.assertEqual(f.runs.get(f.run["id"])["status"], "cancelling")
        self.assertEqual(len(f.rows("workspace_claims")), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in f.rows("run_events")))
        self.assertTrue(owner._closed)
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        f.saver._require_open()

    async def close_owner_cancellation(self, stage):
        f = self.f
        owner = f.build()
        lifecycle = self.lifecycle(owner)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        visits = []

        def block():
            visits.append(stage)
            entered.set()
            if not release.wait(20):
                raise AssertionError("close worker not released")

        original_close, original_record = lifecycle._stop_local, lifecycle._record_shutdown

        async def close():
            await asyncio.to_thread(block)
            return await original_close()

        def record(facts):
            block()
            return original_record(facts)

        method, replacement = ("_stop_local", close) if stage == "close" else ("_record_shutdown", record)
        with patch.object(lifecycle, method, side_effect=replacement):
            lifecycle.request_shutdown("cancel-close-owner")
            async with asyncio.timeout(10):
                while not entered.is_set():
                    await asyncio.sleep(0.01)
            original_task = lifecycle._shutdown_task
            original_task.cancel()
            await asyncio.sleep(0.01)
            original_task.cancel()
            lifecycle.request_shutdown("cancel-close-owner")
            await asyncio.sleep(0.01)
            self.assertIs(lifecycle._shutdown_task, original_task)
            self.assertFalse(original_task.done())
            self.assertEqual(visits, [stage])
            self.assertFalse(lifecycle.shutdown_evidence("cancel-close-owner").evidence_refs)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(original_task), 10)
        self.assert_terminal()
        self.assertEqual((visits, self.final_closes), ([stage], 1))
        self.assertTrue(lifecycle.shutdown_evidence("cancel-close-owner").drain.reservations_settled)
        before = f.durable()
        lifecycle.request_shutdown("cancel-close-owner")
        await asyncio.sleep(0)
        self.assertEqual(f.durable(), before)

    async def test_cancelled_lifecycle_owner_retains_original_close_worker(self):
        await self.close_owner_cancellation("close")

    async def test_cancelled_lifecycle_owner_retains_original_evidence_worker(self):
        await self.close_owner_cancellation("record")

    async def test_historical_business_conflict_does_not_become_a_storage_fault(self):
        f = self.f
        owner = self.partial_owner()
        driver = owner.get(f.run["id"])

        async def reject():
            raise IdempotencyConflict("original business rejection")

        driver._turn_task = asyncio.create_task(reject())
        with self.assertRaises(IdempotencyConflict):
            await driver._turn_task
        lifecycle = self.lifecycle(owner)
        lifecycle.request_shutdown("original-conflict")
        await lifecycle.wait_shutdown()
        self.assert_terminal()
        self.assertEqual(f.health.snapshot().status, "healthy")
        self.assertIsInstance(driver._turn_task.exception(), IdempotencyConflict)

    async def test_shutdown_registration_does_not_invent_an_unstarted_graph_binding(self):
        f = self.f
        owner = f.build()
        self.lifecycle(owner)
        before = f.durable()
        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_STORE_MISMATCH"):
            RuntimeCapture(owner.activity, f.store, f.saver)
        self.assertEqual(f.durable(), before)
        self.assertEqual(f.runs.get(f.run["id"])["status"], "queued")
        self.assertEqual((f.http_requests, f.credential_reads, self.final_closes), ([], [], 0))

    async def test_actual_question_wait_shutdown_withdraws_without_resuming_original_graph(self):
        f = self.f
        f.question_before_plan = True
        f.release_request.set()

        def transport(spec):
            value = f.transport(spec)
            value.release_close.set()
            return value

        owner = f.build(http_transport_factory=transport)
        driver = owner.start(f.run["id"])
        async with asyncio.timeout(180):
            while driver.phase != "human_wait":
                if driver._task.done():
                    self.fail(str(driver._task.result()))
                await asyncio.sleep(0.02)
        position = driver.position
        question = f.rows("questions")[0]
        f.scheduler.set_pause(PauseCommand(f.run["id"], 0, idempotency_key="question-pause", action="pause"))
        driver.notify()
        async with asyncio.timeout(20):
            while f.runs.get(f.run["id"])["pause_status"] != "paused":
                if driver._task.done():
                    self.fail(str(driver._task.result()))
                await asyncio.sleep(0.02)

        def checkpoint_rows():
            with closing(sqlite3.connect(f.saver.store_path)) as connection:
                return tuple(tuple(connection.execute("SELECT * FROM " + table + " ORDER BY rowid"))
                    for table in ("checkpoints", "writes"))

        original_checkpoints = checkpoint_rows()
        lifecycle = self.lifecycle(owner)
        capture = RuntimeCapture(owner.activity, f.store, f.saver)

        async def frozen(proof):
            proof.require_held()
            self.assertEqual(checkpoint_rows(), original_checkpoints)

        await capture.run(frozen)
        with patch.object(owner.coordinator, "resume", side_effect=AssertionError("no question consumption")), \
                patch.object(owner.coordinator, "advance", side_effect=AssertionError("no new graph action")):
            lifecycle.request_shutdown("question-exit")
            await asyncio.wait_for(lifecycle.wait_shutdown(), 30)
        self.assert_terminal()
        self.assertEqual(f.runs.get(f.run["id"])["pause_status"], "paused")
        self.assertEqual(f.runs.get(f.run["id"])["pause_generation"], 1)
        current = f.rows("questions")[0]
        self.assertEqual(current["status"], "withdrawn")
        for key in ("id", "wait_position", "entry_dispatch_id", "answer_input_id", "settled"):
            self.assertEqual(current[key], question[key], key)
        self.assertEqual(driver.position, position)
        self.assertEqual(checkpoint_rows(), original_checkpoints)
        self.assertEqual((len(f.http_requests), len(f.credential_reads), self.final_closes), (1, 1, 1))
        with f.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM question_resume_intents WHERE question_id=?",
                (question["id"],)).fetchone())
        self.assertTrue(lifecycle.shutdown_evidence("question-exit").drain.reservations_settled)

    async def test_source_intent_failure_still_signals_and_joins_original_cleanup(self):
        f = self.f
        owner = f.build()
        shutdown = ExecutionShutdown(owner)
        drained = []
        original = owner.stop_and_drain

        async def observed(**kwargs):
            result = await original(**kwargs)
            drained.append(result)
            return result

        def fail(_):
            with f.db.snapshot() as db:
                db.execute("SELECT * FROM missing_shutdown_source").fetchall()

        with patch.object(shutdown, "_intents", side_effect=fail), patch.object(owner, "stop_and_drain", observed):
            with self.assertRaisesRegex(sqlite3.OperationalError, "missing_shutdown_source"):
                await shutdown.stop("fault-exit")
        self.assertEqual(drained, [True])
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        self.assertTrue(owner._closed and owner.models._closed and owner.coordinator._closed)
        self.assertEqual(f.runs.get(f.run["id"])["status"], "queued")


if __name__ == "__main__":
    unittest.main()
