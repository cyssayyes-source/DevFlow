"""Actual Gateway ownership, cancellation and durable retirement without paid I/O."""

import asyncio
from dataclasses import replace
import os
import threading
import unittest
from unittest.mock import patch

from contracts.validation import loads
from tests.support.conversations import conversation_service
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import ProviderBinding
from devflow.application.tool_execution.ports import ExecutionError
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.readonly import ReadOnlyTools
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.integration.test_patch_gateway import PatchFixture
from tests.integration.test_process_gateway import ProcessFixture
from tests.integration.test_readonly_gateway import GatewayFixture
from tests.runtime import test_models as model_support
from tests.runtime.support import RuntimeFixture


class ModelRetirementTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    setUp = model_support.ModelGatewayTests.setUp
    make_gateway = model_support.ModelGatewayTests.make_gateway
    factory = model_support.ModelGatewayTests.factory
    publish = model_support.ModelGatewayTests.publish
    prepare = model_support.ModelGatewayTests.prepare
    wait_provider = model_support.ModelGatewayTests.wait_provider

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_owned_signal_joins_request_close_and_fee_without_adoption(self):
        self.release_immediately = False
        request = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        await asyncio.to_thread(self.gateway.signal_stop, self.identity)
        self.assertTrue(await self.gateway.drain_run(self.identity))
        result = await request
        self.assertNotEqual(result.kind, "accepted")
        self.assertTrue(provider.closed)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 22)
        self.assertEqual(self.gateway.budget(self.run["id"])["reserved"]["tokens"], 0)
        with self.db.transaction() as tx:
            facts = self.gateway.retirement_check(tx, self.identity)
            self.assertEqual(len(facts["attempts"]), 1)
            self.assertEqual(facts["attempts"][0]["provider_closed"], 1)
            self.assertIsNone(tx.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_LOCAL_STOPPING"):
            await self.gateway.request_once(self.identity, self.prepare("later"))
        self.assertEqual(len(provider.calls), 1)

    async def test_signal_during_checkpoint_preflight_reserves_nothing(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def checkpoint(identity, prepared):
            entered.set()
            await release.wait()

        self.gateway._checkpoint = checkpoint
        request = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        await entered.wait()
        self.gateway.signal_stop(self.identity)
        release.set()
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_LOCAL_STOPPING"):
            await request
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertEqual(self.providers, [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT reserved_tokens FROM budget_accounts").fetchone()[0], 0)

    async def test_signal_inside_reservation_rolls_back_and_before_send_charges_zero(self):
        original_check = self.gateway._sources

        def stop_before_commit(tx, basis, now):
            original_check(tx, basis, now)
            self.gateway.signal_stop(self.identity)

        self.gateway._sources = stop_before_commit
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_LOCAL_STOPPING"):
            await self.gateway.request_once(self.identity, self.prepared)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        self.gateway = self.make_gateway()
        original_factory = self.gateway._factory

        def stop_before_send(request):
            provider = original_factory(request)
            self.gateway.signal_stop(self.identity)
            return provider

        self.gateway._factory = stop_before_send
        result = await self.gateway.request_once(self.identity, self.prepared)
        self.assertNotEqual(result.kind, "accepted")
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertEqual(len(self.providers), 1)
        self.assertEqual(self.providers[0].calls, [])
        self.assertTrue(self.providers[0].closed)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 0)

    async def test_late_close_timeout_and_cancelled_wait_keep_original_cleanup(self):
        self.release_immediately = False
        request = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        provider.close_release.clear()
        self.addCleanup(provider.close_release.set)
        self.gateway.signal_stop(self.identity)
        self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.01))
        first = await request
        self.assertEqual(first.error_code, "MODEL_RETIREMENT_UNVERIFIED")
        original_tasks = frozenset(self.gateway._tasks)
        for _ in range(2):
            waiter = asyncio.create_task(self.gateway.drain_run(self.identity, timeout=5))
            await asyncio.sleep(0)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
        self.assertEqual(frozenset(self.gateway._tasks), original_tasks)
        self.assertTrue(all(not task.cancelled() for task in original_tasks))
        provider.close_release.set()
        self.assertTrue(await self.gateway.drain_run(self.identity))
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status,local_retirement_ref FROM model_attempts").fetchone()
            self.assertEqual(row["status"], "unknown")
            self.assertIsNotNone(row["local_retirement_ref"])
            self.assertEqual(connection.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 1)
        self.assertEqual(len(self.providers), 1)

    async def test_run_stop_does_not_signal_another_owned_request(self):
        self.release_immediately = False
        first_identity = self.identity
        first = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        first_provider = await self.wait_provider()
        self.run = self.new_run("third")
        self.identity = self.scheduler.schedule(self.run["id"])
        second = asyncio.create_task(self.gateway.request_once(self.identity, self.prepare("second")))
        second_provider = await self.wait_provider(2)
        self.gateway.signal_stop(first_identity)
        self.assertTrue(await self.gateway.drain_run(first_identity))
        await first
        self.assertTrue(first_provider.closed)
        self.assertFalse(second.done())
        self.assertFalse(second_provider.closed)
        second_provider.release.set()
        self.assertEqual((await second).kind, "accepted")

    async def test_foreign_owner_wrong_identity_and_fresh_gateway_cannot_certify(self):
        self.release_immediately = False
        original = self.gateway
        request = asyncio.create_task(original.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        fresh = self.make_gateway()
        fresh.signal_stop(self.identity)
        self.assertFalse(await fresh.drain_run(self.identity, timeout=0))
        wrong = replace(self.identity, execution_epoch=self.identity.execution_epoch + 1)
        original.signal_stop(wrong)
        self.assertFalse(await original.drain_run(wrong))
        self.assertFalse(request.done())
        provider.release.set()
        await request
        self.assertFalse(await fresh.drain_run(self.identity))
        original.signal_stop(self.identity)
        self.assertTrue(await original.drain_run(self.identity))
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET worker_id='foreign' WHERE id=?", (self.run["id"],))
            tx.commit()
        self.assertFalse(await original.drain_run(self.identity))


@unittest.skipUnless(os.name == "nt", "Windows native read adapter required")
class ToolRetirementTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_gateway()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_actual_read_thread_is_retained_across_timeout_and_waiter_cancellation(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = ReadOnlyTools.read_file

        def read(native, arguments):
            entered.set()
            if not release.wait(5):
                raise AssertionError("read release timed out")
            return original(native, arguments)

        prepared = self.prepare()
        with patch.object(ReadOnlyTools, "read_file", read):
            execution = asyncio.create_task(self.gateway.execute(prepared))
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            self.gateway.signal_stop(self.identity)
            self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.01))
            owned = frozenset(self.gateway._tasks)
            for _ in range(2):
                waiter = asyncio.create_task(self.gateway.drain_run(self.identity))
                await asyncio.sleep(0)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
            self.assertEqual(frozenset(self.gateway._tasks), owned)
            self.assertFalse(execution.done())
            release.set()
            self.assertTrue(await self.gateway.drain_run(self.identity))
            result = await execution
        self.assertEqual(result.status, "cancelled")
        self.assertFalse(result.adopted)
        self.assertEqual(await self.gateway.execute(prepared), result)
        with self.db.transaction() as tx:
            self.assertEqual(len(self.gateway.retirement_check(tx, self.identity)["calls"]), 1)

    async def test_stopped_unreserved_plan_has_real_disposition_without_execution(self):
        prepared = self.prepare()
        self.gateway.plan(prepared)
        self.gateway.signal_stop(self.identity)
        self.assertFalse(await self.gateway.drain_run(self.identity))
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("no adapter")):
            first, second = await asyncio.gather(self.gateway.cancel_planned(self.identity, "read"),
                                                 self.gateway.cancel_planned(self.identity, "read"))
        self.assertEqual(first, second)
        self.assertEqual((first.status, first.result["kind"]), ("cancelled", "not_started"))
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertEqual(await self.gateway.cancel_planned(self.identity, "read"), first)
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT reservation_id FROM tool_calls").fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.completed'").fetchone()[0], 1)

    async def test_signal_before_execute_prevents_plan_or_reservation(self):
        prepared = self.prepare()
        self.gateway.signal_stop(self.identity)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_LOCAL_STOPPING"):
            await self.gateway.execute(prepared)
        self.assertTrue(await self.gateway.drain_run(self.identity))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    async def test_signal_in_reservation_check_keeps_real_plan_but_never_reserves(self):
        visits = 0

        def check(tx, doc, reserved):
            nonlocal visits
            visits += 1
            if visits == 2:
                self.gateway.signal_stop(self.identity)

        self.gateway._call_check = check
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("no read")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.result["kind"]), ("cancelled", "not_started"))
        self.assertTrue(await self.gateway.drain_run(self.identity))
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT reservation_id FROM tool_calls").fetchone()[0])

    async def test_unknown_or_fresh_gateway_never_returns_safe(self):
        with patch.object(ReadOnlyTools, "read_file", side_effect=RuntimeError("unverified")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "unknown")
        self.gateway.signal_stop(self.identity)
        self.assertFalse(await self.gateway.drain_run(self.identity))
        fresh = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=self.bindings)
        fresh.signal_stop(self.identity)
        self.assertFalse(await fresh.drain_run(self.identity))
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_NOT_STARTED_UNVERIFIED"):
            await self.gateway.cancel_planned(self.identity, "read")

    async def test_other_epoch_signal_does_not_stop_current_call(self):
        wrong = replace(self.identity, execution_epoch=self.identity.execution_epoch + 1)
        self.gateway.signal_stop(wrong)
        self.assertFalse(await self.gateway.drain_run(wrong))
        self.assertEqual((await self.gateway.execute(self.prepare())).status, "succeeded")
        fresh = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=self.bindings)
        fresh.signal_stop(self.identity)
        self.assertFalse(await fresh.drain_run(self.identity))
        self.gateway.signal_stop(self.identity)
        self.assertTrue(await self.gateway.drain_run(self.identity))

    async def test_two_owned_run_threads_receive_only_their_own_signal(self):
        first_identity, first_prepared = self.identity, self.prepare()
        second_repo = self.repo.parent / "second"
        second_repo.mkdir()
        (second_repo / "hello.txt").write_bytes(b"another workspace\n")
        workspace = workspace_registration_service(self.db, observe_root=lambda path: WorkspaceRoot(
            str(second_repo), WindowsWorkspace(path).root_identity)).create(name="second", root=str(second_repo))
        session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="second")
        config = self.runs.configuration(self.run["id"])
        request = {"text": "Read second workspace", "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60, "deadline_seconds": 600, "max_graph_steps": 30}}
        preparation = self.runs.prepare(session["id"], request,
            binding=ProviderBinding("provider", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "credential"),
            catalog=config["catalog"], graph_version=first_identity.graph_version, state_schema_version=1,
            capabilities=frozenset({"workspace_read"}))
        self.run = self.runs.create(session["id"], request, idempotency_key="second", prepared=preparation)
        self.identity = self.scheduler.schedule(self.run["id"])
        self.source = self.store.publish_raw(self.run["id"], b"second source")
        with self.db.transaction() as tx:
            self.artifacts.register(tx, self.source, kind="fixed_plan", created_at="2026-12-06T00:00:00Z")
            tx.commit()
        second_prepared = self.prepare("second")
        entered = [threading.Event(), threading.Event()]
        release = [threading.Event(), threading.Event()]
        for event in release:
            self.addCleanup(event.set)
        original = ReadOnlyTools.read_file

        def read(native, arguments):
            index = int(native.workspace.root_identity == WindowsWorkspace(second_repo).root_identity)
            entered[index].set()
            if not release[index].wait(5):
                raise AssertionError("thread was not released")
            return original(native, arguments)

        with patch.object(ReadOnlyTools, "read_file", read):
            first = asyncio.create_task(self.gateway.execute(first_prepared))
            second = asyncio.create_task(self.gateway.execute(second_prepared))
            self.assertTrue(await asyncio.to_thread(entered[0].wait, 5))
            self.assertTrue(await asyncio.to_thread(entered[1].wait, 5))
            self.gateway.signal_stop(first_identity)
            self.assertTrue(self.gateway._stops["read"].is_set())
            self.assertFalse(self.gateway._stops["second"].is_set())
            release[0].set()
            self.assertTrue(await self.gateway.drain_run(first_identity))
            self.assertEqual((await first).status, "cancelled")
            self.assertFalse(second.done())
            release[1].set()
            self.assertEqual((await second).status, "succeeded")


@unittest.skipUnless(os.name == "nt", "Windows patch journal required")
class PatchPlanRetirementTests(PatchFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_patch()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_unreserved_patch_is_retired_without_touching_files(self):
        prepared = self.prepare()
        self.gateway.plan(prepared)
        self.gateway.signal_stop(self.identity)
        with patch.object(self.journal, "execute", side_effect=AssertionError("no patch execution")):
            result = await self.gateway.cancel_planned(self.identity, "patch")
        self.assertEqual(result.status, "cancelled")
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"original\n")
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT status,evidence_ref,not_dispatched_input_id FROM file_changes").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row["status"] == "not_applied" and row["evidence_ref"] and row["not_dispatched_input_id"] is None for row in rows))


@unittest.skipUnless(os.name == "nt", "Windows process workspace required")
class ProcessPlanRetirementTests(ProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_process()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_unreserved_process_disposal_failure_blocks_drain_until_retry(self):
        prepared = self.prepare()
        self.gateway.plan(prepared)
        self.gateway.signal_stop(self.identity)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("no process start")):
            with patch.object(self.journal.backend, "dispose", side_effect=ExecutionError("DISPOSAL_FAILED")):
                with self.assertRaises(ExecutionError):
                    await self.gateway.cancel_planned(self.identity, "process")
            self.assertFalse(await self.gateway.drain_run(self.identity))
            result = await self.gateway.cancel_planned(self.identity, "process")
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(self.journal._prepared, {})
        self.assertTrue(await self.gateway.drain_run(self.identity))
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT reservation_id FROM tool_calls").fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)

    async def test_owned_signal_stops_actual_process_and_preserves_disposal_evidence(self):
        marker = self.repo / "started.txt"
        prepared = self.prepare(self.arguments("from pathlib import Path; import time; "
            "Path('started.txt').write_text('started'); time.sleep(30)", timeout=10))
        await self.approve(prepared)
        running = asyncio.create_task(self.gateway.execute(prepared))
        try:
            for _ in range(500):
                if marker.exists():
                    break
                await asyncio.sleep(0.01)
            self.assertTrue(marker.exists(), "supervised process did not start")
            self.gateway.signal_stop(self.identity)
            self.assertTrue(await self.gateway.drain_run(self.identity, timeout=5))
            result = await running
        finally:
            self.gateway.signal_stop(self.identity)
            await self.gateway.drain_run(self.identity, timeout=5)
            await running
        self.assertEqual(result.status, "cancelled")
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT outcome,disposed,observation FROM process_results").fetchone()
            self.assertEqual((row["outcome"], row["disposed"]), ("cancelled", 1))
            facts = loads(row["observation"])
            self.assertEqual((facts["state"], facts["tree_stopped"], facts["writers_drained"], facts["active_processes"]),
                             ("stopped", True, True, 0))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
