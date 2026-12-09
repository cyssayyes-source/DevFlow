CREATE TABLE compaction_failure_fallbacks (
    id TEXT PRIMARY KEY NOT NULL REFERENCES compaction_model_requests(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    original_request_id TEXT NOT NULL UNIQUE REFERENCES agent_role_requests(id),
    original_input_ref TEXT NOT NULL REFERENCES artifacts(id),
    attempt_id TEXT NOT NULL UNIQUE REFERENCES model_attempts(id),
    retirement_ref TEXT NOT NULL REFERENCES model_retirements(id),
    response_ref TEXT REFERENCES artifacts(id),
    error_code TEXT NOT NULL CHECK(error_code='MODEL_RESPONSE_INVALID'),
    evidence_ref TEXT NOT NULL REFERENCES artifacts(id),
    suppression_key TEXT NOT NULL CHECK(length(suppression_key)=64 AND suppression_key NOT GLOB '*[^0-9a-f]*'),
    suppression TEXT NOT NULL CHECK(json_valid(suppression)),
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL,
    UNIQUE(run_id,id)
) STRICT;

CREATE INDEX compaction_failure_fallback_suppression ON compaction_failure_fallbacks(run_id,suppression_key);

CREATE TRIGGER compaction_failure_fallback_origin BEFORE INSERT ON compaction_failure_fallbacks
WHEN NOT EXISTS (
    SELECT 1 FROM compaction_model_requests m
    JOIN compaction_contexts c ON c.assembly_id=m.id AND c.run_id=m.run_id
    JOIN agent_role_requests q ON q.id=m.task_request_id AND q.run_id=m.run_id
    JOIN generic_context_assemblies a ON a.assembly_id=c.task_context_id AND a.run_id=c.run_id
    JOIN model_steps s ON s.request_id=m.id AND s.run_id=m.run_id
    JOIN model_attempts t ON t.model_step_id=s.id AND t.run_id=s.run_id
    JOIN model_retirements r ON r.id=t.local_retirement_ref AND r.attempt_id=t.id
    WHERE m.id=NEW.id AND m.run_id=NEW.run_id
      AND m.task_request_id=NEW.original_request_id AND c.task_request_id=q.id
      AND a.assembly_id=q.id AND a.input_ref=NEW.original_input_ref
      AND t.id=NEW.attempt_id AND r.id=NEW.retirement_ref
      AND s.role='compactor'
      AND s.status='failed' AND s.current_attempt_id IS NULL
      AND s.accepted_attempt_id IS NULL AND s.response_ref IS NULL
      AND t.status='failed' AND t.error_code=NEW.error_code AND t.started_at IS NOT NULL
      AND t.response_ref IS NEW.response_ref AND t.retry_ref IS NULL AND t.retry_at IS NULL
      AND t.local_finished_at IS NOT NULL AND r.request_task_done=1 AND r.provider_closed=1
      AND r.execution_epoch=t.execution_epoch AND r.worker_id=t.worker_id
      AND t.execution_epoch=json_extract(m.identity,'$.execution_epoch')
      AND json_extract(t.result,'$.status') IS 'failed'
      AND json_extract(t.result,'$.error_code') IS NEW.error_code
      AND json_type(t.result,'$.response_complete') IS 'false'
      AND json_extract(t.result,'$.finish_reason') IS 'error'
      AND json_type(t.result,'$.continuation_ref') IS 'null'
      AND NOT EXISTS (SELECT 1 FROM model_attempts newer
          WHERE newer.model_step_id=s.id AND newer.attempt_no>t.attempt_no)
      AND NOT EXISTS (SELECT 1 FROM model_attempts unfinished
          WHERE unfinished.run_id=m.run_id AND unfinished.local_retirement_ref IS NULL)
)
OR EXISTS (SELECT 1 FROM compaction_ready WHERE id=NEW.id)
OR EXISTS (SELECT 1 FROM command_receipts
    WHERE scope IN ('compaction_replacement:' || NEW.run_id,'compaction_fallback:' || NEW.run_id)
      AND idempotency_key=NEW.id)
OR EXISTS (SELECT 1 FROM compaction_successors WHERE ready_id=NEW.id OR original_request_id=NEW.original_request_id)
OR EXISTS (SELECT 1 FROM compaction_fallbacks WHERE id=NEW.id OR original_request_id=NEW.original_request_id)
OR EXISTS (SELECT 1 FROM compaction_candidate_fallbacks WHERE id=NEW.id OR original_request_id=NEW.original_request_id)
OR EXISTS (SELECT 1 FROM model_steps
    WHERE run_id=NEW.run_id AND (id=NEW.original_request_id OR request_id=NEW.original_request_id))
BEGIN SELECT RAISE(ABORT,'Failed-summary fallback requires its retired original failure and unprepared task'); END;

CREATE TRIGGER compaction_failure_fallback_artifacts BEFORE INSERT ON compaction_failure_fallbacks
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.original_input_ref AND run_id=NEW.run_id
    AND classification='restricted_raw')
