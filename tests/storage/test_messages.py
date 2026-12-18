"""Real SQLite message lifecycle, ownership and atomic durable-event tests."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from contracts.events import validate_event
from contracts.validation import ContractError, loads
from devflow.conversations.messages import MessageConflict, MessageRepository, MessageSourceUnavailable
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.errors import StorageError


NOW = "2026-12-06T00:00:00Z"


class MessageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.db = SqliteDatabase(self.root / "business.sqlite3")
        self.db.initialize()
        self.messages = MessageRepository(self.db)
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('workspace', 'one', 'C:/one', 'volume:one', ?)", (NOW,))
            for suffix in ("one", "two"):
                tx.execute("INSERT INTO sessions VALUES (?, 'workspace', ?, NULL, ?)", (f"session_{suffix}", suffix, NOW))
                tx.execute(
                    """INSERT INTO runs (id, session_id, workspace_id, status, graph_thread_id, created_at)
                       VALUES (?, ?, 'workspace', 'running', ?, ?)""",
                    (f"run_{suffix}", f"session_{suffix}", f"devflow:run:run_{suffix}", NOW),
                )
            tx.commit()

    def message(self, *, identifier="message_one", run_id="run_one", role="assistant", content="", status="draft"):
        return {
            "id": identifier, "session_id": "session_one", "run_id": run_id, "role": role,
            "status": status, "version": 1, "content": content, "content_offset": len(content),
            "created_at": NOW, "source_model_step_id": None, "source_attempt_id": None,
            "source_input_entry_id": None, "based_input_seq": None if run_id is None else 0,
            "context_revision": None if run_id is None else 0,
            "usage_class": "process", "superseded_reason": None,
        }

    def create(self, message=None):
        if message is None:
            message = self.message()
        with self.db.transaction() as tx:
            result = self.messages.create(tx, message)
            tx.commit()
        return result

    def events(self):
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT * FROM run_events WHERE run_id='run_one' ORDER BY seq").fetchall()
            events = [dict(row) | {"payload": loads(row["payload"])} for row in rows]
        for event in events:
            validate_event(event, version=2)
        return events

    def test_unicode_append_finalize_and_restart_keep_origin_and_run_version(self):
        self.create()
        # Astral code point and combining sequence deliberately differ from UTF-16 units.
        text = "A\U0001f680e\u0301"
        with self.db.transaction() as tx:
            message = self.messages.append(tx, message_id="message_one", session_id="session_one",
                                           expected_version=1, start_offset=0, text=text, occurred_at=NOW)
            self.assertEqual(message["content_offset"], 4)
            self.messages.finalize(tx, message_id="message_one", session_id="session_one",
                                   expected_version=2, status="final", occurred_at=NOW)
            tx.commit()
        restarted = MessageRepository(SqliteDatabase(self.db.path))
        message = restarted.get("message_one", session_id="session_one")
        self.assertEqual((message["content"], message["version"], message["status"]), (text, 3, "final"))
        self.assertEqual([event["seq"] for event in self.events()], [1, 2])
        self.assertEqual([event["run_version"] for event in self.events()], [1, 1])
        self.assertEqual(self.events()[0]["payload"]["end_offset"], 4)

    def test_caught_failure_rolls_back_text_events_and_receipt(self):
        self.create()
        with self.db.transaction() as tx:
            self.messages.append(tx, message_id="message_one", session_id="session_one",
                                 expected_version=1, start_offset=0, text="first", occurred_at=NOW)
            tx.store_receipt("test", "key", {}, 200, {}, NOW)
            with self.assertRaises(MessageConflict):
                self.messages.append(tx, message_id="message_one", session_id="session_one",
                                     expected_version=2, start_offset=0, text="stale", occurred_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.messages.get("message_one", session_id="session_one")["content"], "")
        self.assertEqual(self.events(), [])
        with self.db.transaction() as tx:
            self.assertIsNone(tx.find_receipt("test", "key", {}))

    def test_concurrent_append_cas_has_one_winner(self):
        self.create()
        barrier = threading.Barrier(2)

        def append(text):
            barrier.wait(timeout=5)
            with self.db.transaction() as tx:
                try:
                    self.messages.append(tx, message_id="message_one", session_id="session_one",
                                         expected_version=1, start_offset=0, text=text, occurred_at=NOW)
                except MessageConflict:
                    return False
                tx.commit()
                return True

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(append, ["one", "two"]))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(self.events()), 1)

    def test_partial_final_and_superseded_preserve_original_text(self):
        self.create()
        with self.db.transaction() as tx:
            self.messages.append(tx, message_id="message_one", session_id="session_one",
                                 expected_version=1, start_offset=0, text="known portion", occurred_at=NOW)
            self.messages.finalize(tx, message_id="message_one", session_id="session_one",
                                   expected_version=2, status="partial", partial_reason="stream interrupted", occurred_at=NOW)
            self.messages.supersede(tx, message_id="message_one", session_id="session_one",
                                    expected_version=3, reason="new guidance", occurred_at=NOW)
            tx.commit()
        message = self.messages.get("message_one", session_id="session_one")
        self.assertEqual((message["content"], message["status"], message["usage_class"]),
                         ("known portion", "partial", "superseded"))
        self.assertEqual(self.events()[-1]["type"], "message.usage_changed")
        with self.db.transaction() as tx:
            with self.assertRaises(MessageConflict):
                self.messages.finalize(tx, message_id="message_one", session_id="session_one",
                                       expected_version=4, status="final", occurred_at=NOW)

    def test_database_rejects_origin_rewriting_content_replacement_and_promotion(self):
        self.create(self.message(content="answer", status="final"))
        for assignment in (
            "context_revision=1", "based_input_seq=1", "run_id='run_two'", "session_id='session_two'",
            "source_model_step_id='unknown'", "content='replacement'", "usage_class='run_result'",
        ):
            with self.subTest(assignment=assignment), self.db.transaction() as tx:
                with self.assertRaises(sqlite3.IntegrityError):
                    tx.execute(f"UPDATE messages SET {assignment}, version=version+1 WHERE id='message_one'")
        self.assertEqual(self.messages.get("message_one", session_id="session_one")["content"], "answer")

    def test_sources_fail_closed_and_cannot_be_unchecked_strings(self):
        for source in ("model", "input"):
            message = self.message(status="final")
            if source == "model":
                message.update(source_model_step_id="step_unverified", source_attempt_id="attempt_unverified")
            else:
                message.update(role="user", source_input_entry_id="input_unverified")
            with self.subTest(source=source), self.db.transaction() as tx:
                with self.assertRaises(MessageSourceUnavailable):
                    self.messages.create(tx, message)
                with self.assertRaises(StorageError):
                    tx.commit()
        self.assertEqual(self.messages.list(session_id="session_one")["items"], [])

    def test_cross_run_and_stale_context_are_rejected(self):
        for changes in ({"run_id": "run_two"}, {"context_revision": 1}, {"based_input_seq": 1}):
            with self.subTest(changes=changes), self.db.transaction() as tx:
                with self.assertRaises(MessageConflict):
                    self.messages.create(tx, self.message() | changes)
        self.assertIsNone(self.messages.get("message_one", session_id="session_two"))

    def test_new_formal_result_requires_terminal_run_and_cannot_promote_old_text(self):
        formal = self.message(identifier="result_one", content="final summary", status="final") | {"usage_class": "run_result"}
        with self.db.transaction() as tx:
            with self.assertRaises(MessageConflict):
                self.messages.create(tx, formal)
        self.create(self.message(content="process response", status="final"))
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='succeeded', finished_at=?, version=version+1 WHERE id='run_one'", (NOW,))
            self.messages.create(tx, formal)
            tx.commit()
        self.assertEqual(self.messages.get("message_one", session_id="session_one")["usage_class"], "process")
        self.assertEqual(self.messages.get("result_one", session_id="session_one")["usage_class"], "run_result")
        with self.db.transaction() as tx:
            with self.assertRaises(sqlite3.IntegrityError):
                self.messages.create(tx, formal | {"id": "duplicate_result"})

    def test_initial_user_messages_page_stably_with_bound_cursor(self):
        for identifier in ("m3", "m1", "m2"):
            self.create(self.message(identifier=identifier, run_id=None, role="user", status="final", content=identifier))
        first = self.messages.list(session_id="session_one", limit=2)
        self.assertEqual([item["id"] for item in first["items"]], ["m3", "m1"])
        self.create(self.message(identifier="m0", run_id=None, role="user", status="final", content="later"))
        second = self.messages.list(session_id="session_one", limit=2, cursor=first["next_cursor"])
        self.assertEqual([item["id"] for item in second["items"]], ["m2", "m0"])
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(self.events(), [])
        with self.assertRaises(MessageConflict):
            self.messages.list(session_id="session_two", cursor="m1")
        with self.assertRaises(ValueError):
            self.messages.list(session_id="session_one", limit=101)

    def test_projection_requires_registered_same_run_display_hash(self):
        registry = SqliteArtifactRegistry(self.db)
        blobs = self.root / "blobs"
        blobs.mkdir()
        store = LocalArtifactStore(blobs, registry)
        raw = store.publish_raw("run_one", b"original evidence")
        with self.db.transaction() as tx:
            registry.register(tx, raw, kind="raw", created_at=NOW)
            tx.commit()
        projection = store.publish_projection("run_one", b"visible", source_artifact_id=raw.reference.artifact_id,
                                             projection_rule_version=1)
        with self.db.transaction() as tx:
            registry.register(tx, projection, kind="message", created_at=NOW)
            tx.commit()
        message = self.message(status="final")
        message.pop("content")
        message.update(content_ref=projection.reference.artifact_id, content_hash=projection.reference.sha256,
                       content_offset=7)
        for changes in (
            {"content_ref": raw.reference.artifact_id, "content_hash": raw.reference.sha256},
            {"content_ref": "unregistered"}, {"content_hash": "0" * 64},
            {"run_id": "run_two", "session_id": "session_two"},
        ):
            with self.subTest(changes=changes), self.db.transaction() as tx:
                with self.assertRaises(sqlite3.IntegrityError):
                    self.messages.create(tx, message | changes)
                with self.assertRaises(StorageError):
                    tx.commit()
        self.create(message)
        self.assertEqual(self.events()[0]["payload"]["content_ref"], projection.reference.artifact_id)

    def test_long_inline_final_event_requires_projection_without_partial_commit(self):
        self.create()
        text = "a" * 16384
        with self.db.transaction() as tx:
            self.messages.append(tx, message_id="message_one", session_id="session_one",
                                 expected_version=1, start_offset=0, text=text, occurred_at=NOW)
            self.messages.append(tx, message_id="message_one", session_id="session_one",
                                 expected_version=2, start_offset=16384, text="b", occurred_at=NOW)
            tx.commit()
        with self.db.transaction() as tx:
            with self.assertRaises(ContractError):
                self.messages.finalize(tx, message_id="message_one", session_id="session_one",
                                       expected_version=3, status="final", occurred_at=NOW)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.messages.get("message_one", session_id="session_one")["status"], "draft")
        self.assertEqual(len(self.events()), 2)
        registry = SqliteArtifactRegistry(self.db)
        blobs = self.root / "blobs"
        blobs.mkdir()
        store = LocalArtifactStore(blobs, registry)
        content = (text + "b").encode("utf-8")
        raw = store.publish_raw("run_one", content)
        with self.db.transaction() as tx:
            registry.register(tx, raw, kind="raw", created_at=NOW)
            tx.commit()
        projection = store.publish_projection("run_one", content, source_artifact_id=raw.reference.artifact_id,
                                             projection_rule_version=1)
        with self.db.transaction() as tx:
            registry.register(tx, projection, kind="message", created_at=NOW)
            tx.commit()
        with self.db.transaction() as tx:
            with self.assertRaises(MessageConflict):
                self.messages.finalize(tx, message_id="message_one", session_id="session_one", expected_version=3,
                                       status="final", occurred_at=NOW, content_ref=projection.reference.artifact_id,
                                       content_hash="0" * 64)
        with self.db.transaction() as tx:
            self.messages.finalize(tx, message_id="message_one", session_id="session_one", expected_version=3,
                                   status="final", occurred_at=NOW, content_ref=projection.reference.artifact_id,
                                   content_hash=projection.reference.sha256)
            tx.commit()
        self.assertEqual(self.messages.get("message_one", session_id="session_one")["content_offset"], 16385)
        self.assertNotIn("content", self.events()[-1]["payload"])

    def test_invalid_event_timestamp_cannot_commit_the_appended_text(self):
        self.create()
        with self.db.transaction() as tx:
            with self.assertRaises(ContractError):
                self.messages.append(tx, message_id="message_one", session_id="session_one", expected_version=1,
                                     start_offset=0, text="text", occurred_at="not-a-timestamp")
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.messages.get("message_one", session_id="session_one")["version"], 1)

    def test_inline_hash_and_unicode_offset_are_verified(self):
        for changes in ({"content_offset": 1}, {"content_hash": "0" * 64}):
            with self.subTest(changes=changes), self.db.transaction() as tx:
                with self.assertRaises(ValueError):
                    self.messages.create(tx, self.message(content="text", status="final") | changes)
        self.create(self.message(content="text", status="final") | {"content_hash": hashlib.sha256(b"text").hexdigest()})


if __name__ == "__main__":
    unittest.main()
