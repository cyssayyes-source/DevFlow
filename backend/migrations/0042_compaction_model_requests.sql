CREATE TABLE compaction_model_requests (
    id TEXT PRIMARY KEY NOT NULL REFERENCES compaction_contexts(assembly_id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    task_request_id TEXT NOT NULL REFERENCES agent_role_requests(id),
    identity TEXT NOT NULL CHECK(json_valid(identity)),
    origin TEXT NOT NULL CHECK(json_valid(origin)),
    request TEXT NOT NULL CHECK(json_valid(request)),
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL,
    UNIQUE(run_id,task_request_id)
) STRICT;

CREATE TRIGGER compaction_model_request_binding BEFORE INSERT ON compaction_model_requests
WHEN NOT EXISTS (SELECT 1 FROM compaction_contexts c
    JOIN generic_context_assemblies a ON a.assembly_id=c.assembly_id
    JOIN agent_role_requests r ON r.id=c.task_request_id
    WHERE c.assembly_id=NEW.id AND c.run_id=NEW.run_id
    AND c.task_request_id=NEW.task_request_id AND a.run_id=NEW.run_id
    AND r.run_id=NEW.run_id AND r.identity=NEW.identity
    AND a.identity=NEW.identity
    AND json_extract(NEW.request,'$.schema_version') IS 1
    AND json_extract(NEW.request,'$.type') IS 'ModelRoleRequest'
    AND json_extract(NEW.request,'$.value.request_id') IS NEW.id
    AND json_extract(NEW.request,'$.value.role') IS 'compactor'
    AND json_extract(NEW.request,'$.value.purpose_ref') IS json_extract(c.binding,'$.original.selection_id'))
BEGIN SELECT RAISE(ABORT,'Compactor request requires its original context and task'); END;
CREATE TRIGGER immutable_compaction_model_request BEFORE UPDATE ON compaction_model_requests
BEGIN SELECT RAISE(ABORT,'Compactor request is immutable'); END;
CREATE TRIGGER retained_compaction_model_request BEFORE DELETE ON compaction_model_requests
BEGIN SELECT RAISE(ABORT,'Compactor request is retained'); END;
