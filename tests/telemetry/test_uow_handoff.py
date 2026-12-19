"""Execute the proposed A-owned patch in a temporary source copy, never mainline."""

import importlib.util
import os
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from devflow.infrastructure.write_barrier import storage_write_barrier
from devflow.integrations.telemetry.ports import TelemetryEvent


class UowHandoffTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2]
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        base = Path(self.temporary.name)
        source = Path("backend/src/devflow/infrastructure/sqlite/database.py")
        target = base / source
        target.parent.mkdir(parents=True)
        shutil.copyfile(root / source, target)
        patch = root / "docs/implementation/langfuse-uow-wiring.patch"
        # A project-local TEMP must not make git apply resolve paths in the parent checkout.
        result = subprocess.run(["git", "apply", str(patch)], cwd=base,
                                env={**os.environ, "GIT_CEILING_DIRECTORIES": str(base.parent)},
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        spec = importlib.util.spec_from_file_location("telemetry_candidate_database", target)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.uow = module.SqliteUnitOfWork
        self.path = base / "facts.sqlite3"
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY)")
        self.barrier = storage_write_barrier(self.path)
        self.events = []
        self.fail = False

    def connect(self):
        return sqlite3.connect(self.path, isolation_level=None)

    def event(self, revision=1):
        return TelemetryEvent("run-1", "run", "run-1", revision, "succeeded",
                              "2026-12-07T03:00:01Z", "2026-12-07T03:00:00Z")

    def offer(self, event):
        with closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM facts").fetchone()[0], 1)
        self.events.append(event)
        if self.fail:
            raise RuntimeError("synthetic exporter failure")
        return True

    def test_only_successful_commit_notifies_and_sink_failure_preserves_fact(self):
        self.fail = True
        with self.uow(self.connect, self.barrier, telemetry=self) as tx:
            tx.execute("INSERT INTO facts VALUES (1)")
            self.assertTrue(tx.stage_telemetry(self.event()))
            self.assertEqual(self.events, [])
            tx.commit()
        self.assertEqual(len(self.events), 1)
        with closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT id FROM facts").fetchall(), [(1,)])

    def test_rollback_and_commit_failure_never_publish(self):
        with self.uow(self.connect, self.barrier, telemetry=self) as tx:
            tx.execute("INSERT INTO facts VALUES (1)")
            tx.stage_telemetry(self.event())
        self.assertEqual(self.events, [])

        class FailingConnection(sqlite3.Connection):
            def commit(self):
                raise sqlite3.OperationalError("injected commit failure")

        def connect():
            return sqlite3.connect(self.path, isolation_level=None, factory=FailingConnection)

        with self.uow(connect, self.barrier, telemetry=self) as tx:
            tx.execute("INSERT INTO facts VALUES (1)")
            tx.stage_telemetry(self.event())
            with self.assertRaises(sqlite3.OperationalError):
                tx.commit()
        self.assertEqual(self.events, [])
        with closing(self.connect()) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM facts").fetchone()[0], 0)

    def test_pending_batch_is_bounded_and_owns_its_snapshot(self):
        with self.uow(self.connect, self.barrier, telemetry=self) as tx:
            tx.execute("INSERT INTO facts VALUES (1)")
            first = self.event()
            self.assertTrue(tx.stage_telemetry(first))
            object.__setattr__(first, "phase", "failed")
            for revision in range(2, 33):
                self.assertTrue(tx.stage_telemetry(self.event(revision)))
            self.assertFalse(tx.stage_telemetry(self.event(33)))
            tx.commit()
        self.assertEqual(len(self.events), 32)
        self.assertEqual(self.events[0].phase, "succeeded")
