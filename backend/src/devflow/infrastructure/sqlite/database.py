"""Short explicit SQLite transactions and checksum-verified migrations."""

import asyncio
import hashlib
from importlib.resources import files
import re
import sqlite3
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from threading import get_ident
from typing import Any, ContextManager, cast
from uuid import uuid4
from weakref import WeakSet

from contracts.accounting_events_v1 import validate_accounting_append
from contracts.modules_v2 import validate_module_request
from contracts.validation import loads
from devflow.application.common.ports import CommandReceipt
from devflow.application.common.serialization import canonical_json, request_digest as request_digest
from devflow.infrastructure.write_barrier import WriteBarrier, storage_write_barrier
from devflow.infrastructure.sqlite.writers import local_sqlite_writers
from devflow.application.common.errors import IdempotencyConflict, MigrationError, StorageError


_MIGRATION_TABLE_SQL = """CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL
            ) STRICT"""


@dataclass
class _ConnectionSession:
    thread_id: int = field(default_factory=get_ident)
    connection: sqlite3.Connection | None = None
    closed: bool = False

    def available(self) -> bool:
        return not self.closed and self.thread_id == get_ident()


# Compatibility for runtime adapters that still import the former private name.
_canonical_json = canonical_json


def _statements(script: str) -> Iterator[str]:
    pending = ""
    for character in script:
        pending += character
        if character == ";" and sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        yield pending


def _migration_authorizer(action: int, arg1: str | None, arg2: str | None,
                          database: str | None, trigger: str | None) -> int:
    # Modern SQLite runs this read-only check internally during ALTER TABLE.
    if action == sqlite3.SQLITE_PRAGMA and arg1 == "quick_check":
        return sqlite3.SQLITE_OK
    # SQLite 3.45's FTS5 constructor reads the main database change counter.
    if (action == sqlite3.SQLITE_PRAGMA and arg1 == "data_version"
            and arg2 is None and database == "main" and trigger is None):
        return sqlite3.SQLITE_OK
    if action in {sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT,
                  sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA}:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _validate_migration_history(
    connection: sqlite3.Connection, migrations: Sequence[tuple[int, str, str, str]],
) -> int:
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    version: int = connection.execute("PRAGMA user_version").fetchone()[0]
    if "schema_migrations" not in tables:
        if tables or version:
            raise MigrationError("Refusing an unversioned or foreign database")
        return 0
    applied = list(connection.execute("SELECT version, name, checksum FROM schema_migrations ORDER BY version"))
    if version != len(applied) or version > len(migrations):
        raise MigrationError("Database version is inconsistent or newer than this application")
    for row, expected in zip(applied, migrations):
        if tuple(row) != expected[:3]:
            raise MigrationError("Migration history or checksum does not match")
    return version


