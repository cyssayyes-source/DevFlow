CREATE TABLE protection_repositories (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id),
    root_identity TEXT NOT NULL,
    format_version INTEGER NOT NULL CHECK(format_version = 1)
) STRICT;

CREATE TABLE protection_tasks (
    run_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES protection_repositories(workspace_id),
    created_at TEXT NOT NULL,
    protection_error TEXT,
    FOREIGN KEY(run_id, workspace_id) REFERENCES runs(id, workspace_id)
) STRICT;

CREATE TABLE protection_checkpoints (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES protection_tasks(run_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 99),
    phase TEXT NOT NULL CHECK(phase IN ('baseline','before','after','terminal','rollback')),
    call_id TEXT REFERENCES tool_calls(id),
    backend TEXT NOT NULL CHECK(backend IN ('git','snapshot')),
    revision TEXT,
    created_at TEXT NOT NULL,
    exclusions TEXT NOT NULL CHECK(json_valid(exclusions)),
    UNIQUE(run_id, ordinal)
) STRICT;

CREATE UNIQUE INDEX protection_checkpoint_phase ON protection_checkpoints(run_id, phase, ifnull(call_id, ''))
WHERE phase <> 'rollback';

CREATE TABLE protection_file_states (
    checkpoint_id TEXT NOT NULL REFERENCES protection_checkpoints(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
    size INTEGER NOT NULL CHECK(size >= 0),
    object_id TEXT NOT NULL,
    file_identity TEXT NOT NULL,
    parent_identity TEXT NOT NULL,
    PRIMARY KEY(checkpoint_id, path COLLATE NOCASE)
) STRICT;

CREATE TABLE protection_rollbacks (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES protection_tasks(run_id) ON DELETE CASCADE,
    target_id TEXT NOT NULL REFERENCES protection_checkpoints(id),
    status TEXT NOT NULL CHECK(status IN ('started','completed','unknown')),
    result TEXT CHECK(result IS NULL OR json_valid(result))
) STRICT;

CREATE TABLE protection_maintenance (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id),
    operation_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('rollback','cleanup'))
) STRICT;

CREATE TRIGGER protection_blocks_run_claim BEFORE INSERT ON workspace_claims
WHEN EXISTS (SELECT 1 FROM protection_maintenance WHERE workspace_id=NEW.workspace_id)
BEGIN SELECT RAISE(ABORT, 'Workspace protection operation in progress'); END;

CREATE TRIGGER protection_excludes_run_claim BEFORE INSERT ON protection_maintenance
WHEN EXISTS (SELECT 1 FROM workspace_claims WHERE workspace_id=NEW.workspace_id)
BEGIN SELECT RAISE(ABORT, 'Workspace has an active run'); END;
