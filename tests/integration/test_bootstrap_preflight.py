"""Bootstrap inspects original checkpoint files without recovering or mutating them."""

from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from devflow.bootstrap import _FAILED_CHECKPOINT_PREFLIGHTS, _checkpoint_preflight, run_desktop
from devflow.infrastructure.checkpoints.layout import ReadOnlyPreflight
from devflow.infrastructure.checkpoints.sqlite import CheckpointStoreInUse, open_checkpoint_store
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from devflow.application.common.errors import MigrationError


class BootstrapPreflightTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def snapshot(path):
        return {suffix: candidate.read_bytes() for suffix in ("", "-wal", "-shm", "-journal")
            if (candidate := Path(str(path) + suffix)).exists()}

    async def reject_bootstrap(self, path):
        before = self.snapshot(path)
        with patch("devflow.bootstrap.SqliteDatabase.initialize",
                   side_effect=AssertionError("Business initialization preceded checkpoint rejection")) as initialize:
            with self.assertRaises(MigrationError):
                await run_desktop(path.parent, b"")
        initialize.assert_not_called()
        self.assertEqual(self.snapshot(path), before)
        self.assertFalse((path.parent / "business.sqlite3").exists())
        self.assertFalse((path.parent / "artifacts").exists())
        self.assertEqual(list(path.parent.glob(".checkpoint-preflight-*")), [])
        with DataDirectoryLease(path.parent):
            pass

    async def test_closed_foreign_wal_bootstrap_rejects_without_source_sidecars(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoints.sqlite3"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("CREATE TABLE unrelated(value BLOB)")
                connection.commit()
                self.assertEqual(connection.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            self.assertEqual(set(self.snapshot(path)), {""})
            await self.reject_bootstrap(path)

    async def test_live_and_surviving_foreign_wal_rejected_with_exact_source_bytes(self):
        script = """
import os, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.execute('PRAGMA journal_mode=WAL')
connection.execute('CREATE TABLE unrelated(value BLOB)')
connection.execute("INSERT INTO unrelated VALUES (x'00112233')")
connection.commit()
os._exit(0)
"""
        for surviving in (False, True):
            with self.subTest(surviving=surviving), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "checkpoints.sqlite3"
                if surviving:
                    subprocess.run([sys.executable, "-c", script, str(path)], check=True,
                                   capture_output=True, timeout=15)
                    await self.reject_bootstrap(path)
                else:
                    with closing(sqlite3.connect(path)) as connection:
                        connection.execute("PRAGMA journal_mode=WAL")
                        connection.execute("CREATE TABLE unrelated(value BLOB)")
                        connection.execute("INSERT INTO unrelated VALUES (x'00112233')")
                        connection.commit()
                        await self.reject_bootstrap(path)

    async def test_foreign_hot_journal_bootstrap_never_recovers_source(self):
        script = """
import os, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.execute('PRAGMA journal_mode=DELETE')
connection.execute('PRAGMA cache_size=10')
connection.execute('CREATE TABLE unrelated(value BLOB)')
connection.executemany('INSERT INTO unrelated VALUES (?)', [(b'a' * 4096,)] * 256)
connection.commit()
connection.execute('BEGIN IMMEDIATE')
connection.execute('UPDATE unrelated SET value=?', (b'b' * 4096,))
os._exit(0)
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoints.sqlite3"
            subprocess.run([sys.executable, "-c", script, str(path)], check=True,
                           capture_output=True, timeout=15)
            self.assertEqual(Path(str(path) + "-journal").read_bytes()[:8], bytes.fromhex("d9d505f920a163d7"))
            await self.reject_bootstrap(path)

    async def test_foreign_application_id_rejected_before_business_initialization(self):
        for compatible in (False, True):
            with self.subTest(compatible=compatible), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "checkpoints.sqlite3"
                if compatible:
                    async with open_checkpoint_store(path):
                        pass
                with closing(sqlite3.connect(path)) as connection:
                    connection.execute("PRAGMA application_id=42")
                await self.reject_bootstrap(path)

    async def test_compatible_surviving_wal_is_inspected_on_copy_and_left_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoints.sqlite3"
            reference = Path(directory) / "reference.sqlite3"
            async with open_checkpoint_store(reference):
                pass
            with closing(sqlite3.connect(reference)) as connection:
                definitions = [row[0] for row in connection.execute("SELECT sql FROM sqlite_master WHERE type='table'")]
            script = """
import os, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.execute('PRAGMA journal_mode=WAL')
for statement in sys.argv[2:]:
    connection.execute(statement)
connection.execute("INSERT INTO checkpoints VALUES ('thread','child','original',NULL,'opaque',x'ff00',x'0011')")
connection.commit()
os._exit(0)
"""
            subprocess.run([sys.executable, "-c", script, str(path), *definitions], check=True,
                           capture_output=True, timeout=15)
            before = self.snapshot(path)
            self.assertIn("-wal", before)
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
                self.assertEqual(connection.execute("SELECT name FROM sqlite_master").fetchall(), [])
            _checkpoint_preflight(path)
            self.assertEqual(self.snapshot(path), before)
            self.assertEqual(list(path.parent.glob(".checkpoint-preflight-*")), [])
            async with open_checkpoint_store(path) as saver:
                async with saver.conn.execute("SELECT checkpoint,metadata FROM checkpoints") as cursor:
                    self.assertEqual(await cursor.fetchall(), [(b"\xff\x00", b"\x00\x11")])

    async def test_failed_read_only_close_retains_connection_and_both_bootstrap_leases(self):
        class FailedClose(ReadOnlyPreflight):
            fail_close = True

            def close(inspection):
                if inspection.fail_close:
                    raise RuntimeError("injected bootstrap inspection close failure")
                super().close()

        previous = len(_FAILED_CHECKPOINT_PREFLIGHTS)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoints.sqlite3"
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("CREATE TABLE unrelated(value TEXT)")
            before = self.snapshot(path)
            try:
                with patch("devflow.bootstrap.ReadOnlyPreflight", FailedClose), patch(
                        "devflow.bootstrap.SqliteDatabase.initialize") as initialize:
                    with self.assertRaisesRegex(RuntimeError, "injected bootstrap inspection close failure"):
                        await run_desktop(path.parent, b"")
                initialize.assert_not_called()
                self.assertEqual(len(_FAILED_CHECKPOINT_PREFLIGHTS), previous + 1)
                lease, inspection, directory_lease = _FAILED_CHECKPOINT_PREFLIGHTS[-1]
                self.assertIsInstance(inspection, FailedClose)
                self.assertIsNotNone(directory_lease)
                directory_lease.require_held()
                lease.require_held()
                self.assertEqual(inspection.connection.execute("SELECT COUNT(*) FROM unrelated").fetchone(), (0,))
                self.assertEqual(self.snapshot(path), before)
                with self.assertRaises(InstanceAlreadyRunning), DataDirectoryLease(path.parent):
                    self.fail("Backend lock released with an unclosed connection")
                with self.assertRaises(CheckpointStoreInUse):
                    async with open_checkpoint_store(path):
                        self.fail("Store lock released with an unclosed connection")
            finally:
                for lease, inspection, directory_lease in _FAILED_CHECKPOINT_PREFLIGHTS[previous:]:
                    inspection.fail_close = False
                    inspection.close()
                    lease.close()
                    if directory_lease is not None:
                        directory_lease.close()
                del _FAILED_CHECKPOINT_PREFLIGHTS[previous:]
            with DataDirectoryLease(path.parent):
                pass


