CREATE TABLE active_time_runs (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES budget_accounts(run_id),
    mode TEXT NOT NULL CHECK(mode='monotonic.v1'),
    limit_ns INTEGER NOT NULL CHECK(limit_ns > 0),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version BETWEEN 1 AND 9007199254740991),
    total_ns INTEGER NOT NULL DEFAULT 0 CHECK(total_ns >= 0)
) STRICT;

CREATE TABLE active_time_intervals (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES active_time_runs(run_id),
    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 1 AND 9007199254740991),
    graph_thread_id TEXT NOT NULL,
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch BETWEEN 1 AND 9007199254740991),
    worker_id TEXT NOT NULL,
    graph_version TEXT NOT NULL,
    state_schema_version INTEGER NOT NULL CHECK(state_schema_version > 0),
    owner_token TEXT NOT NULL,
    origin_ns INTEGER NOT NULL CHECK(origin_ns >= 0),
    high_water_ns INTEGER NOT NULL CHECK(high_water_ns >= origin_ns),
    status TEXT NOT NULL CHECK(status IN ('open','closed')),
    close_reason TEXT CHECK(close_reason IN ('pause','human','terminal')),
    close_evidence TEXT CHECK(close_evidence IS NULL OR
        (json_valid(close_evidence) AND length(CAST(close_evidence AS BLOB)) BETWEEN 2 AND 65536)),
    UNIQUE(run_id,ordinal),
    CHECK((status='open' AND close_reason IS NULL AND close_evidence IS NULL)
        OR (status='closed' AND close_reason IS NOT NULL AND close_evidence IS NOT NULL))
) STRICT;
CREATE UNIQUE INDEX one_open_active_interval ON active_time_intervals(run_id) WHERE status='open';

CREATE TRIGGER active_time_enrollment BEFORE INSERT ON active_time_runs
WHEN NEW.total_ns<>0 OR NEW.version<>1 OR NOT EXISTS (
    SELECT 1 FROM runs r JOIN run_configurations c ON c.run_id=r.id
    JOIN workspace_claims w ON w.run_id=r.id AND w.workspace_id=r.workspace_id
    JOIN budget_accounts b ON b.run_id=r.id
    WHERE r.id=NEW.run_id AND json_extract(c.budget_limits,'$.max_active_seconds')=NEW.limit_ns/1000000000
      AND NEW.limit_ns%1000000000=0 AND r.status='running'
      AND b.model_attempts=0 AND b.consumed_tokens=0 AND b.reserved_tokens=0
      AND b.active_seconds=0 AND b.reserved_seconds=0)
BEGIN SELECT RAISE(ABORT,'Active time requires a zero-budget claimed identity'); END;

CREATE TRIGGER immutable_active_time_mode BEFORE UPDATE OF
    run_id,mode,limit_ns ON active_time_runs
BEGIN SELECT RAISE(ABORT,'Active time mode and limit are immutable'); END;
CREATE TRIGGER retained_active_time_run BEFORE DELETE ON active_time_runs
BEGIN SELECT RAISE(ABORT,'Active time history is retained'); END;
CREATE TRIGGER monotonic_active_time_total BEFORE UPDATE OF total_ns,version ON active_time_runs
WHEN NEW.total_ns<OLD.total_ns OR NEW.version<>OLD.version+1
    OR NEW.total_ns<>(SELECT COALESCE(sum(high_water_ns-origin_ns),0) FROM active_time_intervals WHERE run_id=NEW.run_id)
BEGIN SELECT RAISE(ABORT,'Active time total must match original intervals'); END;

CREATE TRIGGER active_time_interval_binding BEFORE INSERT ON active_time_intervals
WHEN NEW.status<>'open' OR NEW.high_water_ns<>NEW.origin_ns
    OR NEW.ordinal<>(SELECT COALESCE(max(ordinal),0)+1 FROM active_time_intervals WHERE run_id=NEW.run_id)
    OR NOT EXISTS (SELECT 1 FROM active_time_runs a JOIN runs r ON r.id=a.run_id
        JOIN run_configurations c ON c.run_id=r.id
        JOIN workspace_claims w ON w.run_id=r.id AND w.workspace_id=r.workspace_id
        WHERE a.run_id=NEW.run_id AND r.worker_id=NEW.worker_id AND r.execution_epoch=NEW.execution_epoch
          AND r.graph_thread_id=NEW.graph_thread_id AND c.graph_version=NEW.graph_version
          AND c.state_schema_version=NEW.state_schema_version)
BEGIN SELECT RAISE(ABORT,'Active interval requires the original claimed identity'); END;
CREATE TRIGGER immutable_active_interval_origin BEFORE UPDATE OF id,run_id,ordinal,owner_token,origin_ns,
    graph_thread_id,execution_epoch,worker_id,graph_version,state_schema_version ON active_time_intervals
BEGIN SELECT RAISE(ABORT,'Active interval origin is immutable'); END;
CREATE TRIGGER final_active_interval BEFORE UPDATE ON active_time_intervals WHEN OLD.status='closed'
BEGIN SELECT RAISE(ABORT,'Closed active interval is immutable'); END;
CREATE TRIGGER monotonic_active_interval BEFORE UPDATE OF high_water_ns ON active_time_intervals
WHEN NEW.high_water_ns<OLD.high_water_ns
BEGIN SELECT RAISE(ABORT,'Active interval high water cannot decrease'); END;
CREATE TRIGGER retained_active_interval BEFORE DELETE ON active_time_intervals
BEGIN SELECT RAISE(ABORT,'Active interval history is retained'); END;

CREATE TRIGGER active_interval_opened AFTER INSERT ON active_time_intervals
BEGIN
    UPDATE active_time_runs SET version=version+1 WHERE run_id=NEW.run_id;
END;
CREATE TRIGGER active_interval_checkpoint AFTER UPDATE ON active_time_intervals
BEGIN
    UPDATE active_time_runs SET total_ns=total_ns+(NEW.high_water_ns-OLD.high_water_ns),
        version=version+1 WHERE run_id=NEW.run_id;
END;
CREATE TRIGGER active_time_seconds_projection AFTER UPDATE OF total_ns,version ON active_time_runs
BEGIN
    UPDATE budget_accounts SET active_seconds=CAST(NEW.total_ns AS REAL)/1000000000,
        version=version+1 WHERE run_id=NEW.run_id;
END;
CREATE TRIGGER active_time_reject_legacy_seconds BEFORE UPDATE OF active_seconds ON budget_accounts
WHEN EXISTS(SELECT 1 FROM active_time_runs a WHERE a.run_id=NEW.run_id
    AND NEW.active_seconds<>CAST(a.total_ns AS REAL)/1000000000)
BEGIN SELECT RAISE(ABORT,'Managed active time cannot mix legacy charges'); END;