OR (NEW.response_ref IS NOT NULL AND NOT EXISTS (SELECT 1 FROM artifacts
    WHERE id=NEW.response_ref AND run_id=NEW.run_id AND classification='restricted_raw'))
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.evidence_ref AND run_id=NEW.run_id
    AND kind='compaction_failure_evidence' AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT,'Failed-summary fallback requires original same-Run evidence'); END;

CREATE TRIGGER compaction_failure_fallback_no_ready BEFORE INSERT ON compaction_ready
WHEN EXISTS (SELECT 1 FROM compaction_failure_fallbacks WHERE id=NEW.id)
BEGIN SELECT RAISE(ABORT,'A failed summary cannot become ready'); END;

CREATE TRIGGER compaction_failure_fallback_no_successor BEFORE INSERT ON compaction_successors
WHEN EXISTS (SELECT 1 FROM compaction_failure_fallbacks
    WHERE id=NEW.ready_id OR original_request_id=NEW.original_request_id)
BEGIN SELECT RAISE(ABORT,'A failed summary cannot create a successor'); END;

CREATE TRIGGER compaction_failure_fallback_no_old_fallback BEFORE INSERT ON compaction_fallbacks
WHEN EXISTS (SELECT 1 FROM compaction_failure_fallbacks
    WHERE id=NEW.id OR original_request_id=NEW.original_request_id)
BEGIN SELECT RAISE(ABORT,'Original-input decisions are mutually exclusive'); END;

CREATE TRIGGER compaction_failure_fallback_no_candidate BEFORE INSERT ON compaction_candidate_fallbacks
WHEN EXISTS (SELECT 1 FROM compaction_failure_fallbacks
    WHERE id=NEW.id OR original_request_id=NEW.original_request_id)
BEGIN SELECT RAISE(ABORT,'Original-input decisions are mutually exclusive'); END;

CREATE TRIGGER compaction_failure_fallback_no_replacement BEFORE INSERT ON command_receipts
WHEN EXISTS (SELECT 1 FROM compaction_failure_fallbacks c
    WHERE NEW.scope='compaction_replacement:' || c.run_id AND NEW.idempotency_key=c.id)
BEGIN SELECT RAISE(ABORT,'A failed summary cannot receive replacement evaluation'); END;

DROP TRIGGER compaction_fallback_receipt_has_one_decision;
CREATE TRIGGER compaction_fallback_receipt_has_one_decision BEFORE INSERT ON command_receipts
WHEN NEW.scope GLOB 'compaction_fallback:*'
 AND ((SELECT count(*) FROM compaction_fallbacks f
       WHERE NEW.scope='compaction_fallback:' || f.run_id AND NEW.idempotency_key=f.id)
    + (SELECT count(*) FROM compaction_candidate_fallbacks c
       WHERE NEW.scope='compaction_fallback:' || c.run_id AND NEW.idempotency_key=c.id)
    + (SELECT count(*) FROM compaction_failure_fallbacks e
       WHERE NEW.scope='compaction_fallback:' || e.run_id AND NEW.idempotency_key=e.id)) <> 1
BEGIN SELECT RAISE(ABORT,'Compaction fallback receipt requires exactly one original decision'); END;

CREATE TRIGGER immutable_compaction_failure_fallback BEFORE UPDATE ON compaction_failure_fallbacks
BEGIN SELECT RAISE(ABORT,'Failed-summary fallback is immutable'); END;
CREATE TRIGGER retained_compaction_failure_fallback BEFORE DELETE ON compaction_failure_fallbacks
BEGIN SELECT RAISE(ABORT,'Failed-summary fallback is retained'); END;
