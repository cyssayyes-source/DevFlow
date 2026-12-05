CREATE TABLE role_candidates (
    model_step_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    response_ref TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('planner','actor','evaluator','reporter')),
    kind TEXT NOT NULL,
    source TEXT NOT NULL CHECK(json_valid(source)),
    trusted_context TEXT NOT NULL CHECK(json_valid(trusted_context)),
    adoption_hash TEXT NOT NULL CHECK(length(adoption_hash)=64),
    candidate_ref TEXT NOT NULL UNIQUE,
    candidate_hash TEXT NOT NULL CHECK(length(candidate_hash)=64),
    candidate_document TEXT NOT NULL CHECK(json_valid(candidate_document)),
    decision TEXT NOT NULL CHECK(json_valid(decision)),
    created_at TEXT NOT NULL,
    UNIQUE(model_step_id,attempt_id,run_id),
    FOREIGN KEY(model_step_id,run_id) REFERENCES model_steps(id,run_id),
    FOREIGN KEY(attempt_id,model_step_id,run_id) REFERENCES model_attempts(id,model_step_id,run_id),
    FOREIGN KEY(response_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(candidate_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;

CREATE TABLE role_tool_groups (
    group_ref TEXT PRIMARY KEY NOT NULL,
    model_step_id TEXT NOT NULL UNIQUE,
    attempt_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    document TEXT NOT NULL CHECK(json_valid(document)),
    UNIQUE(group_ref,model_step_id,attempt_id,run_id),
    FOREIGN KEY(model_step_id,attempt_id,run_id) REFERENCES role_candidates(model_step_id,attempt_id,run_id),
    FOREIGN KEY(group_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;

CREATE TABLE role_tool_mappings (
    call_id TEXT PRIMARY KEY NOT NULL,
    group_ref TEXT NOT NULL,
    model_step_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    provider_call_id TEXT NOT NULL,
    provider_name TEXT NOT NULL,
    document TEXT NOT NULL CHECK(json_valid(document)),
    UNIQUE(group_ref,ordinal),
    UNIQUE(attempt_id,provider_call_id),
    FOREIGN KEY(group_ref,model_step_id,attempt_id,run_id)
        REFERENCES role_tool_groups(group_ref,model_step_id,attempt_id,run_id)
) STRICT;

CREATE TRIGGER role_candidate_requires_adoption BEFORE INSERT ON role_candidates
WHEN NOT EXISTS (
    SELECT 1 FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id
    JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id
        AND r.execution_epoch=a.execution_epoch AND r.worker_id=a.worker_id
    WHERE s.id=NEW.model_step_id AND s.run_id=NEW.run_id AND s.role=NEW.role
        AND s.status='completed' AND a.status='completed'
        AND a.id=NEW.attempt_id AND s.response_ref=NEW.response_ref AND a.response_ref=NEW.response_ref
        AND json_extract(s.request,'$.contract_version')='model.v2'
        AND json_extract(a.request,'$.contract_version')='model.v2'
)
BEGIN SELECT RAISE(ABORT,'Role candidate requires an adopted retired model.v2 response'); END;

CREATE TRIGGER role_mapping_matches_group BEFORE INSERT ON role_tool_mappings
WHEN NOT EXISTS (
    SELECT 1 FROM role_tool_groups g WHERE g.group_ref=NEW.group_ref
      AND json_extract(g.document,'$.calls[' || NEW.ordinal || ']')=NEW.document
      AND json_extract(NEW.document,'$.call_id')=NEW.call_id
      AND json_extract(NEW.document,'$.ordinal')=NEW.ordinal
      AND json_extract(NEW.document,'$.provider_call_id')=NEW.provider_call_id
      AND json_extract(NEW.document,'$.provider_name')=NEW.provider_name
)
BEGIN SELECT RAISE(ABORT,'Native mapping must match the original immutable group'); END;

CREATE TRIGGER immutable_role_candidates BEFORE UPDATE ON role_candidates
BEGIN SELECT RAISE(ABORT,'Role candidate is immutable'); END;
CREATE TRIGGER retained_role_candidates BEFORE DELETE ON role_candidates
BEGIN SELECT RAISE(ABORT,'Role candidate history is retained'); END;
CREATE TRIGGER immutable_role_tool_groups BEFORE UPDATE ON role_tool_groups
BEGIN SELECT RAISE(ABORT,'Native tool group is immutable'); END;
CREATE TRIGGER retained_role_tool_groups BEFORE DELETE ON role_tool_groups
BEGIN SELECT RAISE(ABORT,'Native tool group history is retained'); END;
CREATE TRIGGER immutable_role_tool_mappings BEFORE UPDATE ON role_tool_mappings
BEGIN SELECT RAISE(ABORT,'Native tool mapping is immutable'); END;
CREATE TRIGGER retained_role_tool_mappings BEFORE DELETE ON role_tool_mappings
BEGIN SELECT RAISE(ABORT,'Native tool mapping history is retained'); END;
