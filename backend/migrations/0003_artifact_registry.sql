CREATE TABLE artifacts (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id) BETWEEN 1 AND 128),
    run_id TEXT NOT NULL REFERENCES runs(id),
    kind TEXT NOT NULL CHECK(length(kind) BETWEEN 1 AND 128),
    content_hash TEXT NOT NULL CHECK(length(content_hash) = 64 AND content_hash NOT GLOB '*[^0-9a-f]*'),
    size INTEGER NOT NULL CHECK(size BETWEEN 0 AND 9007199254740991),
    created_at TEXT NOT NULL CHECK(length(created_at) > 0),
    classification TEXT NOT NULL CHECK(classification IN ('restricted_raw', 'redacted_projection')),
    source_artifact_id TEXT,
    projection_rule_version INTEGER,
    UNIQUE(id, run_id),
    FOREIGN KEY(source_artifact_id, run_id) REFERENCES artifacts(id, run_id),
    CHECK(
        (classification = 'restricted_raw' AND source_artifact_id IS NULL AND projection_rule_version IS NULL)
        OR
        (classification = 'redacted_projection' AND source_artifact_id IS NOT NULL
         AND source_artifact_id <> id AND projection_rule_version IS NOT NULL
         AND projection_rule_version BETWEEN 1 AND 9007199254740991)
    )
) STRICT;

CREATE INDEX artifacts_by_run ON artifacts(run_id, id);
CREATE INDEX artifacts_by_source ON artifacts(source_artifact_id);

CREATE TRIGGER artifact_projection_requires_raw_source BEFORE INSERT ON artifacts
WHEN NEW.classification = 'redacted_projection' AND NOT EXISTS (
    SELECT 1 FROM artifacts WHERE id = NEW.source_artifact_id
    AND run_id = NEW.run_id AND classification = 'restricted_raw'
)
BEGIN
    SELECT RAISE(ABORT, 'Artifact projection requires raw evidence from the same Run');
END;

CREATE TRIGGER immutable_artifact_registration BEFORE UPDATE ON artifacts
BEGIN
    SELECT RAISE(ABORT, 'Artifact registration is immutable');
END;
