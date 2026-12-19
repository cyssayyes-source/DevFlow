# A0 SQLite Foundation

Public construction: `SqliteDatabase(path: Path, *, migrations_dir: Path | None = None,
busy_timeout_ms: int = 5000)`. The data directory must already exist and be owned
by the application. `initialize() -> int` validates exact migration checksums
and applies pending migrations in one transaction. `transaction()` returns an
explicit-commit `SqliteUnitOfWork`; leaving its context without `commit()` rolls
back. `snapshot()` returns a read-only connection inside one read transaction.

目录和执行入口启动时，`read_session()` 为连续的 `read_one()` 查询复用空闲连接。
每次查询都开启新事务，发布时在写事务内复查工件。迁移授权允许 SQLite 3.45 打开
FTS5 表时读取 `PRAGMA main.data_version`，仍拒绝赋值。

停机时，取消仓储扫描全部非终态 Run，包括等待审批和等待回答的任务。
它与图仓储共用 `UNRETIRED_GRAPH_SEGMENTS` 查询，核对未知图段的终止凭证。
只有匹配原执行身份和终态结果的凭证才能解除阻塞，原图段状态及重放限制保持不变。

`SqliteUnitOfWork.append_events(request)` accepts the frozen module v2
`storage.append_events` request, including `transaction_id` obtained from the
current UoW. Its `staged` result is not a publication acknowledgement. SSE may
read only after commit. `find_receipt(scope, key, request)` returns a saved
`CommandReceipt` or `None`; different request content raises
`IdempotencyConflict`. `store_receipt(...)` returns the existing receipt on
repetition and otherwise stages a receipt in the same transaction. Include the
command name, resource identity, version preconditions, and complete body in the
hashed request. JSON object key order is canonicalized; values are not coerced.

`append_accounting_events(request)` is the separate `accounting-events.v1`
entry point. It accepts only `accounting.updated` with event schema 3 and a
`run-accounting.v1` payload. The transaction ID, expected Run version and
continuous cursor have the same staging/commit semantics as the legacy method;
both use the same Run sequence. Migration 0038 preserves original event rows,
rowids and payload bytes, and permits new events only against the original
loop-only configuration hash and maximum. Legacy `append_events` still rejects
the new envelope. This does not enable a public observation protocol or SSE
consumer for new-mode Runs; those must explicitly negotiate the new events.

The initial schema is an A0 concurrency foundation, not complete production Run
creation or finalization. Trusted low-level fixtures insert the minimal rows.
Real workspace identity and overlap inspection belong to C's workspace adapter;
SQLite uniqueness only enforces already verified identity keys. This module does
not acquire process locks, execute tools, manage checkpoints, or release claims
on timeout. Application use cases still own authorization, state transitions,
full configuration, terminal result messages, and all stop evidence.

No connection or transaction is shared between threads. WAL and FULL synchronous
mode are required. Busy waiting is bounded and does not retry external actions.
The default migration directory is the bundled `backend.migrations` resource;
`migrations_dir` can explicitly select an alternate verified migration set.

Validated on Windows with Python 3.13.9 and SQLite 3.51.0: 15 tests passed via
`PYTHONPATH=backend/src python -m unittest discover -s tests/storage -p test_sqlite.py -v`.
The competition tests use separate actual connections and barriers, including
Session creation, workspace claim acquisition, duplicate command delivery, and
read-snapshot consistency while another connection commits. Migration tests
cover SQL failure, attempts to commit outside the migration transaction, changed
checksums, future versions and foreign databases. These are A0 storage facts,
not end-to-end tool or Agent execution evidence.
