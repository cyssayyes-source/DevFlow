ALTER TABLE runs ADD COLUMN recovery_reason TEXT;
ALTER TABLE runs ADD COLUMN result_message_id TEXT REFERENCES messages(id);

CREATE TRIGGER run_result_pointer BEFORE UPDATE OF result_message_id ON runs
WHEN NEW.result_message_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM messages WHERE id=NEW.result_message_id AND run_id=NEW.id
    AND usage_class='run_result' AND status='final' AND role='assistant'
)
BEGIN SELECT RAISE(ABORT, 'Run result must be its committed formal message'); END;

CREATE TRIGGER immutable_run_result_pointer BEFORE UPDATE OF result_message_id ON runs
WHEN OLD.result_message_id IS NOT NULL AND NEW.result_message_id IS NOT OLD.result_message_id
BEGIN SELECT RAISE(ABORT, 'Formal result pointer is immutable'); END;

CREATE TABLE backend_lifecycle_evidence (
    id TEXT PRIMARY KEY NOT NULL,
    instance_id TEXT NOT NULL,
    request_id TEXT,
    kind TEXT NOT NULL CHECK(kind IN ('startup','shutdown')),
    document TEXT NOT NULL CHECK(json_valid(document)),
    recorded_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER immutable_backend_lifecycle_evidence BEFORE UPDATE ON backend_lifecycle_evidence
BEGIN SELECT RAISE(ABORT, 'Lifecycle evidence is immutable'); END;
CREATE TRIGGER retained_backend_lifecycle_evidence BEFORE DELETE ON backend_lifecycle_evidence
BEGIN SELECT RAISE(ABORT, 'Lifecycle evidence is retained'); END;
