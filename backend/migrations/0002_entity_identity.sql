CREATE TRIGGER immutable_workspace_identity
BEFORE UPDATE OF id, canonical_root, root_identity ON workspaces
WHEN NEW.id <> OLD.id OR NEW.canonical_root <> OLD.canonical_root OR NEW.root_identity <> OLD.root_identity
BEGIN
    SELECT RAISE(ABORT, 'Workspace identity is immutable');
END;

CREATE TRIGGER immutable_session_workspace
BEFORE UPDATE OF id, workspace_id ON sessions
WHEN NEW.id <> OLD.id OR NEW.workspace_id <> OLD.workspace_id
BEGIN
    SELECT RAISE(ABORT, 'Session workspace is immutable');
END;
