CREATE TABLE budget_accounts (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES run_configurations(run_id),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    model_attempts INTEGER NOT NULL DEFAULT 0 CHECK(model_attempts >= 0),
    consumed_tokens INTEGER NOT NULL DEFAULT 0 CHECK(consumed_tokens >= 0),
    reserved_tokens INTEGER NOT NULL DEFAULT 0 CHECK(reserved_tokens >= 0),
    active_seconds REAL NOT NULL DEFAULT 0 CHECK(active_seconds >= 0),
    reserved_seconds REAL NOT NULL DEFAULT 0 CHECK(reserved_seconds >= 0)
) STRICT;

CREATE TABLE model_steps (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES run_configurations(run_id),
    request_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('planner','actor','evaluator','reporter')),
    expected_output_schema TEXT NOT NULL,
    request TEXT NOT NULL CHECK(json_valid(request)),
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    basis TEXT NOT NULL CHECK(json_valid(basis)),
    input_artifact_id TEXT NOT NULL,
    input_hash TEXT NOT NULL CHECK(length(input_hash)=64),
    input_bound INTEGER NOT NULL CHECK(input_bound >= 0),
    counter_version TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    status TEXT NOT NULL CHECK(status IN ('prepared','requesting','retry_wait','completed','failed','cancelled','superseded')),
    current_attempt_id TEXT,
    accepted_attempt_id TEXT,
    response_ref TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(id, run_id),
    UNIQUE(run_id, request_id),
    FOREIGN KEY(input_artifact_id, run_id) REFERENCES artifacts(id, run_id),
    FOREIGN KEY(response_ref, run_id) REFERENCES artifacts(id, run_id),
    FOREIGN KEY(current_attempt_id, id, run_id) REFERENCES model_attempts(id, model_step_id, run_id),
    FOREIGN KEY(accepted_attempt_id, id, run_id) REFERENCES model_attempts(id, model_step_id, run_id),
    CHECK((accepted_attempt_id IS NULL) = (response_ref IS NULL)),
    CHECK(status <> 'completed' OR accepted_attempt_id IS NOT NULL)
) STRICT;

CREATE TABLE model_attempts (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    model_step_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK(attempt_no BETWEEN 1 AND 100),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    worker_id TEXT NOT NULL,
    request_id TEXT NOT NULL UNIQUE,
    request TEXT NOT NULL CHECK(json_valid(request)),
    status TEXT NOT NULL CHECK(status IN ('reserved','requesting','completed','failed','cancelled','unknown')),
    reserved_tokens INTEGER NOT NULL CHECK(reserved_tokens >= 0),
    reserved_seconds REAL NOT NULL CHECK(reserved_seconds >= 0),
    charged_tokens INTEGER NOT NULL DEFAULT 0 CHECK(charged_tokens >= 0),
    measurement_quality TEXT NOT NULL DEFAULT 'unknown' CHECK(measurement_quality IN ('measured','estimated','unknown')),
    usage TEXT CHECK(usage IS NULL OR json_valid(usage)),
    currency_cost TEXT,
    price_version TEXT,
    response_ref TEXT,
    result TEXT CHECK(result IS NULL OR json_valid(result)),
    error_code TEXT,
    local_finished_at TEXT,
    local_retirement_ref TEXT UNIQUE,
    reserved_at TEXT NOT NULL,
    started_at TEXT,
    retry_at TEXT,
    retry_ref TEXT UNIQUE,
    UNIQUE(model_step_id, attempt_no),
    UNIQUE(id, model_step_id, run_id),
    FOREIGN KEY(model_step_id, run_id) REFERENCES model_steps(id, run_id),
    FOREIGN KEY(response_ref, run_id) REFERENCES artifacts(id, run_id),
    CHECK(local_retirement_ref IS NULL OR local_finished_at IS NOT NULL)
) STRICT;

CREATE UNIQUE INDEX one_live_model_attempt_per_run ON model_attempts(run_id)
WHERE local_retirement_ref IS NULL;

