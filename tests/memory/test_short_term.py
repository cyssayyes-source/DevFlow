from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.memory.short_term import ShortTermMemoryAssembler, ShortTermMemoryConflict
from devflow.memory.models import MemoryAccess


STAMP = "2026-12-14T00:00:00Z"


class ShortTermMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        Path(".local").mkdir(exist_ok=True)
        self.directory = TemporaryDirectory(dir=".local")
        self.addCleanup(self.directory.cleanup)
        self.database = SqliteDatabase(Path(self.directory.name) / "business.sqlite3")
        self.database.initialize()
        self.access = MemoryAccess(workspace_ids=frozenset({"workspace_1"}))
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES (?, ?, ?, ?, ?)",
                       ("workspace_1", "Project", "C:/project", "root_1", STAMP))
            tx.execute("INSERT INTO sessions VALUES (?, ?, ?, NULL, ?)",
                       ("session_1", "workspace_1", "Task", STAMP))
            tx.execute(
                """INSERT INTO runs(id, session_id, workspace_id, status, graph_thread_id,
                                      created_at, finished_at)
                   VALUES (?, ?, ?, 'running', ?, ?, NULL)""",
                ("run_1", "session_1", "workspace_1", "devflow:run:run_1", STAMP),
            )
            message = "Keep the current scope"
            MessageRepository(self.database).create(tx, {
                "id": "message_1", "run_id": "run_1", "session_id": "session_1", "role": "user",
                "status": "final", "version": 1, "content": message,
                "content_offset": len(message), "content_hash": sha256(message.encode()).hexdigest(),
                "created_at": STAMP, "source_model_step_id": None, "source_attempt_id": None,
                "source_input_entry_id": None, "based_input_seq": 0, "context_revision": 0,
                "usage_class": "process", "superseded_reason": None,
            })
            tx.commit()

    def test_snapshot_keeps_message_and_event_sources_opaque(self) -> None:
        assembler = ShortTermMemoryAssembler(
            self.database,
            access=self.access,
        )

        snapshot = assembler.snapshot(session_id="session_1", run_id="run_1")

        self.assertEqual(snapshot.selected_message_refs, ("message_1",))
        self.assertEqual(snapshot.recent_events, ("event:run_1:1",))
        self.assertEqual(snapshot.summary_refs, ())
        self.assertIsNone(snapshot.checkpoint_ref)
        self.assertEqual(snapshot.input_cursor, (0, 0))
        self.assertEqual(snapshot.coverage, (1, 1))
        self.assertEqual(len(snapshot.source_hash), 64)

    def test_restart_rebuilds_the_identical_snapshot(self) -> None:
        first = ShortTermMemoryAssembler(self.database, access=self.access).snapshot(
            session_id="session_1", run_id="run_1",
        )
        reopened = SqliteDatabase(Path(self.directory.name) / "business.sqlite3")
        self.assertEqual(first, ShortTermMemoryAssembler(reopened, access=self.access).snapshot(
            session_id="session_1", run_id="run_1",
        ))

    def test_workspace_access_is_required(self) -> None:
        with self.assertRaises(ShortTermMemoryConflict):
            ShortTermMemoryAssembler(self.database, access=MemoryAccess()).snapshot(
                session_id="session_1", run_id="run_1",
            )

    def test_recent_page_and_forward_cursor_preserve_message_order(self) -> None:
        with self.database.transaction() as tx:
            MessageRepository(self.database).create(tx, {
                "id": "message_2", "session_id": "session_1", "run_id": None,
                "role": "user", "status": "final", "version": 1,
                "content": "Next task", "content_offset": 9, "created_at": STAMP,
                "source_model_step_id": None, "source_attempt_id": None,
                "source_input_entry_id": None, "based_input_seq": None,
                "context_revision": None, "usage_class": "process", "superseded_reason": None,
            })
            tx.commit()
        assembler = ShortTermMemoryAssembler(self.database, access=self.access)
        recent = assembler.snapshot(session_id="session_1", run_id="run_1", limit=1)
        page = assembler.snapshot(
            session_id="session_1", run_id="run_1", message_cursor="message_1", limit=1,
        )
        self.assertEqual(recent.selected_message_refs, ("message_2",))
        self.assertEqual(page.selected_message_refs, recent.selected_message_refs)
        empty = assembler.snapshot(session_id="session_1", run_id="run_1", message_cursor="message_2")
        self.assertEqual(empty.selected_message_refs, ())
        self.assertIsNone(empty.coverage)

    def test_run_progress_invalidates_the_source_hash(self) -> None:
        assembler = ShortTermMemoryAssembler(self.database, access=self.access)
        before = assembler.snapshot(session_id="session_1", run_id="run_1")
        with self.database.transaction() as tx:
            tx.execute("UPDATE runs SET context_revision=context_revision+1 WHERE id='run_1'")
            tx.commit()
        after = assembler.snapshot(session_id="session_1", run_id="run_1")
        self.assertNotEqual(before.source_hash, after.source_hash)
        self.assertEqual(after.input_cursor, (0, 1))

    def test_cursor_must_belong_to_the_same_session(self) -> None:
        assembler = ShortTermMemoryAssembler(self.database, access=self.access)
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO sessions VALUES ('other','workspace_1','Other',NULL,?)", (STAMP,))
            tx.execute("""INSERT INTO messages(id,session_id,role,status,version,content,
                          content_offset,created_at,usage_class)
                          VALUES ('foreign_message','other','user','final',1,'text',4,?,'process')""", (STAMP,))
            tx.commit()
        with self.assertRaises(ShortTermMemoryConflict):
            assembler.snapshot(session_id="other", run_id="run_1")
        with self.assertRaises(ShortTermMemoryConflict):
            assembler.snapshot(session_id="session_1", run_id="run_1", message_cursor="foreign_message")
        with self.assertRaises(ShortTermMemoryConflict):
            assembler.snapshot(session_id="session_1", run_id="run_1", message_cursor="missing")

    def test_partial_is_explicit_and_superseded_cursor_is_rejected(self) -> None:
        assembler = ShortTermMemoryAssembler(self.database, access=self.access)
        with self.database.transaction() as tx:
            tx.execute("""INSERT INTO messages(id,session_id,run_id,role,status,version,content,
                          content_offset,partial_reason,created_at,based_input_seq,context_revision,usage_class)
                          VALUES ('unfinished','session_1','run_1','assistant','partial',1,'text',4,
                                  'interrupted',?,0,0,'process')""", (STAMP,))
            tx.commit()
        page = assembler.snapshot(session_id="session_1", run_id="run_1", limit=1)
        self.assertEqual(page.partial_message_refs, ("unfinished",))
        with self.database.transaction() as tx:
            tx.execute("""UPDATE messages SET usage_class='superseded', superseded_reason='retry',
                          version=2 WHERE id='unfinished'""")
            tx.commit()
        with self.assertRaises(ShortTermMemoryConflict):
            assembler.snapshot(session_id="session_1", run_id="run_1", message_cursor="unfinished")
        current = assembler.snapshot(session_id="session_1", run_id="run_1")
        self.assertEqual(current.selected_message_refs, ("message_1",))
        self.assertEqual(current.partial_message_refs, ())

    def test_event_and_message_limits_are_independent(self) -> None:
        assembler = ShortTermMemoryAssembler(self.database, access=self.access)
        for invalid in (0, True, 65):
            with self.assertRaises(ValueError):
                assembler.snapshot(session_id="session_1", run_id="run_1", event_limit=invalid)
        with self.database.transaction() as tx:
            tx.execute("""INSERT INTO run_events SELECT run_id,2,type,schema_version,run_version,
                          occurred_at,payload FROM run_events WHERE run_id='run_1' AND seq=1""")
            tx.execute("UPDATE runs SET last_event_seq=2 WHERE id='run_1'")
            tx.commit()
        page = assembler.snapshot(session_id="session_1", run_id="run_1", event_limit=1)
        self.assertEqual(page.recent_events, ("event:run_1:2",))
        self.assertEqual(page.selected_message_refs, ("message_1",))

    def test_snapshot_rejects_stale_run_input_cursor(self) -> None:
        with self.assertRaises(ShortTermMemoryConflict):
            ShortTermMemoryAssembler(self.database, access=self.access).snapshot(
                session_id="session_1", run_id="run_1", input_cursor=(1, 0),
            )

    def test_archived_session_is_not_a_current_short_term_source(self) -> None:
        with self.database.transaction() as tx:
            tx.execute("UPDATE sessions SET archived_at=? WHERE id=?", (STAMP, "session_1"))
            tx.commit()
        with self.assertRaises(ShortTermMemoryConflict):
            ShortTermMemoryAssembler(self.database, access=self.access).snapshot(
                session_id="session_1", run_id="run_1",
            )

