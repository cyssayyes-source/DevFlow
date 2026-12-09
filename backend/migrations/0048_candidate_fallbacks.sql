CREATE TABLE compaction_candidate_fallbacks (
    id TEXT PRIMARY KEY NOT NULL REFERENCES compaction_model_requests(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    original_request_id TEXT NOT NULL REFERENCES agent_role_requests(id),
    original_input_ref TEXT NOT NULL REFERENCES artifacts(id),
    response_ref TEXT NOT NULL REFERENCES artifacts(id),
    candidate_error TEXT NOT NULL CHECK(candidate_error='COMPACTION_CANDIDATE_INVALID'),
    evidence_ref TEXT NOT NULL REFERENCES artifacts(id),
    suppression_key TEXT NOT NULL CHECK(length(suppression_key)=64 AND suppression_key NOT GLOB '*[^0-9a-f]*'),
    suppression TEXT NOT NULL CHECK(json_valid(suppression)),
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL,
    UNIQUE(run_id,id)
) STRICT;

CREATE INDEX compaction_candidate_fallback_suppression
    ON compaction_candidate_fallbacks(run_id,suppression_key);

CREATE TRIGGER compaction_candidate_fallback_origin BEFORE INSERT ON compaction_candidate_fallbacks
WHEN NOT EXISTS (
    SELECT 1 FROM compaction_model_requests m
    JOIN compaction_contexts c ON c.assembly_id=m.id AND c.run_id=m.run_id
    JOIN agent_role_requests q ON q.id=m.task_request_id AND q.run_id=m.run_id
    JOIN generic_context_assemblies a ON a.assembly_id=c.task_context_id AND a.run_id=c.run_id
    WHERE m.id=NEW.id AND m.run_id=NEW.run_id
      AND m.task_request_id=NEW.original_request_id AND c.task_request_id=q.id
      AND a.assembly_id=q.id AND a.input_ref=NEW.original_input_ref
)
OR EXISTS (SELECT 1 FROM compaction_ready WHERE id=NEW.id AND run_id=NEW.run_id)
OR EXISTS (SELECT 1 FROM command_receipts
    WHERE scope='compaction_replacement:' || NEW.run_id AND idempotency_key=NEW.id)
OR EXISTS (SELECT 1 FROM compaction_successors
    WHERE ready_id=NEW.id OR original_request_id=NEW.original_request_id)
OR EXISTS (SELECT 1 FROM compaction_fallbacks
    WHERE id=NEW.id OR original_request_id=NEW.original_request_id)
OR EXISTS (SELECT 1 FROM model_steps
    WHERE run_id=NEW.run_id AND (id=NEW.original_request_id OR request_id=NEW.original_request_id))
OR EXISTS (SELECT 1 FROM command_receipts
    WHERE scope='compaction_fallback:' || NEW.run_id AND idempotency_key=NEW.id)
BEGIN SELECT RAISE(ABORT,'Candidate fallback requires its unprepared original task and uncontested summary'); END;

CREATE TRIGGER compaction_candidate_fallback_artifacts BEFORE INSERT ON compaction_candidate_fallbacks
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.original_input_ref AND run_id=NEW.run_id
    AND classification='restricted_raw')
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.response_ref AND run_id=NEW.run_id
    AND classification='restricted_raw')
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.evidence_ref AND run_id=NEW.run_id
    AND kind='compaction_candidate_rejection' AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT,'Candidate fallback requires exact same-Run restricted raw evidence'); END;

CREATE TRIGGER compaction_candidate_fallback_no_ready BEFORE INSERT ON compaction_ready
WHEN EXISTS (SELECT 1 FROM compaction_candidate_fallbacks WHERE id=NEW.id AND run_id=NEW.run_id)
BEGIN SELECT RAISE(ABORT,'A rejected candidate cannot become ready'); END;

CREATE TRIGGER compaction_candidate_fallback_no_successor BEFORE INSERT ON compaction_successors
WHEN EXISTS (SELECT 1 FROM compaction_candidate_fallbacks
    WHERE id=NEW.ready_id OR original_request_id=NEW.original_request_id)
BEGIN SELECT RAISE(ABORT,'A rejected candidate cannot create a successor'); END;

CREATE TRIGGER compaction_candidate_fallback_no_old_fallback BEFORE INSERT ON compaction_fallbacks
WHEN EXISTS (SELECT 1 FROM compaction_candidate_fallbacks
    WHERE id=NEW.id OR original_request_id=NEW.original_request_id)
BEGIN SELECT RAISE(ABORT,'A rejected candidate cannot become a useful-result fallback'); END;

CREATE TRIGGER compaction_candidate_fallback_no_replacement BEFORE INSERT ON command_receipts
WHEN EXISTS (SELECT 1 FROM compaction_candidate_fallbacks c
    WHERE NEW.scope='compaction_replacement:' || c.run_id AND NEW.idempotency_key=c.id)
BEGIN SELECT RAISE(ABORT,'A rejected candidate cannot receive replacement evaluation'); END;

CREATE TRIGGER compaction_fallback_receipt_has_one_decision BEFORE INSERT ON command_receipts
WHEN NEW.scope GLOB 'compaction_fallback:*'
 AND ((SELECT count(*) FROM compaction_fallbacks f
       WHERE NEW.scope='compaction_fallback:' || f.run_id AND NEW.idempotency_key=f.id)
    + (SELECT count(*) FROM compaction_candidate_fallbacks c
       WHERE NEW.scope='compaction_fallback:' || c.run_id AND NEW.idempotency_key=c.id)) <> 1
BEGIN SELECT RAISE(ABORT,'Compaction fallback receipt requires exactly one original decision'); END;

CREATE TRIGGER compaction_fallback_no_candidate BEFORE INSERT ON compaction_fallbacks
WHEN EXISTS (SELECT 1 FROM compaction_candidate_fallbacks
    WHERE id=NEW.id OR original_request_id=NEW.original_request_id)
BEGIN SELECT RAISE(ABORT,'Original-input decisions are mutually exclusive'); END;

CREATE TRIGGER immutable_compaction_candidate_fallback BEFORE UPDATE ON compaction_candidate_fallbacks
BEGIN SELECT RAISE(ABORT,'Compaction candidate fallback is immutable'); END;
CREATE TRIGGER retained_compaction_candidate_fallback BEFORE DELETE ON compaction_candidate_fallbacks
BEGIN SELECT RAISE(ABORT,'Compaction candidate fallback is retained'); END;
