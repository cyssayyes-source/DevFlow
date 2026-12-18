"""Workspace registration serializes verified identity and overlapping roots."""

import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from contracts.validation import ContractError, validate
from tests.support.conversations import conversation_service
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.workspaces.models import FileIdentity, WorkspaceError
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service


class WorkspaceRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = SqliteDatabase(Path(self.directory.name) / "business.sqlite3")
        self.database.initialize()

    def service(self, root="C:/project", file_id=1):
        return workspace_registration_service(self.database, observe_root=lambda _: WorkspaceRoot(root, FileIdentity(1, file_id)))

    def test_registration_and_session_are_persistent_contract_values(self):
        workspace = self.service().create(name="Project", root="C:/project")
        session = conversation_service(self.database).create_session(workspace_id=workspace["id"], title="Repair")
        validate("api.schema.json", workspace, "Workspace", version=2)
        validate("api.schema.json", session, "Session", version=2)
        restarted = SqliteDatabase(self.database.path)
        with restarted.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT workspace_id FROM sessions WHERE id=?", (session["id"],)).fetchone()[0], workspace["id"])
            self.assertEqual(connection.execute("SELECT root_identity FROM workspaces").fetchone()[0], "1:1")
        self.assertEqual(self.service().get(workspace["id"]), workspace)
        self.assertNotIn("root_identity", workspace)

    def test_duplicate_identity_alias_and_overlapping_paths_are_rejected(self):
        self.service().create(name="Project", root="C:/project")
        for path, file_id in (("C:/alias", 1), ("c:/PROJECT", 2), ("C:/project/child", 3)):
            with self.subTest(path=path), self.assertRaises(WorkspaceError):
                self.service(path, file_id).create(name="Other", root=path)
        self.service("C:/projects", 4).create(name="Sibling", root="C:/projects")

    def test_parent_registration_is_rejected(self):
        self.service("C:/project/child").create(name="Child", root="C:/project/child")
        with self.assertRaises(WorkspaceError):
            self.service("C:/project", 2).create(name="Parent", root="C:/project")

    def test_registered_workspace_and_session_identity_cannot_be_reassigned(self):
        workspace = self.service().create(name="Project", root="C:/project")
        other = self.service("C:/other", 2).create(name="Other", root="C:/other")
        session = conversation_service(self.database).create_session(workspace_id=workspace["id"], title="Repair")
        for sql, values in (
            ("UPDATE workspaces SET root_identity='other' WHERE id=?", (workspace["id"],)),
            ("UPDATE workspaces SET canonical_root='C:/moved' WHERE id=?", (workspace["id"],)),
            ("UPDATE sessions SET workspace_id=? WHERE id=?", (other["id"], session["id"])),
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                with self.database.transaction() as tx:
                    tx.execute(sql, values)

    def test_concurrent_overlapping_registration_has_one_winner(self):
        barrier = threading.Barrier(2)

        def create(index):
            root = "C:/project" if index == 0 else "C:/project/child"

            def observe(_):
                barrier.wait(timeout=5)
                return WorkspaceRoot(root, FileIdentity(1, index + 1))

            try:
                workspace_registration_service(self.database, observe_root=observe).create(name="Project", root=root)
                return "created"
            except WorkspaceError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(create, (0, 1))), ["created", "WORKSPACE_CONFLICT"])

    def test_invalid_requests_and_missing_identity_never_create_facts(self):
        with self.assertRaises(ContractError):
            self.service().create(name="", root="C:/project")
        with self.assertRaises(WorkspaceError):
            workspace_registration_service(self.database, observe_root=lambda _: None).create(name="Project", root="C:/project")
        with self.assertRaises(WorkspaceError):
            conversation_service(self.database).create_session(workspace_id="missing", title="Repair")
        with self.database.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspaces").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM sessions").fetchone()[0], 0)

    @unittest.skipUnless(os.name == "nt", "Requires C's Windows identity adapter")
    def test_real_windows_identity_registers_without_reading_project_files(self):
        from devflow.infrastructure.workspace.windows import WindowsWorkspace

        project = Path(self.directory.name) / "project"
        project.mkdir()
        (project / "user.txt").write_bytes(b"unchanged")

        def observe(root):
            adapter = WindowsWorkspace(root)
            return WorkspaceRoot(str(adapter.root), adapter.root_identity)

        service = workspace_registration_service(self.database, observe_root=observe)
        record = service.create(name="Project", root=str(project))
        self.assertEqual(record["canonical_root"], str(project))
        with self.assertRaises(WorkspaceError):
            service.create(name="Duplicate", root=str(project))
        self.assertEqual((project / "user.txt").read_bytes(), b"unchanged")


if __name__ == "__main__":
    unittest.main()
