-- Explicit cross-run memory and its derived full-text index.
CREATE TABLE memory_records (
    ordinal INTEGER PRIMARY KEY,
    memory_id TEXT NOT NULL CHECK(length(memory_id) BETWEEN 1 AND 128),
    revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
    kind TEXT NOT NULL CHECK(kind IN ('user_preference', 'project_convention', 'task_experience')),
    scope_type TEXT NOT NULL CHECK(scope_type IN ('user', 'workspace')),
    scope_id TEXT NOT NULL CHECK(length(scope_id) BETWEEN 1 AND 128),
    workspace_id TEXT GENERATED ALWAYS AS (
        CASE WHEN scope_type = 'workspace' THEN scope_id END
    ) STORED REFERENCES workspaces(id) ON DELETE CASCADE,
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 256),
    content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 4096),
    content_sha256 TEXT NOT NULL
        CHECK(length(content_sha256) = 64 AND content_sha256 NOT GLOB '*[^0-9a-f]*'),
    keywords TEXT NOT NULL CHECK(length(keywords) <= 512),
    applies_when TEXT NOT NULL CHECK(length(applies_when) <= 1024),
    source_kind TEXT NOT NULL CHECK(source_kind = 'user_request'),
    source_ref TEXT NOT NULL CHECK(source_ref = memory_id || ':' || revision),
    source_sha256 TEXT NOT NULL
        CHECK(length(source_sha256) = 64 AND source_sha256 NOT GLOB '*[^0-9a-f]*'),
    evidence_class TEXT NOT NULL CHECK(evidence_class = 'user_asserted'),
    status TEXT NOT NULL CHECK(status IN ('active', 'superseded', 'revoked')),
    validity_version INTEGER NOT NULL CHECK(validity_version BETWEEN 1 AND 9007199254740991),
    verified_at TEXT,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(memory_id, revision)
) STRICT;

CREATE UNIQUE INDEX memory_one_active_revision ON memory_records(memory_id) WHERE status = 'active';
CREATE INDEX memory_records_by_scope
    ON memory_records(scope_type, scope_id, updated_at DESC, memory_id, revision DESC);
CREATE INDEX memory_records_by_workspace ON memory_records(workspace_id);

CREATE TABLE memory_scope_settings (
    scope_type TEXT NOT NULL CHECK(scope_type IN ('user', 'workspace')),
    scope_id TEXT NOT NULL CHECK(length(scope_id) BETWEEN 1 AND 128),
    workspace_id TEXT GENERATED ALWAYS AS (
        CASE WHEN scope_type = 'workspace' THEN scope_id END
    ) STORED REFERENCES workspaces(id) ON DELETE CASCADE,
    recall_enabled INTEGER NOT NULL CHECK(recall_enabled IN (0, 1)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(scope_type, scope_id)
) STRICT;
CREATE INDEX memory_settings_by_workspace ON memory_scope_settings(workspace_id);

CREATE TABLE memory_tombstones (
    memory_id TEXT PRIMARY KEY NOT NULL CHECK(length(memory_id) BETWEEN 1 AND 128),
    scope_type TEXT NOT NULL CHECK(scope_type IN ('user', 'workspace')),
    scope_id TEXT NOT NULL CHECK(length(scope_id) BETWEEN 1 AND 128),
    forgotten_at TEXT NOT NULL
) STRICT;

CREATE VIRTUAL TABLE memory_records_fts USING fts5(title, content, keywords, tokenize = 'unicode61');

CREATE TRIGGER memory_revision_origin BEFORE INSERT ON memory_records
WHEN EXISTS (SELECT 1 FROM memory_tombstones WHERE memory_id=NEW.memory_id)
 OR (NEW.revision=1 AND EXISTS (SELECT 1 FROM memory_records WHERE memory_id=NEW.memory_id))
 OR (NEW.revision>1 AND NOT EXISTS (
    SELECT 1 FROM memory_records WHERE memory_id=NEW.memory_id AND revision=NEW.revision-1
        AND scope_type=NEW.scope_type AND scope_id=NEW.scope_id AND kind=NEW.kind AND status='superseded'
 ))
 OR NEW.status<>'active'
BEGIN SELECT RAISE(ABORT, 'Invalid memory revision origin'); END;

CREATE TRIGGER memory_immutable_revision
BEFORE UPDATE OF ordinal, memory_id, revision, schema_version, kind, scope_type, scope_id, title,
    content, content_sha256, keywords, applies_when, source_kind, source_ref, source_sha256,
    evidence_class, verified_at, expires_at, created_at ON memory_records
BEGIN SELECT RAISE(ABORT, 'Memory revision is immutable'); END;

CREATE TRIGGER memory_status_transition BEFORE UPDATE ON memory_records
WHEN OLD.status<>'active' OR NEW.status NOT IN ('superseded', 'revoked')
 OR NEW.validity_version<>OLD.validity_version+1
BEGIN SELECT RAISE(ABORT, 'Invalid memory status transition'); END;

CREATE TRIGGER memory_fts_insert AFTER INSERT ON memory_records
BEGIN
    INSERT INTO memory_records_fts(memory_records_fts, rank)
    SELECT 'secure-delete', 1 WHERE NOT EXISTS (
        SELECT 1 FROM memory_records_fts_config WHERE k='secure-delete' AND v=1
    );
    INSERT INTO memory_records_fts(rowid, title, content, keywords)
    VALUES (NEW.ordinal, NEW.title, NEW.content, NEW.keywords);
END;

CREATE TRIGGER memory_fts_retire AFTER UPDATE OF status ON memory_records
BEGIN DELETE FROM memory_records_fts WHERE rowid=OLD.ordinal; END;

CREATE TRIGGER memory_fts_delete AFTER DELETE ON memory_records
BEGIN DELETE FROM memory_records_fts WHERE rowid=OLD.ordinal; END;
