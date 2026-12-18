"""Real committed WAL copies and bounded original-freeze backup failures."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.backups import business
from devflow.infrastructure.backups.business import BackupExportError, backup_business
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.write_barrier import WriteBarrier
from devflow.application.common.errors import StorageError


class BusinessBackupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = SqliteDatabase(self.root / "business.sqlite3")
        self.database.initialize()
        self.target = self.root / "copy.sqlite3"
        self.keeper = sqlite3.connect(self.database.path, isolation_level=None)
        self.addCleanup(self.keeper.close)
        self.keeper.execute("PRAGMA wal_autocheckpoint=0")
        self.keeper.execute("SELECT count(*) FROM sqlite_master").fetchone()
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES('workspace','committed','C:/fixture','1:2','2026-12-06T00:00:00Z')")
            tx.commit()

    def backup(self, **options):
        with self.database.write_barrier.hold() as frozen:
            backup_business(self.database, frozen, self.target, **options)
            frozen.require_held()

    def source_bytes(self):
        return {suffix: Path(str(self.database.path) + suffix).read_bytes() for suffix in ("", "-wal")}

    def connection(self, factory):
        return sqlite3.connect(self.database.path.as_uri() + "?mode=ro", uri=True,
            isolation_level=None, timeout=0, factory=factory)

    def test_committed_wal_is_copied_readonly_to_standalone_image(self):
        self.assertGreater(Path(str(self.database.path) + "-wal").stat().st_size, 0)
        before = self.source_bytes()
        inspected = []
        parent = self

        class Connection(sqlite3.Connection):
            def backup(self, target, **options):
                parent.assertEqual(self.execute("PRAGMA query_only").fetchone()[0], 1)
                # Prove mode=ro separately from query_only, then restore the fence.
                self.execute("PRAGMA query_only=OFF")
                with parent.assertRaises(sqlite3.OperationalError):
                    self.execute("INSERT INTO workspaces VALUES('bad','bad','C:/bad','3:4','now')")
                self.execute("PRAGMA query_only=ON")
                inspected.append(options["pages"])
                return super().backup(target, **options)

        with patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
            self.backup()
        self.assertEqual(inspected, [128])
        self.assertEqual(self.source_bytes(), before)
        self.assertTrue(self.target.is_file())
        for suffix in ("-wal", "-shm", "-journal"):
            self.assertFalse(Path(str(self.target) + suffix).exists())
        with closing(sqlite3.connect(self.target.as_uri() + "?mode=ro&immutable=1", uri=True)) as copied:
            self.assertEqual(copied.execute("SELECT name FROM workspaces").fetchall(), [("committed",)])
            self.assertEqual(copied.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertEqual(copied.execute("PRAGMA quick_check").fetchall(), [("ok",)])
            self.assertEqual(copied.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertTrue(self.database.inspect_migration_history(copied))

    def test_rolled_back_work_is_absent_and_source_remains_writable_after_freeze(self):
        with self.database.transaction() as tx:
            tx.execute("UPDATE workspaces SET name='rolled_back'")
        self.backup()
        with closing(sqlite3.connect(self.target)) as copied:
            self.assertEqual(copied.execute("SELECT name FROM workspaces").fetchone()[0], "committed")
        with self.database.transaction() as tx:
            tx.execute("UPDATE workspaces SET name='after'")
            tx.commit()

    def test_wrong_expired_and_path_substituted_freezes_are_rejected(self):
        other = SqliteDatabase(self.root / "other.sqlite3")
        other.initialize()
        with other.write_barrier.hold() as frozen:
            with self.assertRaisesRegex(BackupExportError, "FREEZE_MISMATCH"):
                backup_business(self.database, frozen, self.target)
        with self.database.write_barrier.hold() as expired:
            pass
        with self.assertRaisesRegex(BackupExportError, "FREEZE_NOT_HELD"):
            backup_business(self.database, expired, self.target)
        with WriteBarrier(self.database.path).hold() as unregistered:
            with self.assertRaisesRegex(BackupExportError, "FREEZE_MISMATCH"):
                backup_business(self.database, unregistered, self.target)
        with self.database.write_barrier.hold() as frozen, patch.object(self.database, "path", other.path):
            with self.assertRaisesRegex(BackupExportError, "FREEZE_MISMATCH"):
                backup_business(self.database, frozen, self.target)
        self.assertFalse(self.target.exists())

    def test_another_adapter_for_the_same_canonical_database_can_use_original_freeze(self):
        duplicate = SqliteDatabase(self.root / "." / "business.sqlite3")
        with self.database.write_barrier.hold() as frozen:
            backup_business(duplicate, frozen, self.target)
        self.assertGreater(self.target.stat().st_size, 0)

    def test_existing_destination_or_sidecar_is_preserved(self):
        before = self.source_bytes()
        for suffix in ("", "-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                occupied = Path(str(self.target) + suffix)
                occupied.write_bytes(b"untouched")
                try:
                    with self.assertRaises(BackupExportError):
                        self.backup()
                    self.assertEqual(occupied.read_bytes(), b"untouched")
                    if suffix:
                        self.assertFalse(self.target.exists())
                finally:
                    occupied.unlink()
        self.assertEqual(self.source_bytes(), before)

    def test_nonordinary_source_hardlink_and_missing_source_are_storage_faults(self):
        alias = self.root / "alias.sqlite3"
        os.link(self.database.path, alias)
        try:
            with self.assertRaisesRegex(StorageError, "SOURCE_IDENTITY_CHANGED"):
                self.backup()
        finally:
            alias.unlink()
        missing = SqliteDatabase(self.root / "missing.sqlite3")
        with missing.write_barrier.hold() as frozen:
            with self.assertRaises(StorageError):
                backup_business(missing, frozen, self.target)
        self.assertFalse(self.target.exists())

    def test_wrong_actual_main_connection_is_a_storage_fault(self):
        other = SqliteDatabase(self.root / "other.sqlite3")
        other.initialize()
        with patch.object(business, "_source_connection", side_effect=lambda path: sqlite3.connect(
                other.path.as_uri() + "?mode=ro", uri=True, isolation_level=None)):
            with self.assertRaisesRegex(StorageError, "SOURCE_CONNECTION_MISMATCH"):
                self.backup()
        self.assertFalse(self.target.exists())

    def test_unsupported_ddl_and_invalid_foreign_keys_are_source_faults(self):
        self.keeper.execute("CREATE TABLE unexpected(value TEXT)")
        with self.assertRaisesRegex(StorageError, "structure differs"):
            self.backup()
        self.keeper.execute("DROP TABLE unexpected")
        self.keeper.execute("PRAGMA foreign_keys=OFF")
        self.keeper.execute("INSERT INTO sessions VALUES('orphan','missing','fixture',NULL,'now')")
        with self.assertRaisesRegex(StorageError, "SOURCE_FOREIGN_KEY"):
            self.backup()
        self.assertFalse(self.target.exists())

    def test_database_limit_is_export_failure_before_target_creation(self):
        with patch.object(business, "MAX_DATABASE_BYTES", 1):
            with self.assertRaisesRegex(BackupExportError, "DATABASE_LIMIT"):
                self.backup()
        self.assertFalse(self.target.exists())

    def test_logical_wal_size_limit_precedes_unbounded_integrity_scan(self):
        with self.database.transaction() as tx:
            tx.execute("INSERT INTO command_receipts VALUES('fixture','large',?,200,?,'now')",
                ("a" * 64, '"' + "x" * 1048576 + '"'))
            tx.commit()
        with patch.object(business, "MAX_DATABASE_BYTES", self.database.path.stat().st_size), \
             patch.object(business, "_integrity", side_effect=AssertionError("Check logical page limit first")):
            with self.assertRaisesRegex(BackupExportError, "DATABASE_LIMIT"):
                self.backup()
        self.assertFalse(self.target.exists())

    def test_nonordinary_source_sidecar_and_attached_database_are_refused(self):
        alias = self.root / "wal-alias"
        os.link(Path(str(self.database.path) + "-wal"), alias)
        try:
            with self.assertRaisesRegex(StorageError, "SOURCE_UNSAFE_SIDECAR"):
                self.backup()
        finally:
            alias.unlink()

        def attached(path):
            connection = self.connection(sqlite3.Connection)
            connection.execute("ATTACH DATABASE ':memory:' AS unexpected")
            return connection

        with patch.object(business, "_source_connection", side_effect=attached):
            with self.assertRaisesRegex(StorageError, "SOURCE_CONNECTION_MISMATCH"):
                self.backup()
        self.assertFalse(self.target.exists())

    def test_timeout_during_copy_leaves_stage_and_closes_connections(self):
        original = business.time.monotonic

        class Connection(sqlite3.Connection):
            def backup(self, target, **options):
                with patch.object(business.time, "monotonic", return_value=original() + 100):
                    return super().backup(target, **options)

        with patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
            with self.assertRaisesRegex(BackupExportError, "EXPORT_TIMEOUT"):
                self.backup()
        self.assertTrue(self.target.is_file())
        self.target.rename(self.root / "retained.sqlite3")

    def test_deadline_after_acquisition_still_closes_original_descriptor_and_connection(self):
        original_time, original_open = business.time.monotonic, business.os.open
        elapsed = False
        acquired = []

        def clock():
            return original_time() + (100 if elapsed else 0)

        def open_file(path, flags, *options):
            nonlocal elapsed
            descriptor = original_open(path, flags, *options)
            if path == self.target:
                acquired.append(descriptor)
                elapsed = True
            return descriptor

        with patch.object(business.time, "monotonic", side_effect=clock), \
             patch.object(business.os, "open", side_effect=open_file):
            with self.assertRaisesRegex(BackupExportError, "EXPORT_TIMEOUT"):
                self.backup()
        self.assertEqual(len(acquired), 1)
        with self.assertRaises(OSError):
            os.fstat(acquired[0])
        self.assertTrue(self.target.exists())

        elapsed = False
        connections = []
        self.target = self.root / "connection-timeout.sqlite3"

        def open_connection(path):
            nonlocal elapsed
            connection = self.connection(sqlite3.Connection)
            connections.append(connection)
            elapsed = True
            return connection

        with patch.object(business.time, "monotonic", side_effect=clock), \
             patch.object(business, "_source_connection", side_effect=open_connection):
            with self.assertRaisesRegex(BackupExportError, "EXPORT_TIMEOUT"):
                self.backup()
        self.assertEqual(len(connections), 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            connections[0].execute("SELECT 1")
        self.assertFalse(self.target.exists())

    def test_freeze_release_during_copy_aborts_and_preserves_stage(self):
        holding = self.database.write_barrier.hold()
        frozen = holding.__enter__()

        class Connection(sqlite3.Connection):
            def backup(self, target, **options):
                holding.__exit__(None, None, None)
                return super().backup(target, **options)

        try:
            with patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
                with self.assertRaisesRegex(BackupExportError, "FREEZE_NOT_HELD"):
                    backup_business(self.database, frozen, self.target)
        finally:
            holding.__exit__(None, None, None)
        self.assertTrue(self.target.is_file())

    def test_copy_io_and_fsync_failures_are_export_errors_not_source_faults(self):
        class Connection(sqlite3.Connection):
            def backup(self, target, **options):
                raise sqlite3.OperationalError("destination disk full")

        before = self.source_bytes()
        with patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
            with self.assertRaisesRegex(BackupExportError, "COPY_FAILED"):
                self.backup()
        self.assertTrue(self.target.exists())
        self.target = self.root / "fsync.sqlite3"
        with patch.object(business.os, "fsync", side_effect=OSError("device error")):
            with self.assertRaisesRegex(BackupExportError, "TARGET_IO_FAILED"):
                self.backup()
        self.assertTrue(self.target.exists())
        self.assertEqual(self.source_bytes(), before)

    def test_source_read_failure_is_not_reported_as_target_failure(self):
        class Connection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if sql == "PRAGMA quick_check":
                    raise sqlite3.DatabaseError("source read failed")
                return super().execute(sql, parameters)

        with patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
            with self.assertRaisesRegex(StorageError, "SOURCE_READ_FAILED"):
                self.backup()
        self.assertFalse(self.target.exists())

    def test_source_io_failure_crossing_deadline_keeps_storage_classification(self):
        original_time = business.time.monotonic
        for error in (sqlite3.OperationalError("source IOERR"), OSError("source read failed")):
            error.sqlite_errorcode = sqlite3.SQLITE_IOERR_READ
            expired = False

            class Connection(sqlite3.Connection):
                def execute(self, sql, parameters=()):
                    nonlocal expired
                    if sql == "PRAGMA quick_check":
                        expired = True
                        raise error
                    return super().execute(sql, parameters)

            with self.subTest(error=type(error).__name__), \
                 patch.object(business.time, "monotonic", side_effect=lambda: original_time() + (100 if expired else 0)), \
                 patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
                with self.assertRaisesRegex(StorageError, "SOURCE_READ_FAILED") as raised:
                    self.backup()
                self.assertIs(raised.exception.__cause__, error)
            self.assertFalse(self.target.exists())

    def test_unattributed_sqlite_interrupt_is_a_source_fault_even_after_deadline(self):
        original_time = business.time.monotonic
        expired = False
        error = sqlite3.OperationalError("unattributed source interruption")
        error.sqlite_errorcode = sqlite3.SQLITE_INTERRUPT

        class Connection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                nonlocal expired
                if sql == "PRAGMA quick_check":
                    expired = True
                    raise error
                return super().execute(sql, parameters)

        with patch.object(business.time, "monotonic", side_effect=lambda: original_time() + (100 if expired else 0)), \
             patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
            with self.assertRaisesRegex(StorageError, "SOURCE_READ_FAILED") as raised:
                self.backup()
        self.assertIs(raised.exception.__cause__, error)

    def test_actual_sqlite_progress_interrupt_remains_a_deadline_failure(self):
        original_time = business.time.monotonic
        expired = False
        errors = []

        class Connection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                nonlocal expired
                if sql == "PRAGMA quick_check":
                    expired = True
                    try:
                        return super().execute("WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL "
                            "SELECT x+1 FROM n WHERE x<1000000) SELECT sum(x) FROM n")
                    except sqlite3.OperationalError as error:
                        errors.append(error)
                        raise
                return super().execute(sql, parameters)

        with patch.object(business.time, "monotonic", side_effect=lambda: original_time() + (100 if expired else 0)), \
             patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
            with self.assertRaisesRegex(BackupExportError, "EXPORT_TIMEOUT"):
                self.backup()
        self.assertEqual([error.sqlite_errorcode for error in errors], [sqlite3.SQLITE_INTERRUPT])
        self.assertFalse(self.target.exists())

    def test_backup_error_crossing_deadline_does_not_hide_confirmed_source_fault(self):
        original_time = business.time.monotonic
        failed = False
        source_error = sqlite3.OperationalError("independent source IOERR")
        source_error.sqlite_errorcode = sqlite3.SQLITE_IOERR_READ

        class Connection(sqlite3.Connection):
            def backup(self, target, **options):
                nonlocal failed
                failed = True
                raise sqlite3.OperationalError("backup failed")

            def execute(self, sql, parameters=()):
                if failed and sql == "PRAGMA quick_check":
                    raise source_error
                return super().execute(sql, parameters)

        with patch.object(business.time, "monotonic", side_effect=lambda: original_time() + (100 if failed else 0)), \
             patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
            with self.assertRaisesRegex(StorageError, "SOURCE_READ_FAILED") as raised:
                self.backup()
        self.assertIs(raised.exception.__cause__, source_error)
        self.assertTrue(self.target.exists())

    def test_ambiguous_backup_error_is_not_reclassified_by_later_diagnostic_timeout(self):
        original_time = business.time.monotonic
        failed = False
        error = sqlite3.OperationalError("backup IOERR without a confirmed source fault")
        error.sqlite_errorcode = sqlite3.SQLITE_IOERR

        class Connection(sqlite3.Connection):
            def backup(self, target, **options):
                nonlocal failed
                failed = True
                raise error

        with patch.object(business.time, "monotonic", side_effect=lambda: original_time() + (100 if failed else 0)), \
             patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Connection)):
            with self.assertRaisesRegex(BackupExportError, "BACKUP_COPY_FAILED") as raised:
                self.backup()
        self.assertIs(raised.exception.__cause__, error)
        self.assertTrue(self.target.exists())

    def test_destination_close_failure_preserves_source_fault_and_attempts_every_close(self):
        original_connect, original_close = sqlite3.connect, os.close
        failed = False
        closed, descriptors, connections = [], [], []
        source_error = sqlite3.OperationalError("independently confirmed source IOERR")
        source_error.sqlite_errorcode = sqlite3.SQLITE_IOERR_READ

        class Source(sqlite3.Connection):
            def backup(self, target, **options):
                nonlocal failed
                failed = True
                raise sqlite3.OperationalError("backup failed")

            def execute(self, sql, parameters=()):
                if failed and sql == "PRAGMA quick_check":
                    raise source_error
                return super().execute(sql, parameters)

            def close(self):
                super().close()
                closed.append("source_connection")

        class Destination(sqlite3.Connection):
            def close(self):
                super().close()
                closed.append("target_connection")
                raise OSError("target close failure after actual close")

        def connect(path, *args, **kwargs):
            if "mode=rw" in str(path):
                kwargs["factory"] = Destination
            connection = original_connect(path, *args, **kwargs)
            connections.append(connection)
            return connection

        def close(descriptor):
            original_close(descriptor)
            descriptors.append(descriptor)

        with patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Source)), \
             patch.object(business.sqlite3, "connect", side_effect=connect), \
             patch.object(business.os, "close", side_effect=close):
            with self.assertRaisesRegex(StorageError, "SOURCE_READ_FAILED") as raised:
                self.backup()
        self.assertIs(raised.exception.__cause__, source_error)
        self.assertTrue(any("TARGET_CLOSE_FAILED" in note for note in raised.exception.__notes__))
        self.assertEqual(closed, ["target_connection", "source_connection"])
        self.assertEqual(len(descriptors), 2)
        for descriptor in descriptors:
            with self.assertRaises(OSError):
                os.fstat(descriptor)
        for connection in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
        self.target.rename(self.root / "failed-retained.sqlite3")

    def test_page_limit_and_target_substitution_during_copy_are_rejected(self):
        parent = self

        class TooLarge(sqlite3.Connection):
            def backup(self, target, **options):
                options["progress"](sqlite3.SQLITE_OK, 1, business.MAX_DATABASE_BYTES)

        with patch.object(business, "_source_connection", side_effect=lambda path: self.connection(TooLarge)):
            with self.assertRaisesRegex(BackupExportError, "DATABASE_LIMIT"):
                self.backup()
        self.assertTrue(self.target.exists())
        self.target = self.root / "changed.sqlite3"

        class Replaced(sqlite3.Connection):
            def backup(self, target, **options):
                os.link(parent.target, parent.root / "linked-target.sqlite3")
                return super().backup(target, **options)

        with patch.object(business, "_source_connection", side_effect=lambda path: self.connection(Replaced)):
            with self.assertRaisesRegex(BackupExportError, "TARGET_IDENTITY_CHANGED"):
                self.backup()
        self.assertTrue(self.target.exists())

    def test_invalid_timeout_and_relative_target_do_not_create_files(self):
        for timeout in (True, 0, -1, float("nan"), float("inf"), 61):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.backup(timeout_seconds=timeout)
        with self.database.write_barrier.hold() as frozen:
            with self.assertRaisesRegex(BackupExportError, "TARGET_PATH_INVALID"):
                backup_business(self.database, frozen, Path("relative.sqlite3"))
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
