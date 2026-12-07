CREATE TEMP TABLE accounting_event_upgrade AS SELECT rowid AS original_rowid,* FROM run_events;
DROP TABLE run_events;
CREATE TABLE run_events (
    run_id TEXT NOT NULL REFERENCES runs(id),
    seq INTEGER NOT NULL CHECK(seq BETWEEN 1 AND 9007199254740991),
    type TEXT NOT NULL,
    schema_version INTEGER NOT NULL CHECK(schema_version=2 OR (schema_version=3 AND type='accounting.updated')),
    run_version INTEGER NOT NULL CHECK(run_version BETWEEN 1 AND 9007199254740991),
    occurred_at TEXT NOT NULL,
    payload TEXT NOT NULL CHECK(json_valid(payload)),
    PRIMARY KEY(run_id, seq)
) STRICT;
INSERT INTO run_events(rowid,run_id,seq,type,schema_version,run_version,occurred_at,payload)
SELECT original_rowid,run_id,seq,type,schema_version,run_version,occurred_at,payload
FROM accounting_event_upgrade;
DROP TABLE accounting_event_upgrade;

CREATE TRIGGER accounting_event_original_limits BEFORE INSERT ON run_events
WHEN NEW.schema_version=3 AND NOT EXISTS (
    SELECT 1 FROM run_configurations c WHERE c.run_id=NEW.run_id
      AND c.budget_limits IS NULL AND c.deadline_at IS NULL
      AND json_type(c.config_snapshot,'$.schema_version') IS 'integer'
      AND json_extract(c.config_snapshot,'$.schema_version') IS 2
      AND json_extract(c.config_snapshot,'$.execution_limits.mode') IS 'loop_only.v1'
      AND json_extract(NEW.payload,'$.contract_version') IS 'run-accounting.v1'
      AND json_extract(NEW.payload,'$.run_id') IS NEW.run_id
      AND json_extract(NEW.payload,'$.limits_ref') IS c.config_hash
      AND json_extract(NEW.payload,'$.limits.mode') IS 'loop_only.v1'
      AND json_type(NEW.payload,'$.limits.max_loops') IS 'integer'
      AND json_extract(NEW.payload,'$.limits.max_loops') IS json_extract(c.config_snapshot,'$.execution_limits.max_loops'))
BEGIN SELECT RAISE(ABORT,'Accounting event requires original loop-only limits'); END;
