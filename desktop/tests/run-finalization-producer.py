"""Export actual committed finalization facts for C's read-only consumer tests."""

import io
import json
import unittest
from unittest.mock import patch

from devflow.api.content import ProjectionContentService
from devflow.api.observation import ObservationApi, parse_observation
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.artifacts import ArtifactAccessDenied
from devflow.application.common.errors import StorageError
from tests.support.run_queries import run_queries
from tests.integration.test_run_finalization import FinalizationTests


class FinalizationExport(FinalizationTests):
    async def test_export(self):
        await self.ready()
        fixture = self.fixture
        run_id = fixture.run["id"]
        queries = run_queries(fixture.db)
        observation = ObservationApi(queries)
        request = parse_observation("GET", "/api/v2/runs/" + run_id, "", None)
        before = json.loads(observation.response(request))
        with fixture.db.snapshot() as connection:
            before_claims = connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0]
        original_create = MessageRepository.create
        staged_results = []

        def fail_terminal(repository, tx, message):
            created = original_create(repository, tx, message)
            if message["run_id"] == run_id and message["usage_class"] == "run_result":
                self.assertEqual(tx.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0], "succeeded")
                self.assertIsNotNone(tx.execute("SELECT id FROM messages WHERE id=?", (message["id"],)).fetchone())
                staged_results.append(message["id"])
                raise StorageError("test-only terminal transaction rollback")
            return created

        with patch.object(MessageRepository, "create", fail_terminal), self.assertRaises(StorageError):
            await self.finish()
        self.assertEqual(len(staged_results), 1)
        self.assertIsNone(MessageRepository(fixture.db).get(staged_results[0], session_id=fixture.run["session_id"]))
        rolled_back = json.loads(observation.response(request))
        self.assertEqual(rolled_back, before)
        receipt = await self.finish()
        after = json.loads(observation.response(request))
        events = queries.events(run_id, after_seq=before["run"]["last_event_seq"], limit=100).events
        result = next(message for message in after["messages"]["items"] if message["id"] == receipt["result_message_id"])
        registry = SqliteArtifactRegistry(fixture.db)

        class Authorization:
            def authenticate(self, authorization):
                if authorization != "test-only":
                    raise ArtifactAccessDenied("Unauthorized")

            def require_run_access(self, identifier):
                if identifier != run_id:
                    raise ArtifactAccessDenied("Foreign Run")

        content = ProjectionContentService(Authorization(), registry, fixture.store)
        projection_request = {"run_id": run_id, "artifact_id": result["content_ref"],
            "sha256": result["content_hash"], "offset": 0, "limit": 16384}
        pages = []
        while True:
            page = content.read("test-only", projection_request)
            pages.append(page)
            if page["next_offset"] is None:
                break
            projection_request["offset"] = page["next_offset"]
        with fixture.db.snapshot() as connection:
            candidate_raw = connection.execute("SELECT a.id,a.content_hash FROM agent_completion_candidates c "
                "JOIN artifacts a ON a.id=c.report_ref WHERE c.id=?", (self.candidate,)).fetchone()
            before_replay = tuple(connection.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                "(SELECT count(*) FROM model_attempts),(SELECT count(*) FROM artifacts)").fetchone())
            after_claims = connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0]
        refused = []
        for name, change in (("raw_report", {"artifact_id": candidate_raw["id"], "sha256": candidate_raw["content_hash"]}),
            ("foreign_run", {"run_id": "run_foreign"}), ("wrong_hash", {"sha256": "0" * 64})):
            with self.assertRaises(ArtifactAccessDenied):
                content.read("test-only", {**projection_request, **change})
            refused.append(name)
        self.assertEqual(await self.finish(), receipt)
        with fixture.db.snapshot() as connection:
            after_replay = tuple(connection.execute("SELECT (SELECT count(*) FROM messages),(SELECT count(*) FROM run_events),"
                "(SELECT count(*) FROM model_attempts),(SELECT count(*) FROM artifacts)").fetchone())
        self.assertEqual(before_replay, after_replay)
        reopened = run_queries(SqliteDatabase(fixture.db.path)).snapshot(run_id)
        self.assertEqual(reopened, after)
        self.export = {"before": before, "rolled_back": rolled_back, "after": after, "reopened": reopened,
            "events": list(events), "frames": [observation.event_frame(event).decode() for event in events],
            "receipt": receipt, "pages": pages, "refused": refused,
            "evidence": {"before_claims": before_claims, "after_claims": after_claims,
                "counts_before_replay": before_replay, "counts_after_replay": after_replay,
                "sdk_http_requests": len(fixture.http_calls), "graph_position": self.position.kind,
                "source_commit": "6df41b6", "transport": "offline_sdk_http"}}


case = FinalizationExport("test_export")
output = io.StringIO()
result = unittest.TextTestRunner(stream=output, verbosity=2).run(unittest.TestSuite([case]))
if not result.wasSuccessful():
    raise RuntimeError(output.getvalue())
print(json.dumps(case.export, ensure_ascii=True, allow_nan=False))
