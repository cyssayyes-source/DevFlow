CREATE TABLE compaction_successors (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    ready_id TEXT NOT NULL UNIQUE REFERENCES compaction_ready(id),
    original_request_id TEXT NOT NULL UNIQUE REFERENCES agent_role_requests(id),
    original_context_id TEXT NOT NULL REFERENCES generic_context_assemblies(assembly_id),
    original_snapshot_ref TEXT NOT NULL REFERENCES agent_context_snapshots(source_ref),
    input_ref TEXT NOT NULL REFERENCES artifacts(id),
    evaluation_ref TEXT NOT NULL REFERENCES artifacts(id),
    manifest_ref TEXT NOT NULL REFERENCES artifacts(id),
    assembly_ref TEXT NOT NULL REFERENCES artifacts(id),
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER compaction_successor_origin BEFORE INSERT ON compaction_successors
WHEN NOT EXISTS (
    SELECT 1 FROM compaction_ready r
    JOIN compaction_contexts c ON c.assembly_id=r.id AND c.run_id=r.run_id
    JOIN agent_role_requests q ON q.id=c.task_request_id AND q.run_id=r.run_id
    JOIN agent_context_bindings b ON b.assembly_id=c.task_context_id AND b.run_id=r.run_id
    JOIN agent_context_snapshots s ON s.source_ref=b.source_ref AND s.run_id=r.run_id
    WHERE r.id=NEW.ready_id AND r.run_id=NEW.run_id
    AND q.id=NEW.original_request_id AND c.task_context_id=NEW.original_context_id
    AND s.source_ref=NEW.original_snapshot_ref AND s.request_id=q.id
    AND NEW.id<>q.id AND NEW.id<>r.id
)
OR EXISTS (SELECT 1 FROM agent_role_requests WHERE id=NEW.id)
OR EXISTS (SELECT 1 FROM generic_context_assemblies WHERE assembly_id=NEW.id)
OR EXISTS (SELECT 1 FROM model_steps WHERE id=NEW.id OR request_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'Successor requires its distinct original ready and role context'); END;

CREATE TRIGGER compaction_successor_artifacts BEFORE INSERT ON compaction_successors
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.input_ref AND run_id=NEW.run_id
    AND kind='compaction_replacement_input' AND classification='restricted_raw')
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.evaluation_ref AND run_id=NEW.run_id
    AND kind='compaction_replacement_evaluation' AND classification='restricted_raw')
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.manifest_ref AND run_id=NEW.run_id
    AND kind='compaction_successor_manifest' AND classification='restricted_raw')
OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.assembly_ref AND run_id=NEW.run_id
    AND kind='compaction_successor_assembly' AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT,'Successor requires its original restricted artifacts'); END;

CREATE TRIGGER immutable_compaction_successor BEFORE UPDATE ON compaction_successors
BEGIN SELECT RAISE(ABORT,'Compaction successor is immutable'); END;
CREATE TRIGGER retained_compaction_successor BEFORE DELETE ON compaction_successors
BEGIN SELECT RAISE(ABORT,'Compaction successor is retained'); END;
