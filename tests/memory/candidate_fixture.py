"""Terminal Run fixture shared by candidate tests and retrieval benchmarks."""

from hashlib import sha256

from devflow.conversations.messages import MessageRepository
from devflow.application.runs.queued_cancellation import cancel_queued
from devflow.infrastructure.sqlite.repositories.run_cancellation import SqliteQueuedCancellationLedger
from devflow.runtime.scheduler import _event
from devflow.memory import MemoryScope


STAMP = "2026-12-10T00:00:00Z"


class CandidateRunFixture:
    def make_run(self, run_id, *, status="succeeded", scope=MemoryScope("workspace", "workspace_one"), validation="not_run", with_event=True):
        session_id = "session_" + run_id
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO sessions VALUES (?, ?, 'Task', NULL, ?)", (session_id, scope.id, STAMP))
            tx.execute(
                """INSERT INTO runs(id, session_id, workspace_id, status, graph_thread_id, created_at,
                                    finished_at, validation_status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, session_id, scope.id, "queued" if status == "cancelled" else status,
                 f"devflow:run:{run_id}", STAMP, STAMP if status in {"succeeded", "failed"} else None, validation),
            )
            if status == "cancelled":
                row = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
                cancel_queued(SqliteQueuedCancellationLedger(tx, MessageRepository(self.db)), row, STAMP)
            if status in {"succeeded", "failed"} and with_event:
                content = f"Original {status} result"
                message_id = "message_" + run_id
                MessageRepository(self.db).create(tx, {
                    "id": message_id, "run_id": run_id, "session_id": session_id, "role": "assistant",
                    "status": "final", "version": 1, "content": content, "content_offset": len(content),
                    "content_hash": sha256(content.encode()).hexdigest(), "created_at": STAMP,
                    "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                    "based_input_seq": 0, "context_revision": 0, "usage_class": "run_result",
                    "superseded_reason": None,
                })
                tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, run_id))
                _event(tx, run_id, "run.finished", {"status": status, "finished_at": STAMP,
                       "validation_status": validation, "result_message_id": message_id}, STAMP)
            tx.commit()
