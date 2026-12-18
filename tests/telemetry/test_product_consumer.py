"""Original SQLite use cases consumed by the optional shared observer."""

import asyncio
from dataclasses import replace
import os
from threading import Event
import time
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.models import ModelGateway
from devflow.application.runs.control import PauseCommand
from devflow.integrations.telemetry.ports import TelemetryStats
from devflow.runtime.telemetry import event_document
from devflow.runtime.telemetry_consumer import CommittedTelemetryConsumer
from tests.integration.test_readonly_gateway import GatewayFixture
from tests.runtime import test_human as human_fixtures, test_models as model_fixtures
from tests.runtime import test_inputs as input_fixtures


class MemoryTelemetry:
    def __init__(self):
        self.events = []
        self.closed = False
        self.changed = Event()

    def offer(self, event):
        if self.closed:
            return False
        self.events.append(event)
        self.changed.set()
        return True

    def stats(self):
        return TelemetryStats(accepted=len(self.events), exported=len(self.events), closed=self.closed)

    def close(self, timeout=2.0):
        self.closed = True
        return self.stats()


class RuntimeTelemetryConsumerTests(human_fixtures.HumanFixture, unittest.IsolatedAsyncioTestCase):
    boundary = human_fixtures.HumanTests.boundary
    record_segment = human_fixtures.HumanTests.record_segment
    pending = human_fixtures.HumanTests.pending

    def setUp(self):
        self.setup_human()
        self.sink = MemoryTelemetry()
        self.consumer = CommittedTelemetryConsumer(self.db, self.sink)
        self.addCleanup(self.consumer.close)
        self.assertTrue(self.consumer.watch_run(self.identity.run_id))

    async def test_original_run_graph_wait_control_facts_and_replay_dedup(self):
        binding, _, _ = await self.pending()
        self.consumer.poll_once()
        self.assertEqual({event.kind for event in self.sink.events}, {"run", "graph", "wait"})
        self.assertEqual([event.phase for event in self.sink.events if event.kind == "wait"], ["pending"])
        self.human.decide(self.identity, binding, self.decision(binding), idempotency_key="decision")
        self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "pause", "pause"))
        self.consumer.poll_once()
        self.assertEqual([event.phase for event in self.sink.events if event.kind == "wait"], ["pending", "approved"])
        self.assertEqual([event.phase for event in self.sink.events if event.kind == "control"], ["requested"])
        before = tuple(self.sink.events)
        self.consumer.poll_once()
        self.assertEqual(tuple(self.sink.events), before)
        self.assertGreater(self.consumer.stats().duplicates, 0)
        self.assertEqual(self.consumer.stats().failed, 0)
        document = str([event_document(event) for event in self.sink.events])
        for private in ("example.txt", "Prepared file change", "--- /dev/null", "arguments_display", str(self.root)):
            self.assertNotIn(private, document)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM human_resume_intents WHERE status='pending'").fetchone()[0], 1)

    async def test_rollback_and_optional_read_fault_do_not_change_original_owners(self):
        await self.pending()
        self.consumer.poll_once()
        before = tuple(self.sink.events)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET pause_status='requested',pause_generation=pause_generation+1,version=version+1 WHERE id=?",
                       (self.identity.run_id,))
            self.consumer.poll_once()
        self.assertEqual(tuple(self.sink.events), before)
        with patch.object(SqliteDatabase, "snapshot", side_effect=RuntimeError("optional read unavailable")):
            self.consumer.poll_once()
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(self.consumer.stats().failed, 1)

    async def test_close_collects_final_commits_and_stops_acceptance(self):
        await self.pending()
        self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "pause", "pause"))
        result = self.consumer.close(0.5)
        self.assertTrue(result.closed)
        self.assertIn("requested", [event.phase for event in self.sink.events if event.kind == "control"])
        self.assertFalse(self.consumer.watch_run(self.identity.run_id))
        self.assertFalse(self.consumer.offer(self.sink.events[0]))

    def test_terminal_snapshot_retires_watch_and_capacity_is_bounded(self):
        bounded = CommittedTelemetryConsumer(self.db, self.sink, run_capacity=1)
        self.addCleanup(bounded.close)
        self.assertTrue(bounded.watch_run(self.identity.run_id))
        self.assertFalse(bounded.watch_run("another-original-run"))
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=?,version=version+1 WHERE id=?",
                       (self.scheduler.clock().isoformat(), self.identity.run_id))
            tx.commit()
        bounded.poll_once()
        self.assertEqual(self.sink.events[-1].phase, "cancelled")
        self.assertTrue(bounded.watch_run("another-original-run"))

    async def test_actual_reader_thread_and_bounded_incomplete_close(self):
        await self.pending()
        self.consumer.start()
        self.assertTrue(await asyncio.to_thread(self.sink.changed.wait, 2))
        self.assertTrue(self.consumer.close(1).closed)
        blocked = CommittedTelemetryConsumer(self.db, MemoryTelemetry())
        entered, release = Event(), Event()
        original = blocked.poll_once

        def wait():
            entered.set()
            release.wait(3)
            original()

        try:
            with patch.object(blocked, "poll_once", side_effect=wait):
                blocked.start()
                self.assertTrue(await asyncio.to_thread(entered.wait, 1))
                started = time.monotonic()
                self.assertFalse(blocked.close(0.2).closed)
                self.assertLess(time.monotonic() - started, 0.5)
                release.set()
                self.assertTrue(blocked.close(1).closed)
        finally:
            release.set()
            blocked.close(1)


