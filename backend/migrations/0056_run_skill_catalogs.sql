CREATE TABLE run_skill_catalogs (
    run_id TEXT PRIMARY KEY REFERENCES runs(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL UNIQUE REFERENCES artifacts(id),
    content_hash TEXT NOT NULL CHECK(length(content_hash) = 64),
    created_at TEXT NOT NULL
) STRICT;
