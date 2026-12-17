"""Focused persistence contracts for workspace-protection metadata."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from devflow.application.workspace_protection.retention import WorkspaceProtectionRetention
from devflow.workspaces.models import WorkspaceError

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.workspace_protection import SqliteWorkspaceProtectionRepository
from devflow.application.workspace_protection.ports import ProtectionTransaction, WorkspaceProtectionRepository
from devflow.application.workspace_protection.service import WorkspaceProtectionService
from devflow.runtime.workspace_protection import WorkspaceProtectionService as RuntimeProtectionService


NOW = "2026-12-14T00:00:00Z"


class WorkspaceProtectionRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.database = SqliteDatabase(Path(self.temporary.name) / "business.sqlite3")
        self.database.initialize()
        self.repository = SqliteWorkspaceProtectionRepository(self.database)
        self.assertIsInstance(self.repository, WorkspaceProtectionRepository)
        with self.database.transaction() as tx:
            self.assertIsInstance(tx, ProtectionTransaction)
            tx.execute(
                "INSERT INTO workspaces VALUES ('workspace', 'project', 'C:/project', 'volume:1', ?)",
                (NOW,),
            )
            tx.execute("INSERT INTO sessions VALUES ('session', 'workspace', 'session', NULL, ?)", (NOW,))
            tx.execute(
                "INSERT INTO runs (id,session_id,workspace_id,status,graph_thread_id,created_at) "
                "VALUES ('run', 'session', 'workspace', 'queued', 'devflow:run:run', ?)", (NOW,),
            )
            tx.commit()

    def test_task_registration_and_checkpoint_state_share_repository_contract(self):
        with self.database.transaction() as tx:
            registered = self.repository.register_task(
                tx,
                workspace_id="workspace",
                root_identity="volume:1",
                run_id="run",
                created_at=NOW,
            )
            tx.commit()
        self.assertTrue(registered)

        checkpoint = "checkpoint_" + "1" * 32
        with self.database.transaction() as tx:
            self.repository.insert_checkpoint(
                tx,
                checkpoint_id=checkpoint,
                run_id="run",
                ordinal=0,
                phase="baseline",
                call_id=None,
                backend="snapshot",
                revision=None,
                created_at=NOW,
                exclusions={"node_modules": "generated"},
                files=[("src/main.py", "a" * 64, 4, "a" * 64, "1:2", "1:3")],
            )
            tx.commit()

        task, baseline = self.repository.task_and_baseline("run")
        self.assertIsNotNone(task)
        self.assertIsNotNone(baseline)
        position = self.repository.checkpoint_position("run", "baseline", None)
        self.assertEqual(position.existing_id, checkpoint)
        self.assertEqual(position.next_ordinal, 1)
        self.assertEqual(self.repository.checkpoint_files(checkpoint)["src/main.py"]["size"], 4)
        workspace, tasks = self.repository.list_checkpoints("workspace", "run", 10)
        self.assertEqual(workspace[0], "volume:1")
        self.assertEqual(tasks[0]["checkpoints"][0]["excluded_count"], 1)

    def test_runtime_compatibility_import_points_to_application_service(self):
        self.assertIs(RuntimeProtectionService, WorkspaceProtectionService)

    def test_registration_persists_root_identity_conflict(self):
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO protection_repositories VALUES ('workspace', 'volume:1', 1)")
            registered = self.repository.register_task(
                tx,
                workspace_id="workspace",
                root_identity="volume:changed",
                run_id="run",
                created_at=NOW,
            )
            tx.commit()
        task, baseline = self.repository.task_and_baseline("run")
        self.assertFalse(registered)
        self.assertEqual(task["protection_error"], "WORKSPACE_IDENTITY_CHANGED")
        self.assertIsNone(baseline)

    def test_cleanup_claim_tracks_repository_transaction_and_releases_idempotently(self):
        with self.database.transaction() as tx:
            self.repository.register_task(
                tx,
                workspace_id="workspace",
                root_identity="volume:1",
                run_id="run",
                created_at=NOW,
            )
            cleanup = self.repository.begin_cleanup(
                tx,
                workspace_id="workspace",
                operation_id="cleanup_test",
                retain_tasks=10,
            )
            self.assertIsNotNone(cleanup)
            tx.commit()

        with self.database.snapshot() as db:
            self.assertEqual(db.execute(
                "SELECT kind FROM protection_maintenance WHERE operation_id='cleanup_test'"
            ).fetchone()[0], "cleanup")

        with self.database.transaction() as tx:
            self.repository.finish_maintenance(tx, "workspace", "cleanup_test")
            tx.commit()
        with self.database.snapshot() as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM protection_maintenance WHERE operation_id='cleanup_test'"
            ).fetchone())

    def test_manual_cleanup_checks_identity_claim_and_duplicate_operation(self):
        objects = Mock(root=Path("C:/cache"))
        retention = WorkspaceProtectionRetention(self.database, objects, Mock(), self.repository, retain_tasks=10)
        with self.assertRaises(WorkspaceError) as error:
            retention.cleanup("workspace", "other", "operation")
        self.assertEqual(error.exception.code, "WORKSPACE_IDENTITY_CHANGED")
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO protection_maintenance VALUES ('workspace','busy','rollback')")
            tx.commit()
        with self.assertRaises(WorkspaceError) as error:
            retention.cleanup("workspace", "volume:1", "operation")
        self.assertEqual(error.exception.code, "WORKSPACE_BUSY")
        objects.directory.assert_not_called()
        with self.database.transaction() as tx:
            tx.execute("DELETE FROM protection_maintenance WHERE operation_id='busy'")
            tx.commit()
        result = retention.cleanup("workspace", "volume:1", "operation")
        self.assertEqual(retention.cleanup("workspace", "volume:1", "operation"), result)
        objects.prune_unreferenced.assert_called_once()

    def test_cleanup_failure_releases_claim_and_retries_retired_git_refs(self):
        checkpoint = "checkpoint_" + "3" * 32
        with self.database.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=? WHERE id='run'", (NOW,))
            tx.execute(
                "INSERT INTO runs (id,session_id,workspace_id,status,graph_thread_id,created_at,finished_at) "
                "VALUES ('z','session','workspace','cancelled','devflow:run:z',?,?)", (NOW, NOW),
            )
            for run in ("run", "z"):
                self.repository.register_task(tx, workspace_id="workspace", root_identity="volume:1",
                                              run_id=run, created_at=NOW)
            self.repository.insert_checkpoint(tx, checkpoint_id=checkpoint, run_id="run", ordinal=0,
                                              phase="baseline", call_id=None, backend="git", revision="1" * 40,
                                              created_at=NOW, exclusions={}, files=[])
            tx.commit()

        objects, git = Mock(root=Path("C:/cache")), Mock()
        objects.prune_unreferenced.side_effect = [OSError("fixture"), None]
        retention = WorkspaceProtectionRetention(self.database, objects, git, self.repository, retain_tasks=1)
        with self.assertRaises(WorkspaceError):
            retention.prune("workspace")
        with self.database.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT status,error_code FROM protection_cleanups").fetchone()),
                             ("failed", "PROTECTION_CLEANUP_FAILED"))
            self.assertIsNone(db.execute("SELECT 1 FROM protection_maintenance").fetchone())
        self.assertFalse(self.repository.has_task("run"))
        self.assertTrue(self.repository.has_task("z"))
        retention.prune("workspace")
        self.assertEqual([call.args[1] for call in git.prune_revisions.call_args_list], [[checkpoint], [checkpoint]])
        with self.database.snapshot() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM protection_pending_refs").fetchone())
            self.assertIsNotNone(db.execute("SELECT 1 FROM protection_cleanups WHERE status='completed'").fetchone())

    def test_cleanup_rejects_cache_overlap_before_retiring_history(self):
        objects = Mock(root=Path("C:/project/cache"))
        service = WorkspaceProtectionService(self.database, Mock(), objects, Mock(), self.repository,
                                             Mock(), Mock(), Mock())
        with self.assertRaises(WorkspaceError) as raised:
            service.retention.cleanup("workspace", "volume:1", "cleanup")
        self.assertEqual(raised.exception.code, "PROTECTION_STORE_OVERLAP")
        with self.assertLogs("devflow.application.workspace_protection.service", level="WARNING") as logs:
            service.prune("workspace")
        self.assertEqual(logs.records[0].error_code, "PROTECTION_STORE_OVERLAP")
        objects.directory.assert_not_called()
        with self.database.snapshot() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM protection_maintenance").fetchone())

    def test_rollback_claim_is_persisted_and_settled_idempotently(self):
        checkpoint = "checkpoint_" + "2" * 32
        with self.database.transaction() as tx:
            self.repository.register_task(
                tx,
                workspace_id="workspace",
                root_identity="volume:1",
                run_id="run",
                created_at=NOW,
            )
            self.repository.insert_checkpoint(
                tx,
                checkpoint_id=checkpoint,
                run_id="run",
                ordinal=0,
                phase="baseline",
                call_id=None,
                backend="snapshot",
                revision=None,
                created_at=NOW,
                exclusions={},
                files=[],
            )
            state = self.repository.rollback_context(
                tx,
                workspace_id="workspace",
                run_id="run",
                target_id=checkpoint,
                operation_id="rollback_test",
            )
            self.assertFalse(state.busy)
            self.assertEqual(state.checkpoint_count, 1)
            self.repository.start_rollback(
                tx,
                workspace_id="workspace",
                run_id="run",
                target_id=checkpoint,
                operation_id="rollback_test",
            )
            tx.commit()

        with self.database.transaction() as tx:
            state = self.repository.rollback_context(
                tx,
                workspace_id="workspace",
                run_id="run",
                target_id=checkpoint,
                operation_id="rollback_test",
            )
            self.assertTrue(state.busy)
            self.repository.finish_rollback(
                tx,
                workspace_id="workspace",
                operation_id="rollback_test",
                status="completed",
                result={"status": "completed"},
            )
            tx.commit()

        with self.database.transaction() as tx:
            state = self.repository.rollback_context(
                tx,
                workspace_id="workspace",
                run_id="run",
                target_id=checkpoint,
                operation_id="rollback_test",
            )
            self.assertFalse(state.busy)
            self.assertEqual(state.previous["status"], "completed")
            tx.commit()


if __name__ == "__main__":
    unittest.main()