@unittest.skipUnless(os.name == "nt", "Windows native adapter required")
class ToolTelemetryConsumerTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_gateway()

    async def test_real_gateway_commit_is_consumed_without_tool_body_or_reexecution(self):
        sink = MemoryTelemetry()
        consumer = CommittedTelemetryConsumer(self.db, sink)
        self.addCleanup(consumer.close)
        consumer.watch_run(self.identity.run_id)
        result = await self.gateway.execute(self.prepare())
        consumer.poll_once()
        tools = [event for event in sink.events if event.kind == "tool"]
        self.assertEqual(len(tools), 1)
        self.assertEqual((tools[0].call_id, tools[0].phase, tools[0].adopted), (result.call_id, "succeeded", True))
        consumer.poll_once()
        self.assertEqual(len([event for event in sink.events if event.kind == "tool"]), 1)
        document = str(event_document(tools[0]))
        self.assertNotIn("hello.txt", document)
        self.assertNotIn(str(self.repo), document)


class ModelTelemetryConsumerTests(model_fixtures.RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    factory = model_fixtures.ModelGatewayTests.factory
    publish = model_fixtures.ModelGatewayTests.publish
    prepare = model_fixtures.ModelGatewayTests.prepare

    def setUp(self):
        self.sink = MemoryTelemetry()
        model_fixtures.ModelGatewayTests.setUp(self)
        self.addCleanup(self.consumer.close)

    def make_gateway(self):
        self.consumer = CommittedTelemetryConsumer(self.db, self.sink)
        return ModelGateway(self.db, self.scheduler, self.store, self.factory,
            source_check=self.source_check, checkpoint_check=self.checkpoint_check,
            clock=lambda: self.now, jitter=lambda: 0, retirement_timeout=0.05, telemetry=self.consumer)

    async def test_original_billing_callbacks_share_dedup_and_lifecycle(self):
        outcome = await self.gateway.request_once(self.identity, self.prepared)
        usage = {"input_tokens": 30, "output_tokens": 4, "cached_input_tokens": 10,
                 "measurement_quality": "measured"}
        for _ in range(2):
            self.gateway.record_usage(outcome.attempt_id, "bill", revision=2, usage=usage)
        self.assertEqual([event.revision for event in self.sink.events], [1, 2])
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 34)
        self.assertFalse(self.consumer.offer(self.sink.events[-1]))
        self.assertFalse(self.consumer.offer(replace(self.sink.events[-1], phase="failed")))
        self.assertEqual(len(self.sink.events), 2)


class QuestionTelemetryConsumerTests(input_fixtures.InputFixture, unittest.IsolatedAsyncioTestCase):
    pending = input_fixtures.InputTests.pending

    def setUp(self):
        self.setup_inputs()

    async def test_original_question_answer_metadata_has_no_answer_or_prompt(self):
        _, binding, _, _ = await self.pending()
        sink = MemoryTelemetry()
        consumer = CommittedTelemetryConsumer(self.db, sink)
        self.addCleanup(consumer.close)
        consumer.watch_run(self.identity.run_id)
        consumer.poll_once()
        self.human.answer(self.identity, binding, self.command(binding), idempotency_key="answer")
        consumer.poll_once()
        waits = [event for event in sink.events if event.kind == "wait"]
        self.assertEqual([event.phase for event in waits], ["pending", "answered"])
        self.assertIsNone(waits[-1].call_id)
        self.assertEqual(waits[0].identity_at, waits[-1].identity_at)
        self.assertGreater(waits[-1].revision, waits[0].revision)
        self.assertEqual(consumer.stats().failed, 0)
        document = str([event_document(event) for event in waits])
        self.assertNotIn("Choose the target", document)
        self.assertNotIn("actual target", document)
