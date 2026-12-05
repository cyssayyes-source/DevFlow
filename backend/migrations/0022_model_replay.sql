CREATE TABLE model_replay_sources (
    response_ref TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    model_step_id TEXT NOT NULL UNIQUE,
    attempt_id TEXT NOT NULL,
    group_ref TEXT UNIQUE,
    result_ref TEXT UNIQUE,
    document TEXT NOT NULL CHECK(json_valid(document)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL,
    CHECK((group_ref IS NULL)=(result_ref IS NULL)),
    FOREIGN KEY(response_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(model_step_id,run_id) REFERENCES model_steps(id,run_id),
    FOREIGN KEY(attempt_id,model_step_id,run_id) REFERENCES model_attempts(id,model_step_id,run_id),
    FOREIGN KEY(group_ref) REFERENCES role_tool_groups(group_ref),
    FOREIGN KEY(result_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
CREATE TRIGGER replay_requires_adopted_retired_model BEFORE INSERT ON model_replay_sources
WHEN NOT EXISTS (
    SELECT 1 FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id
    JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id
    WHERE s.id=NEW.model_step_id AND s.run_id=NEW.run_id AND s.status='completed'
      AND a.id=NEW.attempt_id AND a.status='completed' AND s.response_ref=NEW.response_ref
      AND a.response_ref=NEW.response_ref AND r.request_task_done=1 AND r.provider_closed=1
      AND a.execution_epoch=r.execution_epoch AND a.worker_id=r.worker_id
) OR (NEW.group_ref IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM role_tool_groups g JOIN tool_group_results r USING(group_ref,run_id)
    WHERE g.group_ref=NEW.group_ref AND g.run_id=NEW.run_id AND g.model_step_id=NEW.model_step_id
      AND g.attempt_id=NEW.attempt_id AND r.evidence_ref=NEW.result_ref
))
BEGIN SELECT RAISE(ABORT,'Replay requires adopted retirement and a complete original tool group'); END;
CREATE TRIGGER immutable_model_replay BEFORE UPDATE ON model_replay_sources
BEGIN SELECT RAISE(ABORT,'Model replay is immutable'); END;
CREATE TRIGGER retained_model_replay BEFORE DELETE ON model_replay_sources
BEGIN SELECT RAISE(ABORT,'Model replay history is retained'); END;
