"""Actual registration and snapshot boundaries for public projection metadata."""

import base64
from contextlib import closing, contextmanager
import json
import sqlite3
import unittest
from unittest.mock import patch

from contracts.api import validate_http_response
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import QueryError
from tests.support.run_queries import reopened_run_queries, run_queries
from tests.runtime.support import NOW, RuntimeFixture


class ArtifactQueryTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.run = self.new_run()
        self.queries = run_queries(self.db)
        self.registry = SqliteArtifactRegistry(self.db)

    def register(self, *, run_id=None, content=b"public display", kind="tool_result"):
        run_id = run_id or self.run["id"]
        raw = self.store.publish_raw(run_id, b"private raw evidence: " + content)
        with self.db.transaction() as tx:
            self.registry.register(tx, raw, kind="tool_evidence", created_at=NOW)
            tx.commit()
        projection = self.store.publish_projection(
            run_id, content, source_artifact_id=raw.reference.artifact_id, projection_rule_version=3,
        )
        with self.db.transaction() as tx:
            self.registry.register(tx, projection, kind=kind, created_at=NOW)
            tx.commit()
        return raw, projection

    def corrupt(self, artifact_id, **changes):
        # Bypass immutable-registration guards only to model persisted corruption.
        with closing(sqlite3.connect(self.db.path)) as connection:
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute("PRAGMA ignore_check_constraints=ON")
            connection.execute("DROP TRIGGER IF EXISTS immutable_artifact_registration")
            fields = ",".join(f"{name}=?" for name in changes)
            connection.execute(f"UPDATE artifacts SET {fields} WHERE id=?", (*changes.values(), artifact_id))
            connection.commit()

    def test_only_registered_same_run_projection_metadata_is_public(self):
        raw, projection = self.register()
        other = self.new_run("third")
        foreign_raw, foreign_projection = self.register(run_id=other["id"], content=b"foreign")
        orphan = self.store.publish_projection(
            self.run["id"], b"unregistered", source_artifact_id=raw.reference.artifact_id, projection_rule_version=3,
        )
        raw_only = self.store.publish_raw(self.run["id"], b"not a projection")
        with self.db.transaction() as tx:
            self.registry.register(tx, raw_only, kind="raw", created_at=NOW)
            tx.commit()
        page = self.queries.artifacts(self.run["id"])
        validate_http_response("listArtifacts", 200, page, version=2)
        self.assertEqual(page, {"items": [{
            "id": projection.reference.artifact_id, "run_id": self.run["id"], "kind": "tool_result",
            "content_hash": projection.reference.sha256, "size": len(b"public display"), "created_at": NOW,
            "classification": "redacted_projection", "source_artifact_id": raw.reference.artifact_id,
            "projection_rule_version": 3,
        }], "next_cursor": None})
        encoded = json.dumps(page)
        for private in (foreign_raw.reference.artifact_id, foreign_projection.reference.artifact_id,
                        orphan.reference.artifact_id, raw_only.reference.artifact_id,
                        "private raw evidence", "public display", str(self.root)):
            self.assertNotIn(private, encoded)
        self.assertEqual(run_queries(self.db).artifacts(self.run["id"]), page)

    def test_pages_are_bounded_and_preserve_registration_order(self):
        projections = [self.register(content=f"display {index}".encode())[1] for index in range(101)]
        first = self.queries.artifacts(self.run["id"], limit=100)
        self.assertEqual([item["id"] for item in first["items"]],
                         [item.reference.artifact_id for item in projections[:100]])
        self.assertLess(len(json.dumps(first, ensure_ascii=False).encode()), 1024 * 1024)
        self.assertLessEqual(len(first["next_cursor"]), 2048)
        last = self.queries.artifacts(self.run["id"], cursor=first["next_cursor"], limit=1)
        self.assertEqual([item["id"] for item in last["items"]], [projections[-1].reference.artifact_id])
        self.assertIsNone(last["next_cursor"])

    def test_registration_without_run_events_invalidates_the_collection_cursor(self):
        self.register(content=b"one")
        self.register(content=b"two")
        page = self.queries.artifacts(self.run["id"], limit=1)
        before = self.service.get(self.run["id"])
        self.register(content=b"three")
        self.assertEqual(self.service.get(self.run["id"]), before)
        with self.assertRaisesRegex(QueryError, "SNAPSHOT_CHANGED"):
            self.queries.artifacts(self.run["id"], cursor=page["next_cursor"])
        self.assertEqual(len(self.queries.artifacts(self.run["id"])["items"]), 3)

    def test_valid_metadata_change_and_deleted_projection_invalidate_cursor(self):
        raw, first = self.register(content=b"one")
        _, second = self.register(content=b"two")
        page = self.queries.artifacts(self.run["id"], limit=1)
        self.corrupt(raw.reference.artifact_id, size=raw.reference.size_bytes + 1)
        with self.assertRaisesRegex(QueryError, "SNAPSHOT_CHANGED"):
            self.queries.artifacts(self.run["id"], cursor=page["next_cursor"])
        fresh = self.queries.artifacts(self.run["id"], limit=1)
        with self.db.transaction() as tx:
            tx.execute("DELETE FROM artifacts WHERE id=?", (second.reference.artifact_id,))
            tx.commit()
        with self.assertRaisesRegex(QueryError, "SNAPSHOT_CHANGED"):
            self.queries.artifacts(self.run["id"], cursor=fresh["next_cursor"])
        self.assertEqual(self.queries.artifacts(self.run["id"])["items"][0]["id"], first.reference.artifact_id)

    def test_reused_last_rowid_cannot_replace_a_paged_collection_member(self):
        self.register(content=b"one")
        raw, last = self.register(content=b"two")
        page = self.queries.artifacts(self.run["id"], limit=1)
        with self.db.snapshot() as connection:
            original_ordinal = connection.execute("SELECT rowid FROM artifacts WHERE id=?",
                                                  (last.reference.artifact_id,)).fetchone()[0]
        with self.db.transaction() as tx:
            tx.execute("DELETE FROM artifacts WHERE id=?", (last.reference.artifact_id,))
            tx.commit()
        replacement = self.store.publish_projection(
            self.run["id"], b"replacement", source_artifact_id=raw.reference.artifact_id, projection_rule_version=3,
        )
        with self.db.transaction() as tx:
            self.registry.register(tx, replacement, kind="tool_result", created_at=NOW)
            tx.commit()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT rowid FROM artifacts WHERE id=?",
                                                (replacement.reference.artifact_id,)).fetchone()[0], original_ordinal)
        with self.assertRaisesRegex(QueryError, "SNAPSHOT_CHANGED"):
            self.queries.artifacts(self.run["id"], cursor=page["next_cursor"])

    def test_cursors_bind_run_revision_collection_and_query_instance(self):
        self.register(content=b"one")
        self.register(content=b"two")
        other = self.new_run("third")
        page = self.queries.artifacts(self.run["id"], limit=1)
        cursor = page["next_cursor"]
        decoded = bytearray(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        decoded[-2] ^= 1
        tampered = base64.urlsafe_b64encode(decoded).decode().rstrip("=")
        for bad in ("", "forged", "=", "a" * 2049, True, tampered):
            with self.subTest(cursor=bad), self.assertRaisesRegex(QueryError, "INVALID_SNAPSHOT_CURSOR"):
                self.queries.artifacts(self.run["id"], cursor=bad)
        with self.assertRaisesRegex(QueryError, "INVALID_SNAPSHOT_CURSOR"):
            self.queries.artifacts(other["id"], cursor=cursor)
        with self.assertRaisesRegex(QueryError, "INVALID_SNAPSHOT_CURSOR"):
            reopened_run_queries(str(self.db.path)).artifacts(self.run["id"], cursor=cursor)
        with self.assertRaisesRegex(QueryError, "INVALID_SNAPSHOT_CURSOR"):
            self.queries.snapshot(self.run["id"], tools_cursor=cursor)
        with self.assertRaisesRegex(QueryError, "INVALID_SNAPSHOT_CURSOR"):
            self.queries.snapshot(self.run["id"], changes_cursor=cursor)
        with self.db.snapshot() as connection:
            run = self.queries._run(connection, self.run["id"])
            tools_cursor = self.queries._cursor(run, 1)
        with self.assertRaisesRegex(QueryError, "INVALID_SNAPSHOT_CURSOR"):
            self.queries.artifacts(self.run["id"], cursor=tools_cursor)
        InputService(self.scheduler, self.store).guidance(
            self.run["id"], {"kind": "guidance", "text": "new instruction"}, idempotency_key="guidance",
        )
        with self.assertRaisesRegex(QueryError, "SNAPSHOT_CHANGED"):
            self.queries.artifacts(self.run["id"], cursor=cursor)

    def test_invalid_projection_metadata_is_not_hidden_by_a_page_boundary(self):
        self.register(content=b"first")
        raw, projection = self.register(content=b"second")
        original = {"content_hash": projection.reference.sha256, "size": projection.reference.size_bytes,
                    "kind": "tool_result", "created_at": NOW, "projection_rule_version": 3}
        for field, value in (("content_hash", "f" * 63 + "\n"), ("size", -1), ("kind", "k" * 65),
                             ("created_at", "not-a-timestamp"), ("projection_rule_version", 0)):
            with self.subTest(field=field):
                self.corrupt(projection.reference.artifact_id, **{field: value})
                with self.assertRaisesRegex(QueryError, "RUN_PROJECTION_INCONSISTENT"):
                    self.queries.artifacts(self.run["id"], limit=1)
                self.corrupt(projection.reference.artifact_id, **{field: original[field]})
        self.corrupt(raw.reference.artifact_id, content_hash="bad")
        with self.assertRaisesRegex(QueryError, "RUN_PROJECTION_INCONSISTENT"):
            self.queries.artifacts(self.run["id"])

    def test_projection_source_must_be_raw_and_registered_in_the_same_run(self):
        raw, projection = self.register()
        _, sibling = self.register(content=b"sibling")
        other = self.new_run("third")
        foreign_raw, _ = self.register(run_id=other["id"], content=b"foreign")
        for source_id in ("missing", projection.reference.artifact_id, sibling.reference.artifact_id,
                          foreign_raw.reference.artifact_id):
            with self.subTest(source_id=source_id):
                self.corrupt(projection.reference.artifact_id, source_artifact_id=source_id)
                with self.assertRaisesRegex(QueryError, "RUN_PROJECTION_INCONSISTENT"):
                    self.queries.artifacts(self.run["id"])
        self.corrupt(projection.reference.artifact_id, source_artifact_id=raw.reference.artifact_id)
        self.corrupt(raw.reference.artifact_id, projection_rule_version=1)
        with self.assertRaisesRegex(QueryError, "RUN_PROJECTION_INCONSISTENT"):
            self.queries.artifacts(self.run["id"])

    def test_catalog_identity_collision_is_never_a_run_projection_or_source(self):
        raw, projection = self.register()
        for record in (raw, projection):
            with self.subTest(artifact_id=record.reference.artifact_id):
                with self.db.transaction() as tx:
                    tx.execute("INSERT INTO catalog_artifacts VALUES (?,?,?,?,?,?)",
                               (record.reference.artifact_id, "catalog", record.reference.sha256,
                                record.reference.size_bytes, "restricted_raw", NOW))
                    tx.commit()
                with self.assertRaisesRegex(QueryError, "RUN_PROJECTION_INCONSISTENT"):
                    self.queries.artifacts(self.run["id"])
                with self.db.transaction() as tx:
                    tx.execute("DELETE FROM catalog_artifacts WHERE id=?", (record.reference.artifact_id,))
                    tx.commit()

    def test_concurrent_registration_cannot_split_the_read_snapshot(self):
        _, projection = self.register(content=b"original")
        project = self.queries._artifact
        appended = []

        def interleave(row, run_id):
            if not appended:
                appended.append(self.register(content=b"concurrent")[1])
            return project(row, run_id)

        with patch.object(self.queries, "_artifact", side_effect=interleave):
            page = self.queries.artifacts(self.run["id"])
        self.assertEqual([item["id"] for item in page["items"]], [projection.reference.artifact_id])
        self.assertIsNone(page["next_cursor"])
        self.assertEqual(len(self.queries.artifacts(self.run["id"])["items"]), 2)

    def test_one_read_only_snapshot_and_no_artifact_content_io(self):
        self.register()
        snapshot = self.db.snapshot
        statements = []
        calls = []
        with snapshot() as connection:
            before = tuple(connection.iterdump())

        @contextmanager
        def observe():
            calls.append(1)
            with snapshot() as connection:
                self.assertEqual(connection.execute("PRAGMA query_only").fetchone()[0], 1)
                connection.set_trace_callback(statements.append)
                yield connection

        with patch.object(self.db, "snapshot", observe), \
                patch.object(self.store, "read_projection", side_effect=AssertionError("metadata only")), \
                patch.object(self.store, "read_internal", side_effect=AssertionError("no raw capability")):
            self.queries.artifacts(self.run["id"])
        self.assertEqual(len(calls), 1)
        self.assertFalse(any(statement.startswith(("INSERT", "UPDATE", "DELETE")) for statement in statements))
        with snapshot() as connection:
            self.assertEqual(tuple(connection.iterdump()), before)

    def test_actual_sql_progress_timeout_is_bounded_and_cleared(self):
        original = self.queries._run
        clock = [0.0]

        def expensive(connection, run_id):
            run = original(connection, run_id)
            clock[0] = 5.0
            connection.execute(
                "WITH RECURSIVE count(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM count WHERE n<1000000) "
                "SELECT sum(n) FROM count",
            ).fetchone()
            return run

        with patch("devflow.application.runs.observation.monotonic", side_effect=lambda: clock[0]), \
                patch.object(self.queries, "_run", side_effect=expensive):
            with self.assertRaisesRegex(QueryError, "ARTIFACT_QUERY_TIMEOUT") as raised:
                self.queries.artifacts(self.run["id"])
        self.assertEqual(raised.exception.__cause__.sqlite_errorcode, sqlite3.SQLITE_INTERRUPT)
        self.assertEqual(self.queries.artifacts(self.run["id"]), {"items": [], "next_cursor": None})

    def test_metadata_validation_timeout_returns_no_partial_page(self):
        self.register()
        original = self.queries._artifact
        clock = [0.0]

        def slow_metadata(row, run_id):
            result = original(row, run_id)
            clock[0] = 5.0
            return result

        with patch("devflow.application.runs.observation.monotonic", side_effect=lambda: clock[0]), \
                patch.object(self.queries, "_artifact", side_effect=slow_metadata) as projection:
            with self.assertRaisesRegex(QueryError, "ARTIFACT_QUERY_TIMEOUT"):
                self.queries.artifacts(self.run["id"], limit=1)
        self.assertEqual(projection.call_count, 1)
        self.assertEqual(len(self.queries.artifacts(self.run["id"])["items"]), 1)

    def test_expired_deadline_does_not_mask_source_error_or_unowned_sql_interrupt(self):
        original = self.queries._run
        for external_interrupt in (False, True):
            with self.subTest(external_interrupt=external_interrupt):
                clock = [0.0]

                def source_failure(connection, run_id):
                    run = original(connection, run_id)
                    clock[0] = 6.0
                    if external_interrupt:
                        connection.set_progress_handler(lambda: 1, 1)
                        connection.execute("SELECT 1").fetchone()
                    else:
                        connection.execute("SELECT * FROM missing_artifact_source_table").fetchone()
                    return run

                with patch("devflow.application.runs.observation.monotonic", side_effect=lambda: clock[0]), \
                        patch.object(self.queries, "_run", side_effect=source_failure):
                    with self.assertRaises(sqlite3.OperationalError) as raised:
                        self.queries.artifacts(self.run["id"])
                self.assertEqual(raised.exception.sqlite_errorcode,
                                 sqlite3.SQLITE_INTERRUPT if external_interrupt else sqlite3.SQLITE_ERROR)

    def test_empty_missing_run_and_invalid_limits(self):
        self.assertEqual(self.queries.artifacts(self.run["id"]), {"items": [], "next_cursor": None})
        with self.assertRaisesRegex(QueryError, "RUN_NOT_FOUND"):
            self.queries.artifacts("missing")
        for limit in (0, 101, True, 1.0, "50", None):
            with self.subTest(limit=limit), self.assertRaisesRegex(QueryError, "INVALID_PAGE_LIMIT"):
                self.queries.artifacts(self.run["id"], limit=limit)


if __name__ == "__main__":
    unittest.main()
