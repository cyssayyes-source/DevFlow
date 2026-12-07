-- Retain parent keys, rowids and all dependent ledgers with foreign keys enabled.
-- DROP/re-add uses SQLite 3.35 syntax, not the newer ALTER COLUMN extension.
CREATE TEMP TABLE run_limit_upgrade_config AS
    SELECT run_id,budget_limits,deadline_at FROM run_configurations;
CREATE TEMP TABLE run_limit_upgrade_active AS
    SELECT run_id,limit_ns,version,total_ns FROM active_time_runs;

DROP TRIGGER immutable_run_configuration;
DROP TRIGGER active_time_enrollment;
DROP TRIGGER immutable_active_time_mode;
DROP TRIGGER monotonic_active_time_total;
DROP TRIGGER active_interval_opened;
DROP TRIGGER active_interval_checkpoint;
DROP TRIGGER active_time_seconds_projection;
DROP TRIGGER active_time_reject_legacy_seconds;

ALTER TABLE run_configurations DROP COLUMN deadline_at;
ALTER TABLE run_configurations DROP COLUMN budget_limits;
ALTER TABLE run_configurations ADD COLUMN budget_limits TEXT CHECK(budget_limits IS NULL OR json_valid(budget_limits));
ALTER TABLE run_configurations ADD COLUMN deadline_at TEXT;
UPDATE run_configurations SET
    budget_limits=(SELECT budget_limits FROM run_limit_upgrade_config original WHERE original.run_id=run_configurations.run_id),
    deadline_at=(SELECT deadline_at FROM run_limit_upgrade_config original WHERE original.run_id=run_configurations.run_id);

ALTER TABLE active_time_runs DROP COLUMN total_ns;
ALTER TABLE active_time_runs DROP COLUMN version;
ALTER TABLE active_time_runs DROP COLUMN limit_ns;
ALTER TABLE active_time_runs ADD COLUMN limit_ns INTEGER CHECK(limit_ns IS NULL OR limit_ns>0);
ALTER TABLE active_time_runs ADD COLUMN version INTEGER NOT NULL DEFAULT 1 CHECK(version BETWEEN 1 AND 9007199254740991);
ALTER TABLE active_time_runs ADD COLUMN total_ns INTEGER NOT NULL DEFAULT 0 CHECK(total_ns>=0);
UPDATE active_time_runs SET
    limit_ns=(SELECT limit_ns FROM run_limit_upgrade_active original WHERE original.run_id=active_time_runs.run_id),
    version=(SELECT version FROM run_limit_upgrade_active original WHERE original.run_id=active_time_runs.run_id),
    total_ns=(SELECT total_ns FROM run_limit_upgrade_active original WHERE original.run_id=active_time_runs.run_id);

CREATE TRIGGER immutable_run_configuration BEFORE UPDATE ON run_configurations
BEGIN SELECT RAISE(ABORT,'Run configuration is immutable'); END;

CREATE TRIGGER run_configuration_limits BEFORE INSERT ON run_configurations
WHEN NOT (
    (NEW.budget_limits IS NOT NULL AND NEW.deadline_at IS NOT NULL
        AND json_extract(NEW.config_snapshot,'$.schema_version') IS NOT 2
        AND json_type(NEW.config_snapshot,'$.execution_limits') IS NULL)
    OR (NEW.budget_limits IS NULL AND NEW.deadline_at IS NULL
        AND json_type(NEW.config_snapshot,'$.schema_version') IS 'integer'
        AND json_extract(NEW.config_snapshot,'$.schema_version') IS 2
        AND json_type(NEW.config_snapshot,'$.budget') IS NULL
        AND json_type(NEW.config_snapshot,'$.deadline_at') IS 'null'
        AND json_type(NEW.config_snapshot,'$.execution_limits') IS 'object'
        AND json_extract(NEW.config_snapshot,'$.execution_limits.mode') IS 'loop_only.v1'
        AND json_type(NEW.config_snapshot,'$.execution_limits.max_loops') IS 'integer'
        AND json_extract(NEW.config_snapshot,'$.execution_limits.max_loops') BETWEEN 1 AND 9007199254740991
        AND (SELECT count(*) FROM json_each(NEW.config_snapshot,'$.execution_limits'))=2))
BEGIN SELECT RAISE(ABORT,'Run limits require an explicit immutable mode'); END;

CREATE TRIGGER active_time_enrollment BEFORE INSERT ON active_time_runs
WHEN NEW.total_ns<>0 OR NEW.version<>1 OR NOT EXISTS (
    SELECT 1 FROM runs r JOIN run_configurations c ON c.run_id=r.id
    JOIN workspace_claims w ON w.run_id=r.id AND w.workspace_id=r.workspace_id
    JOIN budget_accounts b ON b.run_id=r.id
    WHERE r.id=NEW.run_id AND r.status='running'
      AND ((NEW.limit_ns IS NOT NULL AND NEW.limit_ns%1000000000=0
        AND json_extract(c.budget_limits,'$.max_active_seconds')=NEW.limit_ns/1000000000)
      OR (NEW.limit_ns IS NULL AND c.budget_limits IS NULL AND c.deadline_at IS NULL
        AND json_extract(c.config_snapshot,'$.schema_version')=2
        AND json_extract(c.config_snapshot,'$.execution_limits.mode')='loop_only.v1'))
      AND b.model_attempts=0 AND b.consumed_tokens=0 AND b.reserved_tokens=0
      AND b.active_seconds=0 AND b.reserved_seconds=0)
BEGIN SELECT RAISE(ABORT,'Active time requires a zero-budget claimed identity'); END;

CREATE TRIGGER immutable_active_time_mode BEFORE UPDATE OF run_id,mode,limit_ns ON active_time_runs
BEGIN SELECT RAISE(ABORT,'Active time mode and limit are immutable'); END;
CREATE TRIGGER monotonic_active_time_total BEFORE UPDATE OF total_ns,version ON active_time_runs
WHEN NEW.total_ns<OLD.total_ns OR NEW.version<>OLD.version+1
    OR NEW.total_ns<>(SELECT COALESCE(sum(high_water_ns-origin_ns),0) FROM active_time_intervals WHERE run_id=NEW.run_id)
BEGIN SELECT RAISE(ABORT,'Active time total must match original intervals'); END;
CREATE TRIGGER active_interval_opened AFTER INSERT ON active_time_intervals
BEGIN UPDATE active_time_runs SET version=version+1 WHERE run_id=NEW.run_id; END;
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

DROP TABLE run_limit_upgrade_config;
DROP TABLE run_limit_upgrade_active;
