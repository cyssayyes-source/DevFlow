CREATE TABLE catalog_artifacts (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id) BETWEEN 1 AND 128),
    owner_id TEXT NOT NULL CHECK(length(owner_id) BETWEEN 1 AND 128),
    content_hash TEXT NOT NULL CHECK(length(content_hash) = 64 AND content_hash NOT GLOB '*[^0-9a-f]*'),
    size INTEGER NOT NULL CHECK(size BETWEEN 0 AND 1048576),
    classification TEXT NOT NULL CHECK(classification IN ('restricted_raw', 'redacted_projection')),
    created_at TEXT NOT NULL,
    UNIQUE(id, owner_id)
) STRICT;

CREATE TRIGGER immutable_catalog_artifact BEFORE UPDATE ON catalog_artifacts
BEGIN
    SELECT RAISE(ABORT, 'Catalog artifact registration is immutable');
END;

CREATE TABLE tool_definitions (
    tool_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 9007199254740991),
    owner_id TEXT NOT NULL,
    definition_digest TEXT NOT NULL CHECK(length(definition_digest) = 64),
    definition_artifact_id TEXT NOT NULL,
    tool_ref TEXT NOT NULL CHECK(json_valid(tool_ref)),
    definition TEXT NOT NULL CHECK(json_valid(definition)),
    created_at TEXT NOT NULL,
    PRIMARY KEY(tool_id, version),
    UNIQUE(tool_id, version, owner_id),
    FOREIGN KEY(definition_artifact_id, owner_id) REFERENCES catalog_artifacts(id, owner_id)
) STRICT;

CREATE TRIGGER immutable_tool_definition BEFORE UPDATE ON tool_definitions
BEGIN
    SELECT RAISE(ABORT, 'Tool definitions are immutable');
END;

CREATE TRIGGER retained_tool_definition BEFORE DELETE ON tool_definitions
BEGIN
    SELECT RAISE(ABORT, 'Tool definition history is retained');
END;

CREATE TABLE tool_definition_artifacts (
    tool_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    owner_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    PRIMARY KEY(tool_id, version, artifact_id),
    FOREIGN KEY(tool_id, version, owner_id) REFERENCES tool_definitions(tool_id, version, owner_id),
    FOREIGN KEY(artifact_id, owner_id) REFERENCES catalog_artifacts(id, owner_id)
) STRICT;

CREATE TRIGGER immutable_tool_definition_artifact BEFORE UPDATE ON tool_definition_artifacts
BEGIN
    SELECT RAISE(ABORT, 'Tool definition artifact references are immutable');
END;

CREATE TRIGGER retained_tool_definition_artifact BEFORE DELETE ON tool_definition_artifacts
BEGIN
    SELECT RAISE(ABORT, 'Tool definition artifact references are retained');
END;

CREATE TABLE tool_availability (
    tool_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    owner_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('enabled', 'disabled', 'revoked', 'unavailable')),
    revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    evidence_artifact_id TEXT NOT NULL,
    evidence_ref TEXT NOT NULL CHECK(json_valid(evidence_ref)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(tool_id, version),
    FOREIGN KEY(tool_id, version, owner_id) REFERENCES tool_definitions(tool_id, version, owner_id),
    FOREIGN KEY(evidence_artifact_id, owner_id) REFERENCES catalog_artifacts(id, owner_id)
) STRICT;

CREATE TRIGGER guarded_tool_availability BEFORE UPDATE ON tool_availability
WHEN NEW.tool_id <> OLD.tool_id OR NEW.version <> OLD.version OR NEW.owner_id <> OLD.owner_id
    OR NEW.revision <> OLD.revision + 1 OR OLD.status = 'revoked'
BEGIN
    SELECT RAISE(ABORT, 'Tool availability cannot regress or revive a revoked version');
END;

CREATE TRIGGER retained_tool_availability BEFORE DELETE ON tool_availability
BEGIN
    SELECT RAISE(ABORT, 'Tool availability history is retained');
END;

CREATE TABLE tool_availability_audit (
    tool_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    owner_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision BETWEEN 1 AND 9007199254740991),
    status TEXT NOT NULL CHECK(status IN ('enabled', 'disabled', 'revoked', 'unavailable')),
    evidence_artifact_id TEXT NOT NULL,
    evidence_ref TEXT NOT NULL CHECK(json_valid(evidence_ref)),
    occurred_at TEXT NOT NULL,
    PRIMARY KEY(tool_id, version, revision),
    FOREIGN KEY(tool_id, version, owner_id) REFERENCES tool_definitions(tool_id, version, owner_id),
    FOREIGN KEY(evidence_artifact_id, owner_id) REFERENCES catalog_artifacts(id, owner_id)
) STRICT;

CREATE TRIGGER immutable_tool_availability_audit BEFORE UPDATE ON tool_availability_audit
BEGIN
    SELECT RAISE(ABORT, 'Tool availability audit is immutable');
END;

CREATE TRIGGER retained_tool_availability_audit BEFORE DELETE ON tool_availability_audit
BEGIN
    SELECT RAISE(ABORT, 'Tool availability audit is retained');
END;
