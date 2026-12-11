-- The explicit file selection needed to re-observe a candidate's workspace version.
CREATE TABLE memory_candidate_files (
    candidate_id TEXT NOT NULL REFERENCES memory_candidates(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 7),
    path TEXT NOT NULL CHECK(length(path) BETWEEN 1 AND 240),
    PRIMARY KEY(candidate_id, ordinal),
    UNIQUE(candidate_id, path COLLATE NOCASE)
) STRICT;

CREATE TRIGGER memory_candidate_files_immutable BEFORE UPDATE ON memory_candidate_files
BEGIN SELECT RAISE(ABORT, 'Memory candidate file selection is immutable'); END;

CREATE TRIGGER memory_candidate_files_pending BEFORE INSERT ON memory_candidate_files
WHEN NOT EXISTS (SELECT 1 FROM memory_candidates WHERE id=NEW.candidate_id AND status='candidate')
BEGIN SELECT RAISE(ABORT, 'Memory candidate file selection requires a pending candidate'); END;

CREATE TRIGGER memory_candidate_files_retire AFTER UPDATE OF status ON memory_candidates
WHEN NEW.status='revoked'
BEGIN DELETE FROM memory_candidate_files WHERE candidate_id=NEW.id; END;

CREATE TRIGGER memory_candidate_files_forget AFTER INSERT ON memory_tombstones
WHEN NEW.scope_type='workspace'
BEGIN
    DELETE FROM memory_candidate_files
    WHERE candidate_id IN (
        SELECT id FROM memory_candidates WHERE workspace_id=NEW.scope_id AND memory_id=NEW.memory_id
    );
END;
