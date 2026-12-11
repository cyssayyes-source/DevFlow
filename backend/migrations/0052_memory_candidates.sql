-- Candidate bodies are retained only until review.
CREATE VIEW memory_terminal_run_sources AS
SELECT r.workspace_id, r.id AS run_id, e.seq AS event_seq, e.run_version AS event_version,
       r.status AS run_status, r.validation_status, r.finished_at,
       m.id AS result_message_id, m.version AS result_version, m.content_hash AS result_sha256
FROM runs r JOIN run_events e ON e.run_id=r.id
JOIN messages m ON m.id=r.result_message_id AND m.run_id=r.id
WHERE r.status IN ('succeeded', 'failed', 'cancelled')
  AND e.type='run.finished' AND e.schema_version=2 AND e.run_version<=r.version
  AND json_extract(e.payload, '$.status')=r.status
  AND json_extract(e.payload, '$.finished_at')=r.finished_at
  AND json_extract(e.payload, '$.validation_status')=r.validation_status
  AND json_extract(e.payload, '$.result_message_id')=m.id
  AND m.status='final' AND m.usage_class='run_result' AND m.content_hash IS NOT NULL;

CREATE TABLE memory_candidates (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id) BETWEEN 1 AND 128),
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL CHECK(event_seq > 0),
    event_version INTEGER NOT NULL CHECK(event_version > 0),
    run_status TEXT NOT NULL CHECK(run_status IN ('succeeded', 'failed', 'cancelled')),
    validation_status TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    result_message_id TEXT NOT NULL,
    result_version INTEGER NOT NULL CHECK(result_version > 0),
    result_sha256 TEXT NOT NULL CHECK(length(result_sha256)=64 AND result_sha256 NOT GLOB '*[^0-9a-f]*'),
    event_sha256 TEXT NOT NULL CHECK(length(event_sha256)=64 AND event_sha256 NOT GLOB '*[^0-9a-f]*'),
    workspace_sha256 TEXT NOT NULL CHECK(length(workspace_sha256)=64 AND workspace_sha256 NOT GLOB '*[^0-9a-f]*'),
    policy_version INTEGER NOT NULL CHECK(policy_version=1),
    proposal_sha256 TEXT NOT NULL CHECK(length(proposal_sha256)=64 AND proposal_sha256 NOT GLOB '*[^0-9a-f]*'),
    title TEXT CHECK(length(title) BETWEEN 1 AND 256),
    content TEXT CHECK(length(content) BETWEEN 1 AND 4096),
    keywords TEXT CHECK(length(keywords)<=512),
    applies_when TEXT CHECK(length(applies_when)<=1024),
    expires_at TEXT,
    related_id TEXT,
    related_revision INTEGER CHECK(related_revision > 0),
    review_kind TEXT NOT NULL CHECK(review_kind IN ('add', 'duplicate', 'conflict')),
    status TEXT NOT NULL CHECK(status IN ('candidate', 'accepted', 'revoked')),
    memory_id TEXT,
    memory_revision INTEGER CHECK(memory_revision > 0),
    created_at TEXT NOT NULL,
    UNIQUE(workspace_id, run_id, policy_version),
    FOREIGN KEY(run_id, workspace_id) REFERENCES runs(id, workspace_id),
    FOREIGN KEY(run_id, event_seq) REFERENCES run_events(run_id, seq),
    CHECK((related_id IS NULL)=(related_revision IS NULL)),
    CHECK((review_kind='add')=(related_id IS NULL)),
    CHECK((memory_id IS NULL)=(memory_revision IS NULL)),
    CHECK((status='candidate' AND title IS NOT NULL AND content IS NOT NULL
               AND keywords IS NOT NULL AND applies_when IS NOT NULL)
       OR (status<>'candidate' AND title IS NULL AND content IS NULL
               AND keywords IS NULL AND applies_when IS NULL AND expires_at IS NULL)),
    CHECK((status='accepted')=(memory_id IS NOT NULL))
) STRICT;

CREATE INDEX memory_candidates_pending ON memory_candidates(workspace_id, created_at, id)
    WHERE status='candidate';
CREATE INDEX memory_candidates_related ON memory_candidates(workspace_id, related_id)
    WHERE status='candidate' AND related_id IS NOT NULL;
CREATE UNIQUE INDEX memory_candidates_origin ON memory_candidates(workspace_id, memory_id, memory_revision)
    WHERE memory_id IS NOT NULL;
CREATE INDEX memory_active_titles ON memory_records(scope_type, scope_id, kind, title COLLATE NOCASE)
    WHERE status='active';

CREATE TRIGGER memory_candidate_resolution BEFORE UPDATE ON memory_candidates
WHEN OLD.status<>'candidate' OR NEW.status NOT IN ('accepted', 'revoked')
BEGIN SELECT RAISE(ABORT, 'Invalid memory candidate transition'); END;

CREATE TRIGGER memory_candidate_immutable_proposal
BEFORE UPDATE OF id, workspace_id, run_id, event_seq, event_version, run_status, validation_status,
    finished_at, result_message_id, result_version, result_sha256, event_sha256, workspace_sha256,
    policy_version, proposal_sha256, related_id, related_revision, review_kind, created_at
ON memory_candidates
BEGIN SELECT RAISE(ABORT, 'Memory proposal provenance is immutable'); END;

CREATE TRIGGER memory_candidates_retire_on_forget AFTER INSERT ON memory_tombstones
WHEN NEW.scope_type='workspace'
BEGIN
    UPDATE memory_candidates
    SET status='revoked', title=NULL, content=NULL, keywords=NULL, applies_when=NULL, expires_at=NULL
    WHERE workspace_id=NEW.scope_id AND related_id=NEW.memory_id AND status='candidate';
END;
