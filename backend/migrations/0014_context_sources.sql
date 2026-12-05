CREATE TABLE context_source_versions (
    run_id TEXT NOT NULL REFERENCES runs(id),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 128),
    validity_version INTEGER NOT NULL CHECK(validity_version BETWEEN 1 AND 9007199254740991),
    kind TEXT NOT NULL CHECK(kind IN ('artifact','trigger','input','formal_result')),
    session_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    source_version INTEGER NOT NULL CHECK(source_version BETWEEN 1 AND 9007199254740991),
    content_hash TEXT NOT NULL CHECK(length(content_hash)=64 AND content_hash NOT GLOB '*[^0-9a-f]*'),
    status TEXT NOT NULL CHECK(status IN ('active','stale','superseded','deleted')),
    expires_at TEXT,
    facts TEXT NOT NULL CHECK(json_valid(facts)),
    reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 4096),
    actor TEXT NOT NULL CHECK(length(actor) BETWEEN 1 AND 128),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(run_id,source_id,validity_version),
    FOREIGN KEY(run_id,workspace_id) REFERENCES runs(id,workspace_id),
    FOREIGN KEY(run_id,session_id) REFERENCES runs(id,session_id)
) STRICT;

CREATE TRIGGER context_source_version_step BEFORE INSERT ON context_source_versions
WHEN NEW.validity_version <> 1 + coalesce((SELECT max(validity_version) FROM context_source_versions
    WHERE run_id=NEW.run_id AND source_id=NEW.source_id),0)
    OR (NEW.validity_version=1 AND NEW.status<>'active')
    OR (NEW.validity_version>1 AND (NEW.status='active' OR NOT EXISTS (
        SELECT 1 FROM context_source_versions p WHERE p.run_id=NEW.run_id AND p.source_id=NEW.source_id
        AND p.validity_version=NEW.validity_version-1 AND p.status='active'
        AND p.kind=NEW.kind AND p.session_id=NEW.session_id AND p.workspace_id=NEW.workspace_id
        AND p.source_version=NEW.source_version AND p.content_hash=NEW.content_hash
        AND p.facts=NEW.facts AND p.expires_at IS NEW.expires_at)))
BEGIN SELECT RAISE(ABORT, 'Source validity requires the next immutable CAS version'); END;

CREATE TRIGGER immutable_context_source BEFORE UPDATE ON context_source_versions
BEGIN SELECT RAISE(ABORT, 'Source validity history is immutable'); END;
CREATE TRIGGER retained_context_source BEFORE DELETE ON context_source_versions
BEGIN SELECT RAISE(ABORT, 'Source validity history is retained'); END;

CREATE TABLE context_assemblies (
    assembly_id TEXT PRIMARY KEY NOT NULL CHECK(length(assembly_id) BETWEEN 1 AND 256),
    run_id TEXT NOT NULL REFERENCES runs(id),
    identity TEXT NOT NULL CHECK(json_valid(identity)),
    context TEXT NOT NULL CHECK(json_valid(context)),
    source_guard TEXT NOT NULL CHECK(json_valid(source_guard)),
    manifest TEXT NOT NULL CHECK(json_valid(manifest)),
    input_ref TEXT NOT NULL,
    manifest_ref TEXT NOT NULL,
    assembly_ref TEXT NOT NULL,
    exposure_ref TEXT NOT NULL,
    input_hash TEXT NOT NULL CHECK(length(input_hash)=64),
    manifest_hash TEXT NOT NULL CHECK(length(manifest_hash)=64),
    assembly_hash TEXT NOT NULL CHECK(length(assembly_hash)=64),
    exposure_hash TEXT NOT NULL CHECK(length(exposure_hash)=64),
    created_at TEXT NOT NULL,
    FOREIGN KEY(input_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(manifest_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(assembly_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(exposure_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;

CREATE TRIGGER context_assembly_artifacts BEFORE INSERT ON context_assemblies
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.input_ref AND run_id=NEW.run_id
    AND classification='restricted_raw' AND content_hash=NEW.input_hash)
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.manifest_ref AND run_id=NEW.run_id
    AND classification='restricted_raw' AND content_hash=NEW.manifest_hash)
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.assembly_ref AND run_id=NEW.run_id
    AND classification='restricted_raw' AND content_hash=NEW.assembly_hash)
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.exposure_ref AND run_id=NEW.run_id
    AND classification='restricted_raw' AND content_hash=NEW.exposure_hash)
BEGIN SELECT RAISE(ABORT, 'Context assembly requires exact registered Run artifacts'); END;

CREATE TRIGGER immutable_context_assembly BEFORE UPDATE ON context_assemblies
BEGIN SELECT RAISE(ABORT, 'Context assembly is immutable'); END;
CREATE TRIGGER retained_context_assembly BEFORE DELETE ON context_assemblies
BEGIN SELECT RAISE(ABORT, 'Context assembly history is retained'); END;
