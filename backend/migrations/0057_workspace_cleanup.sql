CREATE TABLE protection_cleanups (
    operation_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'started' CHECK(status IN ('started','completed','failed')),
    error_code TEXT,
    CHECK((status='started') = (finished_at IS NULL)),
    CHECK((status='failed') = (error_code IS NOT NULL))
) STRICT;

CREATE TABLE protection_pending_refs (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    checkpoint_id TEXT NOT NULL,
    PRIMARY KEY(workspace_id, checkpoint_id)
) STRICT;
