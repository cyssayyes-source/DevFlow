CREATE TABLE context_source_versions_next (
    run_id TEXT NOT NULL REFERENCES runs(id),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 128),
    validity_version INTEGER NOT NULL CHECK(validity_version BETWEEN 1 AND 9007199254740991),
    kind TEXT NOT NULL CHECK(kind IN ('artifact','trigger','input','formal_result','historical_user')),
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
INSERT INTO context_source_versions_next SELECT * FROM context_source_versions;
DROP TABLE context_source_versions;
ALTER TABLE context_source_versions_next RENAME TO context_source_versions;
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
