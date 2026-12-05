CREATE TABLE agent_context_snapshots (
    source_ref TEXT PRIMARY KEY NOT NULL REFERENCES artifacts(id),
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    request_id TEXT NOT NULL,
    identity TEXT NOT NULL CHECK(json_valid(identity)),
    role TEXT NOT NULL CHECK(role IN ('planner','actor','evaluator','reporter')),
    document TEXT NOT NULL CHECK(json_valid(document)),
    content_hash TEXT NOT NULL CHECK(length(content_hash)=64),
    created_at TEXT NOT NULL,
    UNIQUE(run_id,request_id)
) STRICT;
CREATE TABLE agent_context_bindings (
    assembly_id TEXT PRIMARY KEY NOT NULL REFERENCES generic_context_assemblies(assembly_id),
    source_ref TEXT NOT NULL UNIQUE REFERENCES agent_context_snapshots(source_ref),
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    basis TEXT NOT NULL CHECK(json_valid(basis)),
    created_at TEXT NOT NULL
) STRICT;
CREATE TRIGGER agent_context_snapshot_artifact BEFORE INSERT ON agent_context_snapshots
WHEN NOT EXISTS (SELECT 1 FROM artifacts a WHERE a.id=NEW.source_ref
    AND a.run_id=NEW.run_id AND a.kind='agent_context_snapshot'
    AND a.classification='restricted_raw' AND a.content_hash=NEW.content_hash)
BEGIN SELECT RAISE(ABORT,'Agent context requires its original registered artifact'); END;
CREATE TRIGGER agent_context_binding_owner BEFORE INSERT ON agent_context_bindings
WHEN NOT EXISTS (SELECT 1 FROM generic_context_assemblies a JOIN agent_context_snapshots s
    ON s.source_ref=NEW.source_ref WHERE a.assembly_id=NEW.assembly_id
    AND a.run_id=NEW.run_id AND s.run_id=NEW.run_id AND a.identity=s.identity
    AND json_extract(a.manifest,'$.role')=s.role)
BEGIN SELECT RAISE(ABORT,'Agent assembly must match its original role snapshot'); END;
CREATE TRIGGER immutable_agent_context_snapshot BEFORE UPDATE ON agent_context_snapshots
BEGIN SELECT RAISE(ABORT,'Agent context snapshot is immutable'); END;
CREATE TRIGGER retained_agent_context_snapshot BEFORE DELETE ON agent_context_snapshots
BEGIN SELECT RAISE(ABORT,'Agent context snapshot is retained'); END;
CREATE TRIGGER immutable_agent_context_binding BEFORE UPDATE ON agent_context_bindings
BEGIN SELECT RAISE(ABORT,'Agent context binding is immutable'); END;
CREATE TRIGGER retained_agent_context_binding BEFORE DELETE ON agent_context_bindings
BEGIN SELECT RAISE(ABORT,'Agent context binding is retained'); END;
