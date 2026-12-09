CREATE TABLE compaction_fallbacks (
    id TEXT PRIMARY KEY NOT NULL REFERENCES compaction_model_requests(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    ready_id TEXT NOT NULL UNIQUE REFERENCES compaction_ready(id),
    original_request_id TEXT NOT NULL UNIQUE REFERENCES agent_role_requests(id),
    original_input_ref TEXT NOT NULL REFERENCES artifacts(id),
    evaluation_ref TEXT NOT NULL REFERENCES artifacts(id),
    suppression_key TEXT NOT NULL CHECK(length(suppression_key)=64 AND suppression_key NOT GLOB '*[^0-9a-f]*'),
    suppression TEXT NOT NULL CHECK(json_valid(suppression)),
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL,
    CHECK(id=ready_id)
) STRICT;

CREATE INDEX compaction_fallback_suppression ON compaction_fallbacks(run_id,suppression_key);

CREATE TRIGGER compaction_fallback_origin BEFORE INSERT ON compaction_fallbacks
WHEN NOT EXISTS (
    SELECT 1 FROM compaction_model_requests m
    JOIN compaction_ready r ON r.id=m.id AND r.run_id=m.run_id
    JOIN compaction_contexts c ON c.assembly_id=m.id AND c.run_id=m.run_id
    JOIN agent_role_requests q ON q.id=c.task_request_id AND q.run_id=c.run_id
    JOIN generic_context_assemblies a ON a.assembly_id=c.task_context_id AND a.run_id=c.run_id
    WHERE m.id=NEW.id AND m.run_id=NEW.run_id AND r.id=NEW.ready_id
    AND m.task_request_id=q.id AND q.id=NEW.original_request_id
    AND a.assembly_id=q.id AND a.input_ref=NEW.original_input_ref
)
OR EXISTS (SELECT 1 FROM compaction_successors
    WHERE ready_id=NEW.ready_id OR original_request_id=NEW.original_request_id)
OR EXISTS (SELECT 1 FROM model_steps
    WHERE run_id=NEW.run_id AND (id=NEW.original_request_id OR request_id=NEW.original_request_id))
BEGIN SELECT RAISE(ABORT,'Fallback requires its original ready and unprepared task without successor'); END;

CREATE TRIGGER compaction_fallback_artifacts BEFORE INSERT ON compaction_fallbacks
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.original_input_ref AND run_id=NEW.run_id
    AND classification='restricted_raw')
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.evaluation_ref AND run_id=NEW.run_id
    AND kind='compaction_replacement_evaluation' AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT,'Fallback requires its original restricted input and evaluation'); END;

CREATE TRIGGER compaction_successor_no_fallback BEFORE INSERT ON compaction_successors
WHEN EXISTS (SELECT 1 FROM compaction_fallbacks
    WHERE ready_id=NEW.ready_id OR original_request_id=NEW.original_request_id)
BEGIN SELECT RAISE(ABORT,'Successor cannot replace a registered original-input fallback'); END;

CREATE TRIGGER immutable_compaction_fallback BEFORE UPDATE ON compaction_fallbacks
BEGIN SELECT RAISE(ABORT,'Compaction fallback is immutable'); END;
CREATE TRIGGER retained_compaction_fallback BEFORE DELETE ON compaction_fallbacks
BEGIN SELECT RAISE(ABORT,'Compaction fallback is retained'); END;