class SqliteDatabase:
    def __init__(
        self, path: Path, *, migrations_dir: Path | None = None,
        busy_timeout_ms: int = 5000,
    ) -> None:
        if type(busy_timeout_ms) is not int or not 0 <= busy_timeout_ms <= 30000:
            raise ValueError("busy_timeout_ms must be between 0 and 30000")
        self.path = Path(path).absolute()
        self.migrations_dir = migrations_dir or Path(str(files("backend.migrations")))
        self.busy_timeout_ms = busy_timeout_ms
        self.write_barrier = storage_write_barrier(self.path)
        self._read_session: ContextVar[_ConnectionSession | None] = ContextVar("sqlite_read_session", default=None)
        self._write_session: ContextVar[_ConnectionSession | None] = ContextVar("sqlite_write_session", default=None)

    def _connect(self, *, readonly: bool = False) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path.as_uri() + "?mode=ro" if readonly else str(self.path),
            uri=readonly, timeout=self.busy_timeout_ms / 1000, isolation_level=None,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute(f"PRAGMA busy_timeout = {self.busy_timeout_ms}")
            return connection
        except BaseException:
            connection.close()
            raise

    def _migrations(self) -> list[tuple[int, str, str, str]]:
        migrations: list[tuple[int, str, str, str]] = []
        for path in sorted(self.migrations_dir.glob("*.sql")):
            match = re.fullmatch(r"([0-9]{4})_([a-z0-9_]+)\.sql", path.name)
            if match is None:
                raise MigrationError(f"Invalid migration filename: {path.name}")
            raw = path.read_bytes()
            migrations.append((int(match[1]), path.name, hashlib.sha256(raw).hexdigest(), raw.decode("utf-8")))
        if not migrations or [m[0] for m in migrations] != list(range(1, len(migrations) + 1)):
            raise MigrationError("Migrations must be nonempty, unique and contiguous from version 1")
        return migrations

    def inspect_migration_history(self, connection: sqlite3.Connection) -> tuple[tuple[int, str, str], ...]:
        """Inspect an already read-only connection without migrating or changing WAL.

        Backup callers open their standalone package in mode=ro and keep its file
        identity checked. This method deliberately requires the current schema;
        historical migration support does not imply backup compatibility.
        """
        migrations = self._migrations()
        version = _validate_migration_history(connection, migrations)
        if version != len(migrations):
            raise MigrationError("Backup schema requires an explicit supported version")
        # Rebuild only trusted bundled DDL in memory. History rows cannot attest
        # that a copied database still has its required constraints and triggers.
        expected = sqlite3.connect(":memory:", isolation_level=None)
        try:
            expected.execute("BEGIN")
            expected.execute(_MIGRATION_TABLE_SQL)
            expected.set_authorizer(_migration_authorizer)
            for _, _, _, script in migrations:
                for statement in _statements(script):
                    expected.execute(statement)
            query = "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
            if [tuple(row) for row in connection.execute(query)] != list(expected.execute(query)):
                raise MigrationError("Backup database structure differs from supported migrations")
        finally:
            expected.close()
        return tuple(item[:3] for item in migrations)

    def initialize(self) -> int:
        """Apply all pending migrations atomically; never downgrade or repair history."""
        with self.write_barrier.writer():
            return self._initialize()

    def _initialize(self) -> int:
        migrations = self._migrations()
        connection = self._connect()
        try:
            # WAL changes persist outside transactions, so reject incompatible files first.
            connection.execute("BEGIN")
            _validate_migration_history(connection, migrations)
            connection.rollback()
            mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if mode != "wal":
                raise StorageError("Business database requires WAL mode")
            connection.execute("BEGIN IMMEDIATE")
            version = _validate_migration_history(connection, migrations)
            connection.execute(_MIGRATION_TABLE_SQL)
            for number, name, checksum, script in migrations[version:]:
                connection.set_authorizer(_migration_authorizer)
                try:
                    for statement in _statements(script):
                        connection.execute(statement)
                finally:
                    connection.set_authorizer(None)
                connection.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)", (number, name, checksum))
            connection.execute(f"PRAGMA user_version = {len(migrations)}")
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise MigrationError("Migration violated foreign-key constraints")
            connection.commit()
            return len(migrations)
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def transaction(self) -> "SqliteUnitOfWork":
        session = self._write_session.get()
        if session is None or not session.available():
            return SqliteUnitOfWork(self._connect, self.write_barrier)

        def connect() -> sqlite3.Connection:
            if not session.available():
                return self._connect()
            connection, session.connection = session.connection, None
            return self._connect() if connection is None else connection

        def release(connection: sqlite3.Connection, reusable: bool) -> None:
            if (reusable and session.available() and session.connection is None
                    and not connection.in_transaction):
                session.connection = connection
            else:
                connection.close()

        return SqliteUnitOfWork(connect, self.write_barrier, release=release)

    @contextmanager
    def write_session(self) -> Iterator[None]:
        """Reuse one idle connection within a thread-bound, lease-owned scope.

        Transactions still commit or roll back independently. Failed connections
        are discarded. An owning task may await between transactions, never
        inside one; borrowed connections return only after cursors are gone.
        Copied contexts on another thread or after scope exit cannot reuse it.
        """
        current = self._write_session.get()
        if current is not None and current.available():
            yield
            return
        session = _ConnectionSession()
        token = self._write_session.set(session)
        try:
            yield
        finally:
            self._write_session.reset(token)
            session.closed = True
            connection, session.connection = session.connection, None
            if connection is not None:
                connection.close()

    @asynccontextmanager
    async def async_transaction(self) -> AsyncIterator["SqliteUnitOfWork"]:
        """Acquire cooperatively; the body remains synchronous on its original thread.

        An actual local writer may finish without turning its work into a busy
        fault. Unknown contention retains the configured busy bound. Only BEGIN
        is retried; no statement or transaction body is ever replayed.
        """
        tx = self.transaction()
        tx._open()
        try:
            loop = asyncio.get_running_loop()
            busy_seconds = self.busy_timeout_ms / 1000
            expires = loop.time() + busy_seconds
            while True:
                try:
                    tx._begin(nonblocking=True)
                    break
                except sqlite3.OperationalError as error:
                    if getattr(error, "sqlite_errorcode", 0) & 0xFF != sqlite3.SQLITE_BUSY:
                        raise
                    now = loop.time()
                    local = tx._writers.active_elsewhere()
                    if local:
                        expires = now + busy_seconds
                    elif now >= expires:
                        raise
                    await asyncio.sleep(0.01 if local else min(0.01, expires - now))
            yield tx
        finally:
            tx.__exit__(None, None, None)

    @contextmanager
    def read_session(self) -> Iterator[None]:
        """Reuse one idle read connection within a thread-bound, lease-owned scope.

        Only read_one participates; snapshots and writes retain their ownership.
        Every query still opens a fresh transaction and returns materialized data.
        No connection or cursor escapes the session's query API.
        """
        current = self._read_session.get()
        if current is not None and current.available():
            yield
            return
        session = _ConnectionSession()
        token = self._read_session.set(session)
        try:
            yield
        finally:
            self._read_session.reset(token)
            session.closed = True
            connection, session.connection = session.connection, None
            if connection is not None:
                connection.close()

    def read_one(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Row | None:
        """Read one committed row, closing the cursor and transaction before reuse."""
        session = self._read_session.get()
        if session is not None and not session.available():
            session = None
        connection = None
        if session is not None:
            connection, session.connection = session.connection, None
        if connection is None:
            connection = self._connect(readonly=True)
        try:
            try:
                connection.execute("PRAGMA query_only = ON")
                connection.execute("BEGIN")
                cursor = connection.execute(sql, parameters)
                try:
                    row = cast(sqlite3.Row | None, cursor.fetchone())
                finally:
                    cursor.close()
            finally:
                connection.rollback()
        except BaseException:
            connection.close()
            raise
        if session is not None and session.available() and session.connection is None:
            session.connection = connection
        else:
            connection.close()
        return row

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        """One read-only transaction for a consistent projection and event cursor."""
        connection = self._connect(readonly=True)
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")
            yield connection
        finally:
            try:
                connection.rollback()
            finally:
                connection.close()


class _UnitOfWorkCursor(sqlite3.Cursor):
    """Keep lazy SQLite stepping failures inside the owning transaction's guard."""

    def __init__(self, connection: sqlite3.Connection, unit_of_work: "SqliteUnitOfWork") -> None:
        super().__init__(connection)
        self._unit_of_work = unit_of_work

    def execute(self, sql: str, parameters: Any = ()) -> "_UnitOfWorkCursor":
        with self._unit_of_work._operation():
            super().execute(sql, parameters)
            # Only plain SELECT preserves reuse. Conservatively invalidate for
            # control/DDL and writes with pending RETURNING rows; total_changes
            # misses rollback and may not advance until those rows are consumed.
            words = sql.split(None, 1)
            if not words or words[0].upper() != "SELECT":
                self._unit_of_work._statement_revision += 1
            return self

    def fetchone(self) -> Any:
        with self._unit_of_work._operation():
            return super().fetchone()

    def fetchmany(self, size: int | None = None) -> list[Any]:
        with self._unit_of_work._operation():
            if size is None:
                return super().fetchmany()
            return super().fetchmany(size)

    def fetchall(self) -> list[Any]:
        with self._unit_of_work._operation():
            return super().fetchall()

    def __next__(self) -> Any:
        with self._unit_of_work._operation():
            try:
                return super().__next__()
            except StopIteration:
                pass
        # Normal iterator exhaustion must not mark a successful transaction failed.
        raise StopIteration


class SqliteUnitOfWork:
    """A connection belongs to one synchronous use case; no external await inside."""

    def __init__(self, connect: Callable[[], sqlite3.Connection], barrier: WriteBarrier, *,
                 release: Callable[[sqlite3.Connection, bool], None] | None = None) -> None:
        self._connect, self._barrier = connect, barrier
        self._release = release
        self._cursors: WeakSet[sqlite3.Cursor] = WeakSet()
        self._writers = local_sqlite_writers(barrier)
        self._raw_connection: sqlite3.Connection | None = None
        self._write_scope: ContextManager[None] | None = None
        self._entered = False
        self.transaction_id = uuid4().hex
        self._active = False
        self._failed = False
        self._statement_revision = 0

    def validation_revision(self) -> tuple[int, int, int]:
        """Identity of SQL facts within this active synchronous transaction."""
        with self._operation():
            return (self._statement_revision, self._connection.total_changes,
                    self._connection.execute("PRAGMA schema_version").fetchone()[0])

    @property
    def _connection(self) -> sqlite3.Connection:
        if self._raw_connection is None:
            raise StorageError("Unit of work has no open connection")
        return self._raw_connection

    def __enter__(self) -> "SqliteUnitOfWork":
        self._open()
        try:
            self._begin()
            return self
        except BaseException:
            self._close()
            raise

    def _open(self) -> None:
        if self._entered:
            raise StorageError("Unit of work cannot be entered twice")
        self._entered = True
        scope = self._barrier.writer()
        scope.__enter__()
        self._write_scope = scope
        try:
            self._raw_connection = self._connect()
        except BaseException:
            self._close()
            raise

    def _begin(self, *, nonblocking: bool = False) -> None:
        timeout = self._connection.execute("PRAGMA busy_timeout").fetchone()[0] if nonblocking else None
        if nonblocking:
            self._connection.execute("PRAGMA busy_timeout = 0")
        try:
            self._connection.execute("BEGIN IMMEDIATE")
        finally:
            if timeout is not None:
                self._connection.execute(f"PRAGMA busy_timeout = {timeout}")
        self._active = True
        self._writers.acquired(self.transaction_id)

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        try:
            self.rollback()
        finally:
            self._close()

    def _close(self) -> None:
        if self._raw_connection is not None:
            if self._release is None:
                self._raw_connection.close()
            else:
                self._release(self._raw_connection, not self._failed and not self._active and not self._cursors)
                self._raw_connection = None
        self._writers.released(self.transaction_id)
        if self._write_scope is not None:
            self._write_scope.__exit__(None, None, None)
            self._write_scope = None

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor:
        """Internal repository access, never exposed to graphs or clients."""
        with self._operation():
            cursor = self._connection.cursor(factory=lambda connection: _UnitOfWorkCursor(connection, self))
            if self._release is not None:
                self._cursors.add(cursor)
            return cursor.execute(sql, parameters)

    @contextmanager
    def operation(self) -> Iterator[None]:
        """Invalidate this transaction if a compound write fails."""
        if not self._active or self._failed:
            raise StorageError("Unit of work is not writable")
        try:
            yield
        except BaseException:
            self._failed = True
            raise

    _operation = operation

    def commit(self) -> None:
        if not self._active or self._failed:
            raise StorageError("Unit of work is inactive or failed")
        try:
            self._connection.commit()
            self._active = False
            self._writers.released(self.transaction_id)
        except BaseException:
            self._failed = True
            raise

    def rollback(self) -> None:
        if self._active:
            try:
                self._connection.rollback()
                self._active = False
                self._writers.released(self.transaction_id)
            except BaseException:
                self._failed = True
                raise

    def append_events(self, request: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._append_events(request)
        except BaseException:
            self._failed = True
            raise

    def _append_events(self, request: dict[str, Any]) -> dict[str, Any]:
        validate_module_request("storage.append_events", request)
        return self._stage_events(request)

    def append_accounting_events(self, request: dict[str, Any]) -> dict[str, Any]:
        """Explicit new envelope; old append_events never accepts these events."""
        try:
            validate_accounting_append(request)
            return self._stage_events(request)
        except BaseException:
            self._failed = True
            raise

    def _stage_events(self, request: dict[str, Any]) -> dict[str, Any]:
        if request["transaction_id"] != self.transaction_id:
            raise StorageError("Event append belongs to another transaction")
        row = self.execute("SELECT version, last_event_seq FROM runs WHERE id = ?", (request["run_id"],)).fetchone()
        events = request["events"]
        if row is None or row["version"] not in {request["expected_run_version"], request["expected_run_version"] + 1}:
            raise StorageError("Event append has a stale Run version")
        if events[0]["seq"] != row["last_event_seq"] + 1 or events[0]["run_version"] != row["version"]:
            raise StorageError("Event append does not continue the current Run cursor/version")
        for event in events:
            self.execute(
                "INSERT INTO run_events VALUES (?, ?, ?, ?, ?, ?, ?)",
                (event["run_id"], event["seq"], event["type"], event["schema_version"],
                 event["run_version"], event["occurred_at"], _canonical_json(event["payload"])),
            )
        self.execute("UPDATE runs SET last_event_seq = ? WHERE id = ?", (events[-1]["seq"], request["run_id"]))
        return {"status": "staged", "transaction_id": self.transaction_id, "run_id": request["run_id"],
                "first_seq": events[0]["seq"], "last_seq": events[-1]["seq"], "run_version": row["version"]}

    def find_receipt(self, scope: str, idempotency_key: str, request: Any) -> CommandReceipt | None:
        try:
            return self._find_receipt(scope, idempotency_key, request)
        except BaseException:
            self._failed = True
            raise

    def _find_receipt(self, scope: str, idempotency_key: str, request: Any) -> CommandReceipt | None:
        digest = request_digest(request)
        row = self.execute("SELECT * FROM command_receipts WHERE scope = ? AND idempotency_key = ?", (scope, idempotency_key)).fetchone()
        if row is None:
            return None
        if row["request_hash"] != digest:
            self._failed = True
            raise IdempotencyConflict("Idempotency key is already bound to a different request")
        return CommandReceipt(row["scope"], row["idempotency_key"], row["request_hash"], row["response_status"], loads(row["response_body"]), row["created_at"])

    def store_receipt(
        self, scope: str, idempotency_key: str, request: Any,
        response_status: int, response_body: Any, created_at: str,
    ) -> CommandReceipt:
        try:
            return self._store_receipt(scope, idempotency_key, request, response_status, response_body, created_at)
        except BaseException:
            self._failed = True
            raise

    def _store_receipt(
        self, scope: str, idempotency_key: str, request: Any,
        response_status: int, response_body: Any, created_at: str,
    ) -> CommandReceipt:
        existing = self.find_receipt(scope, idempotency_key, request)
        if existing is not None:
            return existing
        body = _canonical_json(response_body)
        receipt = CommandReceipt(scope, idempotency_key, request_digest(request), response_status, loads(body), created_at)
        self.execute("INSERT INTO command_receipts VALUES (?, ?, ?, ?, ?, ?)",
                     (scope, idempotency_key, receipt.request_hash, response_status, body, created_at))
        return receipt
