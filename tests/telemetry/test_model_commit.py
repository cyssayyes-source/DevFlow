"""Production model callbacks against real SQLite, without model network I/O."""

import asyncio
from unittest.mock import patch
import unittest

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.model_telemetry import publish_model_evidence
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import IdempotencyConflict
from devflow.integrations.telemetry.ports import NoopTelemetry
from devflow.runtime.telemetry import event_document, observation_id
from tests.runtime import test_models as fixtures
from tests.runtime.support import RuntimeFixture


class _Sink:
    def __init__(self, owner):
        self.owner = owner
        self.events = []
        self.raise_on_offer = False

    def offer(self, event):
        # Another writer can already observe the original retirement/evidence.
        with self.owner.db.transaction() as tx:
            row = tx.execute("SELECT status,local_retirement_ref FROM model_attempts WHERE id=?",
                             (event.attempt_id,)).fetchone()
            evidence = tx.execute("SELECT revision FROM model_usage_evidence WHERE attempt_id=? AND revision=?",
                                  (event.attempt_id, event.revision)).fetchone()
            self.owner.assertIsNotNone(row["local_retirement_ref"])
            self.owner.assertIsNotNone(evidence)
            tx.commit()
        self.events.append(event)
        if self.raise_on_offer:
            raise RuntimeError("observer unavailable")
        return True


class ModelCommitTelemetryTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    factory = fixtures.ModelGatewayTests.factory
    publish = fixtures.ModelGatewayTests.publish
    prepare = fixtures.ModelGatewayTests.prepare
    wait_provider = fixtures.ModelGatewayTests.wait_provider

    def setUp(self):
        self.sink = _Sink(self)
        fixtures.ModelGatewayTests.setUp(self)

    def make_gateway(self):
        return ModelGateway(self.db, self.scheduler, self.store, self.factory,
            source_check=self.source_check, checkpoint_check=self.checkpoint_check,
            clock=lambda: self.now, jitter=lambda: 0, retirement_timeout=0.05, telemetry=self.sink)

    async def test_original_commit_and_late_usage_are_absolute_and_replay_is_silent(self):
        result = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(result.kind, "accepted")
        initial = self.sink.events[0]
        self.assertTrue(initial.adopted)
        self.assertIsNone(initial.graph_segment_id)
        self.assertEqual(initial.parent_id, self.run["id"])
        self.assertEqual((initial.usage.input_tokens, initial.usage.output_tokens), (20, 7))
        self.assertEqual(initial.revision, 1)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=? WHERE id=?",
                       (self.now.isoformat(), self.run["id"]))
            tx.commit()
        # A new owner has no process-local adoption/segment cache to consult.
        self.gateway = self.make_gateway()
        usage = {"input_tokens": 30, "output_tokens": 4, "cached_input_tokens": 10,
                 "measurement_quality": "measured"}
        for _ in range(2):
            self.gateway.record_usage(result.attempt_id, "bill", revision=2, usage=usage)
        corrected = self.sink.events[1]
        self.assertEqual(len(self.sink.events), 2)
        self.assertEqual((corrected.usage.input_tokens, corrected.usage.output_tokens), (30, 4))
        self.assertTrue(corrected.adopted)
        self.assertEqual(corrected.identity_at, initial.identity_at)
        self.assertEqual(corrected.started_at, initial.started_at)
        self.assertEqual(corrected.ended_at, initial.ended_at)
        self.assertEqual(observation_id(corrected.run_id, corrected.kind, corrected.entity_id),
                         observation_id(initial.run_id, initial.kind, initial.entity_id))
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 34)
        document = str(event_document(corrected))
        for private in (self.response_text, "Inspect README", str(self.root), "response_ref", "request"):
            self.assertNotIn(private, document)
        with self.assertRaises(IdempotencyConflict):
            self.gateway.record_usage(result.attempt_id, "bill", revision=2, usage={**usage, "output_tokens": 5})
        self.assertEqual(len(self.sink.events), 2)

    async def test_stale_completed_attempt_is_not_reported_as_adopted(self):
        self.release_immediately = False
        task = asyncio.create_task(self.gateway.request_once(self.identity, self.prepared))
        provider = await self.wait_provider()
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET received_input_seq=1 WHERE id=?", (self.run["id"],))
            tx.commit()
        provider.release.set()
        self.assertEqual((await task).kind, "stale")
        self.assertEqual(len(self.sink.events), 1)
        self.assertEqual(self.sink.events[0].phase, "completed")
        self.assertFalse(self.sink.events[0].adopted)

    async def test_sink_read_and_projection_faults_do_not_change_committed_billing(self):
        self.sink.raise_on_offer = True
        result = await self.gateway.request_once(self.identity, self.prepared)
        self.assertEqual(result.kind, "accepted")
        usage = {"input_tokens": 30, "output_tokens": 4, "cached_input_tokens": 10,
                 "measurement_quality": "measured"}
        with patch("devflow.runtime.model_telemetry.model_attempt_evidence",
                   side_effect=RuntimeError("observer read unavailable")):
            self.gateway.record_usage(result.attempt_id, "bill", revision=2, usage=usage)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 34)
        with patch("devflow.runtime.model_telemetry.project_model_attempt", side_effect=ValueError("unapproved token")):
            self.gateway.record_usage(result.attempt_id, "bill-3", revision=3, usage={**usage, "output_tokens": 5})
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 35)
        self.assertEqual(len(self.sink.events), 1)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_usage_rollback_does_not_publish_or_charge(self):
        result = await self.gateway.request_once(self.identity, self.prepared)
        with patch.object(self.gateway, "_budget_event", side_effect=RuntimeError("rollback")):
            with self.assertRaisesRegex(RuntimeError, "rollback"):
                self.gateway.record_usage(result.attempt_id, "bill", revision=2, usage={
                    "input_tokens": 30, "output_tokens": 4, "cached_input_tokens": 10,
                    "measurement_quality": "measured"})
        self.assertEqual(len(self.sink.events), 1)
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 27)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 1)

    async def test_failed_settlement_commit_does_not_publish(self):
        request = self.gateway._reserve(self.identity, self.prepared)
        result = self.gateway._fallback(request, "MODEL_SEND_FENCED", unsent=True)
        with patch.object(SqliteUnitOfWork, "commit", side_effect=RuntimeError("commit unavailable")):
            with self.assertRaisesRegex(RuntimeError, "commit unavailable"):
                self.gateway._settle(self.identity, request, result, elapsed=0, allow_adoption=False)
        self.assertEqual(self.sink.events, [])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_usage_evidence").fetchone()[0], 0)
            self.assertIsNone(connection.execute("SELECT local_retirement_ref FROM model_attempts").fetchone()[0])

    def test_disabled_sink_performs_no_optional_database_read(self):
        with patch.object(self.db, "read_one", side_effect=AssertionError("optional query")) as reader:
            publish_model_evidence(self.db, None, "missing", 1)
            publish_model_evidence(self.db, NoopTelemetry(), "missing", 1)
        reader.assert_not_called()