CREATE TABLE model_retirements (
    id TEXT PRIMARY KEY NOT NULL,
    attempt_id TEXT NOT NULL UNIQUE REFERENCES model_attempts(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    worker_id TEXT NOT NULL,
    request_task_done INTEGER NOT NULL CHECK(request_task_done=1),
    provider_closed INTEGER NOT NULL CHECK(provider_closed=1),
    recorded_at TEXT NOT NULL
) STRICT;

CREATE TABLE model_usage_evidence (
    attempt_id TEXT NOT NULL REFERENCES model_attempts(id),
    evidence_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0),
    usage TEXT NOT NULL CHECK(json_valid(usage)),
    usage_hash TEXT NOT NULL CHECK(length(usage_hash)=64),
    charged_tokens INTEGER NOT NULL CHECK(charged_tokens >= 0),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(attempt_id,evidence_id),
    UNIQUE(attempt_id,revision)
) STRICT;

CREATE TRIGGER immutable_model_step_input BEFORE UPDATE OF
    id,run_id,request_id,role,expected_output_schema,request,request_hash,basis,
    input_artifact_id,input_hash,input_bound,counter_version,created_at ON model_steps
BEGIN SELECT RAISE(ABORT,'Model step input is immutable'); END;

CREATE TRIGGER immutable_model_adoption BEFORE UPDATE OF accepted_attempt_id,response_ref ON model_steps
WHEN OLD.accepted_attempt_id IS NOT NULL AND
    (NEW.accepted_attempt_id IS NOT OLD.accepted_attempt_id OR NEW.response_ref IS NOT OLD.response_ref)
BEGIN SELECT RAISE(ABORT,'Model adoption is immutable'); END;

CREATE TRIGGER immutable_attempt_identity BEFORE UPDATE OF
    id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,request_id,request,
    reserved_tokens,reserved_seconds,reserved_at ON model_attempts
BEGIN SELECT RAISE(ABORT,'Model attempt identity is immutable'); END;

CREATE TRIGGER final_model_attempt BEFORE UPDATE OF status ON model_attempts
WHEN OLD.status NOT IN ('reserved','requesting') AND NEW.status <> OLD.status
BEGIN SELECT RAISE(ABORT,'Model attempt terminal status is immutable'); END;

CREATE TRIGGER immutable_model_attempt_result BEFORE UPDATE OF result,response_ref ON model_attempts
WHEN OLD.result IS NOT NULL AND (NEW.result IS NOT OLD.result OR NEW.response_ref IS NOT OLD.response_ref)
BEGIN SELECT RAISE(ABORT,'Model attempt result is immutable'); END;

CREATE TRIGGER immutable_retirement BEFORE UPDATE ON model_retirements
BEGIN SELECT RAISE(ABORT,'Model retirement is immutable'); END;
CREATE TRIGGER immutable_usage_evidence BEFORE UPDATE ON model_usage_evidence
BEGIN SELECT RAISE(ABORT,'Model usage evidence is immutable'); END;

CREATE TRIGGER verify_retirement_reference BEFORE UPDATE OF local_retirement_ref ON model_attempts
WHEN NEW.local_retirement_ref IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM model_retirements WHERE id=NEW.local_retirement_ref AND attempt_id=NEW.id
    AND execution_epoch=NEW.execution_epoch AND worker_id=NEW.worker_id
)
BEGIN SELECT RAISE(ABORT,'Model retirement must match the actual attempt'); END;

CREATE TRIGGER retained_model_steps BEFORE DELETE ON model_steps
BEGIN SELECT RAISE(ABORT,'Model step history is retained'); END;
CREATE TRIGGER retained_model_attempts BEFORE DELETE ON model_attempts
BEGIN SELECT RAISE(ABORT,'Model attempt history is retained'); END;
CREATE TRIGGER retained_model_retirements BEFORE DELETE ON model_retirements
BEGIN SELECT RAISE(ABORT,'Model retirement history is retained'); END;
CREATE TRIGGER retained_model_usage BEFORE DELETE ON model_usage_evidence
BEGIN SELECT RAISE(ABORT,'Model usage history is retained'); END;
