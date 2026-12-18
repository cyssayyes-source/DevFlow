"""Export capacity-failure facts from the actual same-owner terminal service."""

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
from tests.integration.test_graph_retirement import checkpoint_counts
from tests.integration.test_run_failure import RunFailureTests


class FailureExport(RunFailureTests):
    async def test_export(self):
        run_id = self.run["id"]
        queries = run_queries(self.db)
        observation = ObservationApi(queries)
        request = parse_observation("GET", "/api/v2/runs/" + run_id, "", None)
        snapshot = lambda: json.loads(observation.response(request))
        before = snapshot()
        await self.refuse()
        writes = await checkpoint_counts(self.saver)
        self.runtime.inputs.guidance(run_id, {"kind": "guidance", "text": "Unapplied requirement"},
            idempotency_key="failure-consumer-guidance")
        intent = self.failure.request_failure(self.identity)
        accepted = snapshot()
        with self.db.snapshot() as connection:
            segments = [dict(row) for row in connection.execute("SELECT * FROM graph_segments ORDER BY rowid")]
        self.assertEqual(sum(row["status"] == "unknown" for row in segments), 1)
        original_retirement = self.coordinator.record_terminal_retirement
        staged_results = []

        def fail_terminal(tx, identity, evidence_ref, message_id, now):
            original_retirement(tx, identity, evidence_ref, message_id, now)
            self.assertEqual(tx.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0], "failed")
            self.assertIsNotNone(tx.execute("SELECT id FROM messages WHERE id=?", (message_id,)).fetchone())
            self.assertEqual(tx.execute("SELECT count(*) FROM graph_terminal_retirements WHERE run_id=?", (run_id,)).fetchone()[0], 1)
            staged_results.append(message_id)
            raise StorageError("test-only retirement and terminal transaction rollback")

        with patch.object(self.coordinator, "record_terminal_retirement", fail_terminal), self.assertRaises(StorageError):
            await self.failure.settle_failure(self.identity)
        self.assertEqual(len(staged_results), 1)
        self.assertIsNone(MessageRepository(self.db).get(staged_results[0], session_id=self.run["session_id"]))
        rolled_back = snapshot()
        self.assertEqual(rolled_back, accepted)
        with self.db.snapshot() as connection:
            before_claims = connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0]
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 0)
        receipt = await self.failure.settle_failure(self.identity)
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

        before_replay = self.counts()
        self.assertEqual(self.failure.request_failure(self.identity), intent)
        self.assertEqual(await self.make_failure().settle_failure(self.identity), receipt)
        after_replay = self.counts()
        self.assertEqual(before_replay, after_replay)
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        reopened = run_queries(SqliteDatabase(self.db.path)).snapshot(run_id)
        self.assertEqual(reopened, after)
        with self.db.snapshot() as connection:
            after_claims = connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0]
            self.assertEqual([dict(row) for row in connection.execute("SELECT * FROM graph_segments ORDER BY rowid")], segments)
            retirement = connection.execute("SELECT evidence_ref,result_message_id FROM graph_terminal_retirements").fetchall()
            self.assertEqual([tuple(row) for row in retirement], [(receipt["evidence_ref"], receipt["result_message_id"])])
            run = connection.execute("SELECT stop_reason,cancel_requested_at FROM runs WHERE id=?", (run_id,)).fetchone()
            self.assertEqual(tuple(run), ("CONTEXT_LIMIT_EXCEEDED", None))
            for table in ("model_steps", "model_attempts", "tool_calls", "agent_completion_candidates"):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))
        accepted_events = queries.events(run_id, after_seq=before["run"]["last_event_seq"], limit=100).events
        accepted_events = tuple(event for event in accepted_events if event["seq"] <= accepted["run"]["last_event_seq"])
        events = queries.events(run_id, after_seq=accepted["run"]["last_event_seq"], limit=100).events
        self.export = {"before": before, "accepted": accepted, "rolled_back": rolled_back, "after": after,
            "reopened": reopened, "receipt": receipt, "pages": pages, "refused": refused,
            "accepted_events": list(accepted_events), "accepted_frames": [observation.event_frame(event).decode() for event in accepted_events],
            "events": list(events), "frames": [observation.event_frame(event).decode() for event in events],
            "evidence": {"before_claims": before_claims, "after_claims": after_claims,
                "counts_before_replay": before_replay, "counts_after_replay": after_replay,
                "unknown_segments_preserved": 1, "terminal_retirements": len(retirement),
                "stop_reason": run["stop_reason"], "cancel_requested_at": run["cancel_requested_at"],
                "sdk_http_requests": 0, "source_commit": "682018e", "transport": "no_provider_dispatch"}}


case = FailureExport("test_export")
output = io.StringIO()
result = unittest.TextTestRunner(stream=output, verbosity=2).run(unittest.TestSuite([case]))
if not result.wasSuccessful():
    raise RuntimeError(output.getvalue())
print(json.dumps(case.export, ensure_ascii=True, allow_nan=False))
