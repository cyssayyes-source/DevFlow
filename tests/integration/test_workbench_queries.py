"""Actual discovery snapshots, pagination and workbench write admission."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from contracts.api import validate_http_response
from contracts.validation import ContractError
from devflow.conversations.messages import MessageRepository
from tests.support.conversations import conversation_service
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.database import _canonical_json
from devflow.runtime.health import HealthGate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.workspaces.models import FileIdentity, WorkspaceError
from devflow.application.common.errors import QueryError
from tests.support.workbench_queries import reopened_workbench_queries, workbench_queries
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.runtime.support import NOW, RuntimeFixture


class WorkbenchQueryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = SqliteDatabase(Path(temporary.name) / "business.sqlite3")
        self.db.initialize()
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.queries = workbench_queries(self.db, health=self.health)
        self.conversations = conversation_service(self.db, health=self.health)

    def workspace(self, index):
        service = workspace_registration_service(self.db, health=self.health, observe_root=lambda _: WorkspaceRoot(
            f"C:/project{index}", FileIdentity(1, index)))
        return service.create(name=f"Project {index}", root=f"C:/project{index}")

    def test_paginated_entities_keep_original_membership_and_survive_database_reopen(self):
        workspaces = [self.workspace(index) for index in range(1, 4)]
        sessions = [self.conversations.create_session(workspace_id=item["id"], title=item["name"]) for item in workspaces]
        for query, expected, create in (
            (self.queries.workspaces, workspaces, lambda: self.workspace(4)),
            (self.queries.sessions, sessions,
             lambda: self.conversations.create_session(workspace_id=workspaces[0]["id"], title="Later")),
        ):
            with self.subTest(query=query.__name__):
                first = query(limit=1)
                later = create()
                values = list(first["items"])
                cursor = first["next_cursor"]
                while cursor is not None:
                    page = query(cursor=cursor, limit=1)
                    values.extend(page["items"])
                    cursor = page["next_cursor"]
                self.assertEqual(values, expected)
                self.assertEqual(query()["items"], expected + [later])
        reopened = reopened_workbench_queries(str(self.db.path))
        self.assertEqual(reopened.workspaces(), self.queries.workspaces())
        self.assertEqual(reopened.sessions(), self.queries.sessions())

    def test_cursor_is_opaque_collection_and_instance_bound(self):
        workspace = self.workspace(1)
        self.workspace(2)
        for name in ("One", "Two"):
            self.conversations.create_session(workspace_id=workspace["id"], title=name)
        cursor = self.queries.workspaces(limit=1)["next_cursor"]
        for query, candidate in (
            (self.queries.sessions, cursor),
            (workbench_queries(self.db).workspaces, cursor),
            (self.queries.workspaces, cursor[:-1] + ("A" if cursor[-1] != "A" else "B")),
            (self.queries.workspaces, cursor + "="),
            (self.queries.workspaces, ""),
            (self.queries.workspaces, "forged"),
            (self.queries.workspaces, True),
        ):
            with self.subTest(candidate=candidate), self.assertRaisesRegex(QueryError, "INVALID_WORKBENCH_CURSOR"):
                query(cursor=candidate)
        self.assertEqual(self.health.snapshot().status, "healthy")
        for limit in (0, 101, True, 1.0):
            with self.subTest(limit=limit), self.assertRaisesRegex(QueryError, "INVALID_PAGE_LIMIT"):
                self.queries.sessions(limit=limit)

    def test_multibyte_workspace_pages_are_byte_bounded_without_omitting_entities(self):
        with self.db.transaction() as tx:
            for index in range(75):
                tx.execute("INSERT INTO workspaces VALUES (?,?,?,?,?)", (
                    f"workspace_{index}", "Name", f"C:/p{index}/" + "\U0001f600" * 4000, f"1:{index}", NOW))
            tx.commit()
        cursor, identifiers, pages = None, [], 0
        while True:
            page = self.queries.workspaces(cursor=cursor, limit=100)
            self.assertLessEqual(len(_canonical_json(page).encode()), 1024 * 1024)
            identifiers.extend(item["id"] for item in page["items"])
            pages += 1
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertGreater(pages, 1)
        self.assertEqual(identifiers, [f"workspace_{index}" for index in range(75)])

    def test_reads_remain_available_under_closed_admission_but_database_errors_fault_health(self):
        workspace = self.workspace(1)
        self.health.hold("test-maintenance")
        with self.health.lifecycle.hold_ingress():
            self.assertEqual(self.queries.workspaces()["items"], [workspace])
        with patch.object(self.db, "snapshot", side_effect=sqlite3.OperationalError("read failed")):
            with self.assertRaises(sqlite3.OperationalError):
                self.queries.workspaces()
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_lifecycle_and_health_gate_reject_before_workspace_observation(self):
        observed = []
        service = workspace_registration_service(self.db, health=self.health, observe_root=lambda path: observed.append(path))
        with self.health.lifecycle.hold_ingress():
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                service.create(name="Project", root="C:/project")
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                self.conversations.create_session(workspace_id="missing", title="Session")
        self.health.hold("test-maintenance")
        with self.assertRaisesRegex(AdmissionDenied, "ADMISSION_CLOSED"):
            service.create(name="Project", root="C:/project")
        self.health.release("test-maintenance")
        self.health.storage_fault("TEST_FAILURE")
        with self.assertRaisesRegex(AdmissionDenied, "BACKEND_NOT_READY"):
            service.create(name="Project", root="C:/project")
        self.assertEqual(observed, [])

    def test_workspace_observation_is_tracked_and_rechecks_maintenance_before_insert(self):
        def observe(path):
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                with self.health.lifecycle.hold_ingress():
                    self.fail("Observation escaped lifecycle tracking")
            self.health.hold("test-maintenance")
            return WorkspaceRoot(path, FileIdentity(1, 1))

        service = workspace_registration_service(self.db, health=self.health, observe_root=observe)
        with self.assertRaisesRegex(AdmissionDenied, "ADMISSION_CLOSED"):
            service.create(name="Project", root="C:/project")
        self.assertEqual(self.queries.workspaces()["items"], [])
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_session_rechecks_maintenance_after_waiting_for_transaction(self):
        workspace = self.workspace(1)
        transaction = self.db.transaction

        @contextmanager
        def enter():
            with transaction() as tx:
                self.health.hold("test-maintenance")
                yield tx

        with patch.object(self.db, "transaction", enter):
            with self.assertRaisesRegex(AdmissionDenied, "ADMISSION_CLOSED"):
                self.conversations.create_session(workspace_id=workspace["id"], title="Session")
        self.assertEqual(self.queries.sessions()["items"], [])
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_write_failure_rolls_back_and_faults_health_without_reclassifying_expected_refusals(self):
        workspace = self.workspace(1)
        with self.assertRaises(WorkspaceError):
            self.workspace(1)
        with self.assertRaises(WorkspaceError):
            self.conversations.create_session(workspace_id="missing", title="Session")
        with self.assertRaises(ContractError):
            self.conversations.create_session(workspace_id=workspace["id"], title="")
        self.assertEqual(self.health.snapshot().status, "healthy")
        with patch.object(SqliteUnitOfWork, "commit", side_effect=StorageError("disk failure")):
            with self.assertRaises(StorageError):
                self.conversations.create_session(workspace_id=workspace["id"], title="Session")
        self.assertEqual(self.queries.sessions()["items"], [])
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        with self.health.lifecycle.hold_ingress() as proof:
            proof.require_held()


class WorkbenchRunQueryTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.queries = workbench_queries(self.db, health=self.health)

    def test_session_projects_latest_run_including_terminal_and_exact_configuration(self):
        first = self.new_run()
        page = self.queries.sessions()
        validate_http_response("listSessions", 200, page, version=2)
        self.assertEqual(page["items"][0]["current_run"], first)
        self.assertIsNone(page["items"][1]["current_run"])
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=?,cancel_requested_at=? WHERE id=?",
                       (NOW, NOW, first["id"]))
            MessageRepository(self.db).create(tx, {
                "id": "terminal_message", "session_id": first["session_id"], "run_id": first["id"],
                "role": "assistant", "status": "final", "version": 1, "content": "Cancelled.",
                "content_offset": len("Cancelled."), "created_at": NOW,
                "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                "based_input_seq": 0, "context_revision": 0, "usage_class": "run_result", "superseded_reason": None,
            })
            tx.execute("UPDATE runs SET result_message_id='terminal_message' WHERE id=?", (first["id"],))
            tx.commit()
        self.assertEqual(self.queries.sessions()["items"][0]["current_run"], self.service.get(first["id"]))
        request = {"text": "Second Run", "execution_mode": "controlled_local",
                   "model": {"provider_id": "openai", "model_id": "second-model", "api_profile": "openai.responses.v1"},
                   "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                              "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                              "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared = self.service.prepare("first", request, binding=self.binding, catalog=self.catalog,
                                        graph_version="runtime-fixture-v1", state_schema_version=1, capabilities=frozenset())
        latest = self.service.create("first", request, idempotency_key="second-run", prepared=prepared)
        self.assertEqual(self.queries.sessions()["items"][0]["current_run"], latest)
        reopened = reopened_workbench_queries(str(self.db.path))
        self.assertEqual(reopened.sessions(), self.queries.sessions())

    def test_session_projection_uses_one_read_snapshot_without_per_session_run_queries(self):
        self.new_run()
        self.new_run("third")
        original = self.db.snapshot
        statements, transactions = [], []

        @contextmanager
        def observed():
            transactions.append(1)
            with original() as connection:
                self.assertEqual(connection.execute("PRAGMA query_only").fetchone()[0], 1)
                connection.set_trace_callback(statements.append)
                yield connection

        with patch.object(self.db, "snapshot", observed):
            result = self.queries.sessions()
        self.assertEqual(len(result["items"]), 3)
        self.assertEqual(len(transactions), 1)
        selects = [sql for sql in statements if sql.startswith("SELECT")]
        self.assertEqual(len(selects), 2)
        self.assertFalse(any(sql.startswith(("INSERT", "UPDATE", "DELETE")) for sql in statements))


if __name__ == "__main__":
    unittest.main()
