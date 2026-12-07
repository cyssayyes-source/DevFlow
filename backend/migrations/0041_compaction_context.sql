CREATE TABLE compaction_contexts (
    assembly_id TEXT PRIMARY KEY NOT NULL REFERENCES generic_context_assemblies(assembly_id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    task_request_id TEXT NOT NULL REFERENCES agent_role_requests(id),
    task_context_id TEXT NOT NULL REFERENCES generic_context_assemblies(assembly_id),
    instruction_ref TEXT NOT NULL,
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL,
    UNIQUE(run_id,task_request_id),
    FOREIGN KEY(instruction_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;

CREATE TRIGGER compaction_context_binding BEFORE INSERT ON compaction_contexts
WHEN NOT EXISTS (SELECT 1 FROM generic_context_assemblies a
    WHERE a.assembly_id=NEW.assembly_id AND a.run_id=NEW.run_id
    AND json_extract(a.dispatch_spec,'$.version') IS 2
    AND json_extract(a.dispatch_spec,'$.role') IS 'compactor')
    OR NOT EXISTS (SELECT 1 FROM agent_role_requests r JOIN generic_context_assemblies a
        ON a.assembly_id=r.id AND a.run_id=r.run_id
        WHERE r.id=NEW.task_request_id AND r.run_id=NEW.run_id
        AND a.assembly_id=NEW.task_context_id AND r.role IN ('planner','actor','evaluator','reporter'))
    OR NOT EXISTS (SELECT 1 FROM artifacts a WHERE a.id=NEW.instruction_ref AND a.run_id=NEW.run_id
        AND a.kind='context_instruction' AND a.classification='restricted_raw')
BEGIN SELECT RAISE(ABORT,'Compaction requires original task and separate preparation context'); END;
CREATE TRIGGER immutable_compaction_context BEFORE UPDATE ON compaction_contexts
BEGIN SELECT RAISE(ABORT,'Compaction context is immutable'); END;
CREATE TRIGGER retained_compaction_context BEFORE DELETE ON compaction_contexts
BEGIN SELECT RAISE(ABORT,'Compaction context is retained'); END;
