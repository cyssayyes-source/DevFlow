CREATE TABLE workspaces (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 256),
    canonical_root TEXT NOT NULL UNIQUE CHECK(length(canonical_root) > 0),
    root_identity TEXT NOT NULL UNIQUE CHECK(length(root_identity) > 0),
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE sessions (
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 256),
    archived_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(id, workspace_id)
) STRICT;

CREATE TABLE runs (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'queued', 'running', 'waiting_approval', 'waiting_input', 'recovering',
        'recovery_required', 'cancelling', 'succeeded', 'failed', 'cancelled'
    )),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version BETWEEN 1 AND 9007199254740991),
    graph_thread_id TEXT NOT NULL UNIQUE CHECK(graph_thread_id = 'devflow:run:' || id),
    execution_epoch INTEGER NOT NULL DEFAULT 0 CHECK(execution_epoch BETWEEN 0 AND 9007199254740991),
    pause_status TEXT NOT NULL DEFAULT 'active' CHECK(pause_status IN ('active', 'requested', 'paused')),
    pause_generation INTEGER NOT NULL DEFAULT 0 CHECK(pause_generation BETWEEN 0 AND 9007199254740991),
    received_input_seq INTEGER NOT NULL DEFAULT 0 CHECK(received_input_seq BETWEEN 0 AND 9007199254740991),
    applied_input_seq INTEGER NOT NULL DEFAULT 0 CHECK(applied_input_seq BETWEEN 0 AND received_input_seq),
    context_revision INTEGER NOT NULL DEFAULT 0 CHECK(context_revision BETWEEN 0 AND 9007199254740991),
    last_event_seq INTEGER NOT NULL DEFAULT 0 CHECK(last_event_seq BETWEEN 0 AND 9007199254740991),
    cancel_requested_at TEXT,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(id, workspace_id),
    FOREIGN KEY(session_id, workspace_id) REFERENCES sessions(id, workspace_id),
    CHECK((status IN ('succeeded', 'failed', 'cancelled')) = (finished_at IS NOT NULL))
) STRICT;

CREATE UNIQUE INDEX one_nonterminal_run_per_session ON runs(session_id)
WHERE status NOT IN ('succeeded', 'failed', 'cancelled');

CREATE TRIGGER immutable_run_identity BEFORE UPDATE OF id, session_id, workspace_id, graph_thread_id ON runs
WHEN NEW.id <> OLD.id OR NEW.session_id <> OLD.session_id
    OR NEW.workspace_id <> OLD.workspace_id OR NEW.graph_thread_id <> OLD.graph_thread_id
BEGIN
    SELECT RAISE(ABORT, 'Run identity is immutable');
END;

CREATE TRIGGER irreversible_terminal_run BEFORE UPDATE OF status ON runs
WHEN OLD.status IN ('succeeded', 'failed', 'cancelled') AND NEW.status <> OLD.status
BEGIN
    SELECT RAISE(ABORT, 'Run terminal status is irreversible');
END;

CREATE TRIGGER monotonic_run_counters BEFORE UPDATE ON runs
WHEN NEW.version < OLD.version OR NEW.execution_epoch < OLD.execution_epoch
    OR NEW.pause_generation < OLD.pause_generation OR NEW.received_input_seq < OLD.received_input_seq
    OR NEW.applied_input_seq < OLD.applied_input_seq OR NEW.context_revision < OLD.context_revision
    OR NEW.last_event_seq < OLD.last_event_seq
BEGIN
    SELECT RAISE(ABORT, 'Run counters cannot decrease');
END;

CREATE TABLE workspace_claims (
    workspace_id TEXT PRIMARY KEY NOT NULL REFERENCES workspaces(id),
    run_id TEXT NOT NULL UNIQUE,
    acquired_at TEXT NOT NULL,
    FOREIGN KEY(run_id, workspace_id) REFERENCES runs(id, workspace_id)
) STRICT;

CREATE TABLE run_events (
    run_id TEXT NOT NULL REFERENCES runs(id),
    seq INTEGER NOT NULL CHECK(seq BETWEEN 1 AND 9007199254740991),
    type TEXT NOT NULL,
    schema_version INTEGER NOT NULL CHECK(schema_version = 2),
    run_version INTEGER NOT NULL CHECK(run_version BETWEEN 1 AND 9007199254740991),
    occurred_at TEXT NOT NULL,
    payload TEXT NOT NULL CHECK(json_valid(payload)),
    PRIMARY KEY(run_id, seq)
) STRICT;

CREATE TABLE command_receipts (
    scope TEXT NOT NULL CHECK(length(scope) BETWEEN 1 AND 512),
    idempotency_key TEXT NOT NULL CHECK(length(idempotency_key) BETWEEN 1 AND 128),
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64 AND request_hash NOT GLOB '*[^0-9a-f]*'),
    response_status INTEGER NOT NULL CHECK(response_status BETWEEN 100 AND 599),
    response_body TEXT NOT NULL CHECK(json_valid(response_body)),
    created_at TEXT NOT NULL,
    PRIMARY KEY(scope, idempotency_key)
) STRICT;
