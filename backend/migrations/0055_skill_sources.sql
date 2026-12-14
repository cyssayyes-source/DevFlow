CREATE TABLE skill_sources (
    source_id TEXT PRIMARY KEY CHECK(length(source_id) BETWEEN 1 AND 64),
    scope TEXT NOT NULL CHECK(scope IN ('user','workspace')),
    workspace_id TEXT REFERENCES workspaces(id),
    root_path TEXT NOT NULL CHECK(length(root_path) BETWEEN 1 AND 32767),
    root_identity TEXT NOT NULL CHECK(length(root_identity) BETWEEN 3 AND 64),
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    config_version INTEGER NOT NULL CHECK(config_version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK((scope = 'user' AND workspace_id IS NULL) OR
          (scope = 'workspace' AND workspace_id IS NOT NULL))
) STRICT;

CREATE INDEX skill_sources_enabled_scope
    ON skill_sources(scope, workspace_id, enabled, source_id);
