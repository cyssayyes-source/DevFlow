"""Export actual cancellation facts without exposing a public control route."""

import asyncio
import io
import json
import unittest
from unittest.mock import patch

from devflow.api.content import ProjectionContentService
from devflow.api.observation import ObservationApi, parse_observation
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.application.common.artifacts import ArtifactAccessDenied
from devflow.application.common.errors import StorageError
from tests.support.run_queries import run_queries
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class CancellationExport(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_export(self):
        await self.open_graph()
        run_id = self.run["id"]
        self.runtime.inputs.guidance(run_id, {"kind": "guidance", "text": "Unapplied requirement"},
            idempotency_key="cancel-consumer-guidance")
        queries = run_queries(self.db)
        observation = ObservationApi(queries)
        request = parse_observation("GET", "/api/v2/runs/" + run_id, "", None)
        snapshot = lambda: json.loads(observation.response(request))
        before = snapshot()
        service = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway,
            projection_policy=ApprovalRedactionPolicy("cancel-consumer-v1", 1))
        version = before["run"]["version"]
        intent = service.request_cancel(self.identity, expected_run_version=version, idempotency_key="cancel-original")
        accepted = snapshot()
        original_create = MessageRepository.create
        staged_results = []

        def fail_terminal(repository, tx, message):
            created = original_create(repository, tx, message)
            if message["run_id"] == run_id and message["usage_class"] == "run_result":
                self.assertEqual(tx.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0], "cancelled")
                self.assertIsNotNone(tx.execute("SELECT id FROM messages WHERE id=?", (message["id"],)).fetchone())
                staged_results.append(message["id"])
                raise StorageError("test-only cancellation transaction rollback")
            return created

        with patch.object(MessageRepository, "create", fail_terminal), self.assertRaises(StorageError):
            await service.settle_cancel(self.identity, command_id=intent["command_id"])
        self.assertEqual(len(staged_results), 1)
        self.assertIsNone(MessageRepository(self.db).get(staged_results[0], session_id=self.run["session_id"]))
        rolled_back = snapshot()
        self.assertEqual(rolled_back, accepted)
        with self.db.snapshot() as connection:
            before_claims = connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0]
        receipt = await service.settle_cancel(self.identity, command_id=intent["command_id"])
        after = snapshot()
        result = next(message for message in after["messages"]["items"] if message["id"] == receipt["result_message_id"])

        class Authorization:
            def authenticate(self, authorization):
                if authorization != "test-only":
                    raise ArtifactAccessDenied("Unauthorized")

            def require_run_access(self, identifier):
                if identifier != run_id:
                    raise ArtifactAccessDenied("Foreign Run")

        registry = SqliteArtifactRegistry(self.db)
        content = ProjectionContentService(Authorization(), registry, self.store)
        projection_request = {"run_id": run_id, "artifact_id": result["content_ref"],
            "sha256": result["content_hash"], "offset": 0, "limit": 16384}
        pages = [content.read("test-only", projection_request)]
        self.assertIsNone(pages[0]["next_offset"])
        raw = registry.get_artifact(receipt["evidence_ref"])
        self.assertIsNotNone(raw)
        refused = []
        for name, change in (("raw_evidence", {"artifact_id": raw.reference.artifact_id, "sha256": raw.reference.sha256}),
            ("foreign_run", {"run_id": "run_foreign"}), ("wrong_hash", {"sha256": "0" * 64})):
            with self.assertRaises(ArtifactAccessDenied):
                content.read("test-only", {**projection_request, **change})
            refused.append(name)

        def counts():
            with self.db.snapshot() as connection:
                return tuple(connection.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                    "(SELECT count(*) FROM model_attempts),(SELECT count(*) FROM artifacts),"
                    "(SELECT count(*) FROM command_receipts)").fetchone())

        before_replay = counts()
        self.assertEqual(service.request_cancel(self.identity, expected_run_version=version, idempotency_key="cancel-original"), intent)
        self.assertEqual(await service.settle_cancel(self.identity, command_id=intent["command_id"]), receipt)
        after_replay = counts()
        self.assertEqual(before_replay, after_replay)
        reopened = run_queries(SqliteDatabase(self.db.path)).snapshot(run_id)
        self.assertEqual(reopened, after)
        with self.db.snapshot() as connection:
            after_claims = connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0]
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.credential_reads, [])
        accepted_events = queries.events(run_id, after_seq=before["run"]["last_event_seq"], limit=100).events
        accepted_events = tuple(event for event in accepted_events if event["seq"] <= accepted["run"]["last_event_seq"])
        events = queries.events(run_id, after_seq=accepted["run"]["last_event_seq"], limit=100).events
        self.export = {"before": before, "accepted": accepted, "rolled_back": rolled_back, "after": after,
            "reopened": reopened, "receipt": receipt, "pages": pages, "refused": refused,
            "accepted_events": list(accepted_events), "accepted_frames": [observation.event_frame(event).decode() for event in accepted_events],
            "events": list(events), "frames": [observation.event_frame(event).decode() for event in events],
            "evidence": {"before_claims": before_claims, "after_claims": after_claims,
                "counts_before_replay": before_replay, "counts_after_replay": after_replay,
                "sdk_http_requests": 0, "source_commit": "43bbe37", "transport": "no_provider_dispatch"}}


case = CancellationExport("test_export")
output = io.StringIO()
result = unittest.TextTestRunner(stream=output, verbosity=2).run(unittest.TestSuite([case]))
if not result.wasSuccessful():
    raise RuntimeError(output.getvalue())
print(json.dumps(case.export, ensure_ascii=True, allow_nan=False))
