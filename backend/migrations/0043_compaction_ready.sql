CREATE TABLE compaction_ready (
    id TEXT PRIMARY KEY NOT NULL REFERENCES compaction_model_requests(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    model_step_id TEXT NOT NULL REFERENCES model_steps(id),
    attempt_id TEXT NOT NULL UNIQUE REFERENCES model_attempts(id),
    retirement_ref TEXT NOT NULL REFERENCES model_retirements(id),
    candidate_ref TEXT NOT NULL REFERENCES artifacts(id),
    history_ref TEXT NOT NULL REFERENCES artifacts(id),
    evidence_ref TEXT NOT NULL REFERENCES artifacts(id),
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER compaction_ready_binding BEFORE INSERT ON compaction_ready
WHEN NOT EXISTS (
    SELECT 1 FROM compaction_model_requests c
    JOIN model_steps s ON s.run_id=c.run_id AND s.request_id=c.id
    JOIN model_attempts a ON a.model_step_id=s.id AND a.run_id=c.run_id
    JOIN model_retirements r ON r.id=a.local_retirement_ref
    WHERE c.id=NEW.id AND c.run_id=NEW.run_id AND s.id=NEW.model_step_id
    AND s.role='compactor' AND s.status='completed' AND s.current_attempt_id IS NULL
    AND s.accepted_attempt_id=a.id AND a.id=NEW.attempt_id AND a.status='completed'
    AND s.response_ref=a.response_ref AND a.local_finished_at IS NOT NULL
    AND r.id=NEW.retirement_ref AND r.attempt_id=a.id
    AND r.execution_epoch=a.execution_epoch AND r.worker_id=a.worker_id
    AND r.request_task_done=1 AND r.provider_closed=1
)
BEGIN SELECT RAISE(ABORT,'Ready requires its original accepted retired compactor'); END;

CREATE TRIGGER compaction_ready_artifacts BEFORE INSERT ON compaction_ready
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.candidate_ref
    AND run_id=NEW.run_id AND kind='compaction_candidate' AND classification='restricted_raw')
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.history_ref
    AND run_id=NEW.run_id AND kind='compaction_history' AND classification='restricted_raw')
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.evidence_ref
    AND run_id=NEW.run_id AND kind='compaction_ready_evidence' AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT,'Ready requires its original restricted artifacts'); END;

CREATE TRIGGER immutable_compaction_ready BEFORE UPDATE ON compaction_ready
BEGIN SELECT RAISE(ABORT,'Compaction ready is immutable'); END;
CREATE TRIGGER retained_compaction_ready BEFORE DELETE ON compaction_ready
BEGIN SELECT RAISE(ABORT,'Compaction ready is retained'); END;
