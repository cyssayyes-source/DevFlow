CREATE UNIQUE INDEX runs_by_session_identity ON runs(id, session_id);

CREATE TABLE messages (
    ordinal INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE CHECK(length(id) BETWEEN 1 AND 128),
    session_id TEXT NOT NULL REFERENCES sessions(id),
    run_id TEXT,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    status TEXT NOT NULL CHECK(status IN ('draft', 'final', 'partial')),
    version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 9007199254740991),
    content TEXT,
    content_ref TEXT,
    content_hash TEXT CHECK(content_hash IS NULL OR
        (length(content_hash) = 64 AND content_hash NOT GLOB '*[^0-9a-f]*')),
    content_offset INTEGER NOT NULL CHECK(content_offset BETWEEN 0 AND 9007199254740991),
    partial_reason TEXT,
    created_at TEXT NOT NULL,
    source_model_step_id TEXT,
    source_attempt_id TEXT,
    source_input_entry_id TEXT,
    based_input_seq INTEGER CHECK(based_input_seq BETWEEN 0 AND 9007199254740991),
    context_revision INTEGER CHECK(context_revision BETWEEN 0 AND 9007199254740991),
    usage_class TEXT NOT NULL CHECK(usage_class IN ('process', 'run_result', 'superseded')),
    superseded_reason TEXT,
    UNIQUE(id, run_id),
    FOREIGN KEY(run_id, session_id) REFERENCES runs(id, session_id),
    FOREIGN KEY(content_ref, run_id) REFERENCES artifacts(id, run_id),
    CHECK((content IS NOT NULL AND content_ref IS NULL) OR
          (content IS NULL AND content_ref IS NOT NULL AND content_hash IS NOT NULL AND run_id IS NOT NULL)),
    CHECK(status <> 'partial' OR (partial_reason IS NOT NULL AND length(partial_reason) BETWEEN 1 AND 4096)),
    CHECK(status = 'partial' OR partial_reason IS NULL),
    CHECK((based_input_seq IS NULL) = (context_revision IS NULL)),
    CHECK(run_id IS NULL OR (based_input_seq IS NOT NULL AND context_revision IS NOT NULL)),
    CHECK(run_id IS NOT NULL OR (role = 'user' AND usage_class = 'process')),
    CHECK(usage_class <> 'run_result' OR (role = 'assistant' AND status = 'final' AND run_id IS NOT NULL)),
    CHECK((usage_class = 'superseded' AND role = 'assistant' AND run_id IS NOT NULL
           AND superseded_reason IS NOT NULL AND length(superseded_reason) BETWEEN 1 AND 4096)
          OR (usage_class <> 'superseded' AND superseded_reason IS NULL))
) STRICT;

CREATE INDEX messages_by_session ON messages(session_id, ordinal);
CREATE INDEX messages_by_run ON messages(run_id, ordinal);
CREATE UNIQUE INDEX one_result_message_per_run ON messages(run_id) WHERE usage_class = 'run_result';

-- A4/A5 must replace this guard with real source ownership constraints.
CREATE TRIGGER reject_unverified_message_source BEFORE INSERT ON messages
WHEN NEW.source_model_step_id IS NOT NULL OR NEW.source_attempt_id IS NOT NULL
    OR NEW.source_input_entry_id IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'Message source ledger is not available');
END;

CREATE TRIGGER message_projection_on_insert BEFORE INSERT ON messages
WHEN NEW.content_ref IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM artifacts WHERE id = NEW.content_ref AND run_id = NEW.run_id
    AND classification = 'redacted_projection' AND content_hash = NEW.content_hash
    AND size >= NEW.content_offset
)
BEGIN
    SELECT RAISE(ABORT, 'Message requires its Run projection and hash');
END;

CREATE TRIGGER message_projection_on_update BEFORE UPDATE OF content_ref, content_hash, content_offset ON messages
WHEN NEW.content_ref IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM artifacts WHERE id = NEW.content_ref AND run_id = NEW.run_id
    AND classification = 'redacted_projection' AND content_hash = NEW.content_hash
    AND size >= NEW.content_offset
)
BEGIN
    SELECT RAISE(ABORT, 'Message requires its Run projection and hash');
END;

CREATE TRIGGER immutable_message_origin BEFORE UPDATE ON messages
WHEN NEW.ordinal <> OLD.ordinal OR NEW.id <> OLD.id OR NEW.session_id <> OLD.session_id
    OR NEW.run_id IS NOT OLD.run_id OR NEW.role <> OLD.role OR NEW.created_at <> OLD.created_at
    OR NEW.source_model_step_id IS NOT OLD.source_model_step_id
    OR NEW.source_attempt_id IS NOT OLD.source_attempt_id
    OR NEW.source_input_entry_id IS NOT OLD.source_input_entry_id
    OR NEW.based_input_seq IS NOT OLD.based_input_seq OR NEW.context_revision IS NOT OLD.context_revision
BEGIN
    SELECT RAISE(ABORT, 'Message source identity is immutable');
END;

CREATE TRIGGER message_version_step BEFORE UPDATE ON messages
WHEN NEW.version <> OLD.version + 1
BEGIN
    SELECT RAISE(ABORT, 'Message update requires the next version');
END;

CREATE TRIGGER immutable_complete_message_content BEFORE UPDATE ON messages
WHEN OLD.status <> 'draft' AND (NEW.content IS NOT OLD.content
    OR NEW.content_ref IS NOT OLD.content_ref OR NEW.content_hash IS NOT OLD.content_hash
    OR NEW.content_offset <> OLD.content_offset OR NEW.status <> OLD.status
    OR NEW.partial_reason IS NOT OLD.partial_reason)
BEGIN
    SELECT RAISE(ABORT, 'Complete message text cannot be replaced');
END;

CREATE TRIGGER irreversible_message_usage BEFORE UPDATE ON messages
WHEN (NEW.usage_class <> OLD.usage_class AND
      NOT (OLD.usage_class = 'process' AND NEW.usage_class = 'superseded'))
    OR (OLD.usage_class = 'superseded' AND NEW.superseded_reason IS NOT OLD.superseded_reason)
BEGIN
    SELECT RAISE(ABORT, 'Message usage cannot be promoted or restored');
END;
