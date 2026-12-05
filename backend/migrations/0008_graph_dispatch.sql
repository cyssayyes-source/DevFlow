ALTER TABLE runs ADD COLUMN worker_id TEXT;
ALTER TABLE runs ADD COLUMN lease_expires_at TEXT;
ALTER TABLE runs ADD COLUMN pause_requested_at TEXT;
ALTER TABLE runs ADD COLUMN paused_at TEXT;
ALTER TABLE runs ADD COLUMN stop_reason TEXT;
ALTER TABLE runs ADD COLUMN blocking_approval_id TEXT;
ALTER TABLE runs ADD COLUMN blocking_question_id TEXT;

CREATE TRIGGER one_run_wait_slot BEFORE UPDATE ON runs
WHEN NEW.blocking_approval_id IS NOT NULL AND NEW.blocking_question_id IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'Run can hold only one wait slot');
END;

CREATE TABLE graph_segments (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch BETWEEN 1 AND 9007199254740991),
    worker_id TEXT NOT NULL,
    operation TEXT NOT NULL CHECK(operation IN ('start', 'advance', 'resume', 'apply_inputs')),
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    request TEXT NOT NULL CHECK(json_valid(request)),
    status TEXT NOT NULL CHECK(status IN ('reserved', 'settled', 'unknown')),
    position TEXT CHECK(position IS NULL OR json_valid(position)),
    drain TEXT CHECK(drain IS NULL OR json_valid(drain)),
    error_code TEXT,
    reserved_at TEXT NOT NULL,
    finished_at TEXT,
    CHECK((status = 'reserved') = (finished_at IS NULL)),
    CHECK(status <> 'settled' OR (position IS NOT NULL AND drain IS NOT NULL))
) STRICT;

CREATE UNIQUE INDEX one_unsettled_graph_segment ON graph_segments(run_id)
WHERE status IN ('reserved', 'unknown');

CREATE TRIGGER immutable_graph_segment_binding BEFORE UPDATE ON graph_segments
WHEN NEW.id <> OLD.id OR NEW.run_id <> OLD.run_id OR NEW.execution_epoch <> OLD.execution_epoch
    OR NEW.worker_id <> OLD.worker_id OR NEW.operation <> OLD.operation
    OR NEW.request_hash <> OLD.request_hash OR NEW.request <> OLD.request
    OR NEW.reserved_at <> OLD.reserved_at OR OLD.status = 'settled'
BEGIN
    SELECT RAISE(ABORT, 'Graph segment identity or settled evidence is immutable');
END;

CREATE TRIGGER retained_graph_segment BEFORE DELETE ON graph_segments
BEGIN
    SELECT RAISE(ABORT, 'Graph segment evidence is retained');
END;
