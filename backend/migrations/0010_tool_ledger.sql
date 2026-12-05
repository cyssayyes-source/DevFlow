CREATE TABLE tool_calls (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    worker_id TEXT NOT NULL,
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    request TEXT NOT NULL CHECK(json_valid(request)),
    tool_id TEXT NOT NULL,
    tool_version INTEGER NOT NULL,
    tool_ref TEXT NOT NULL CHECK(json_valid(tool_ref)),
    operation TEXT NOT NULL CHECK(operation IN ('list_files','read_file','search_text')),
    based_input_seq INTEGER NOT NULL CHECK(based_input_seq >= 0),
    context_revision INTEGER NOT NULL CHECK(context_revision >= 0),
    arguments_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    source_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    arguments_projection_id TEXT REFERENCES artifacts(id),
    reservation_id TEXT UNIQUE,
    invocation TEXT CHECK(invocation IS NULL OR json_valid(invocation)),
    status TEXT NOT NULL CHECK(status IN ('planned','started','succeeded','failed','cancelled','denied','unknown')),
    result TEXT CHECK(result IS NULL OR json_valid(result)),
    result_projection_id TEXT REFERENCES artifacts(id),
    adopted INTEGER NOT NULL DEFAULT 0 CHECK(adopted IN (0,1)),
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    FOREIGN KEY(tool_id,tool_version) REFERENCES tool_definitions(tool_id,version),
    CHECK((status IN ('planned','started')) = (finished_at IS NULL)),
    CHECK(status IN ('planned','started') OR result IS NOT NULL),
    CHECK(adopted = 0 OR status = 'succeeded')
) STRICT;

CREATE UNIQUE INDEX one_active_tool_call ON tool_calls(run_id)
WHERE status IN ('started','unknown');

CREATE TRIGGER tool_artifact_ownership BEFORE INSERT ON tool_calls
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.arguments_artifact_id AND run_id=NEW.run_id AND classification='restricted_raw')
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.source_artifact_id AND run_id=NEW.run_id AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT, 'Tool arguments and source must belong to the Run'); END;

CREATE TRIGGER tool_projection_ownership BEFORE UPDATE ON tool_calls
WHEN (NEW.arguments_projection_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM artifacts WHERE id=NEW.arguments_projection_id AND run_id=NEW.run_id AND classification='redacted_projection'))
    OR (NEW.result_projection_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM artifacts WHERE id=NEW.result_projection_id AND run_id=NEW.run_id AND classification='redacted_projection'))
BEGIN SELECT RAISE(ABORT, 'Tool projections must belong to the Run'); END;

CREATE TRIGGER immutable_tool_call BEFORE UPDATE ON tool_calls
WHEN NEW.id <> OLD.id OR NEW.run_id <> OLD.run_id OR NEW.execution_epoch <> OLD.execution_epoch
    OR NEW.worker_id <> OLD.worker_id OR NEW.request_hash <> OLD.request_hash OR NEW.request <> OLD.request
    OR NEW.tool_id <> OLD.tool_id OR NEW.tool_version <> OLD.tool_version OR NEW.tool_ref <> OLD.tool_ref
    OR NEW.operation <> OLD.operation OR NEW.based_input_seq <> OLD.based_input_seq
    OR NEW.context_revision <> OLD.context_revision OR NEW.arguments_artifact_id <> OLD.arguments_artifact_id
    OR NEW.source_artifact_id <> OLD.source_artifact_id OR NEW.created_at <> OLD.created_at
    OR (OLD.arguments_projection_id IS NOT NULL AND NEW.arguments_projection_id IS NOT OLD.arguments_projection_id)
    OR (OLD.reservation_id IS NOT NULL AND NEW.reservation_id IS NOT OLD.reservation_id)
    OR (OLD.invocation IS NOT NULL AND NEW.invocation IS NOT OLD.invocation)
    OR OLD.status NOT IN ('planned','started')
BEGIN SELECT RAISE(ABORT, 'Tool identity and terminal evidence are immutable'); END;

CREATE TRIGGER retained_tool_call BEFORE DELETE ON tool_calls
BEGIN SELECT RAISE(ABORT, 'Tool call evidence is retained'); END;

CREATE TABLE tool_hook_audit (
    id INTEGER PRIMARY KEY,
    call_id TEXT NOT NULL REFERENCES tool_calls(id),
    hook_id TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('before','after')),
    outcome TEXT NOT NULL CHECK(outcome IN ('continue','veto','completed','failed')),
    reason_code TEXT,
    evidence_ref TEXT CHECK(evidence_ref IS NULL OR json_valid(evidence_ref)),
    occurred_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER immutable_tool_hook_audit BEFORE UPDATE ON tool_hook_audit
BEGIN SELECT RAISE(ABORT, 'Hook audit is immutable'); END;
CREATE TRIGGER retained_tool_hook_audit BEFORE DELETE ON tool_hook_audit
BEGIN SELECT RAISE(ABORT, 'Hook audit is retained'); END;

CREATE TABLE tool_observations (
    id TEXT PRIMARY KEY NOT NULL,
    call_id TEXT NOT NULL UNIQUE REFERENCES tool_calls(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL,
    based_input_seq INTEGER NOT NULL,
    context_revision INTEGER NOT NULL,
    data_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    evidence_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    truncated INTEGER NOT NULL CHECK(truncated IN (0,1)),
    adopted INTEGER NOT NULL CHECK(adopted IN (0,1)),
    recorded_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER immutable_tool_observation BEFORE UPDATE ON tool_observations
BEGIN SELECT RAISE(ABORT, 'Tool observation is immutable'); END;
CREATE TRIGGER tool_observation_ownership BEFORE INSERT ON tool_observations
WHEN NOT EXISTS (SELECT 1 FROM tool_calls WHERE id=NEW.call_id AND run_id=NEW.run_id
    AND execution_epoch=NEW.execution_epoch AND based_input_seq=NEW.based_input_seq
    AND context_revision=NEW.context_revision AND status='succeeded' AND adopted=NEW.adopted)
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.data_artifact_id AND run_id=NEW.run_id AND classification='restricted_raw')
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.evidence_artifact_id AND run_id=NEW.run_id AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT, 'Observation must match its successful call and Run artifacts'); END;
CREATE TRIGGER retained_tool_observation BEFORE DELETE ON tool_observations
BEGIN SELECT RAISE(ABORT, 'Tool observation is retained'); END;
