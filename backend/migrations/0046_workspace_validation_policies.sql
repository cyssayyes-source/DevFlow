CREATE TABLE workspace_validation_policies (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 9007199254740991),
    document TEXT NOT NULL CHECK(json_valid(document) AND json_type(document)='object'),
    policy_hash TEXT NOT NULL CHECK(length(policy_hash)=64 AND policy_hash NOT GLOB '*[^0-9a-f]*'),
    created_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id,version)
) STRICT;

CREATE TABLE run_validation_policies (
    run_id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL,
    policy_version INTEGER,
    document TEXT NOT NULL CHECK(json_valid(document) AND json_type(document)='object'),
    policy_hash TEXT NOT NULL CHECK(length(policy_hash)=64 AND policy_hash NOT GLOB '*[^0-9a-f]*'),
    requirements_ref TEXT REFERENCES artifacts(id),
    frozen_at TEXT NOT NULL,
    FOREIGN KEY(run_id,workspace_id) REFERENCES runs(id,workspace_id),
    FOREIGN KEY(workspace_id,policy_version) REFERENCES workspace_validation_policies(workspace_id,version)
) STRICT;

INSERT INTO run_validation_policies
SELECT id,workspace_id,NULL,'{"profile":"devflow.workspace-validation-policy.v1","scopes":[]}',
       '7b9ca4c11b91b572dad7499d1ade188c9e7f81ac4fc4921d12a4fe7571f6c82c',NULL,created_at
FROM runs;

ALTER TABLE runs ADD COLUMN validation_status TEXT NOT NULL DEFAULT 'not_run'
    CHECK(validation_status IN ('not_run','passed','failed','inconclusive'));

CREATE TABLE run_validation_assessments (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES runs(id),
    assessment_ref TEXT NOT NULL REFERENCES artifacts(id),
    validation_status TEXT NOT NULL CHECK(validation_status IN ('not_run','passed')),
    policy_hash TEXT CHECK(policy_hash IS NULL OR (length(policy_hash)=64 AND policy_hash NOT GLOB '*[^0-9a-f]*')),
    completed_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER immutable_workspace_validation_policy BEFORE UPDATE ON workspace_validation_policies
BEGIN SELECT RAISE(ABORT,'Workspace validation policy history is immutable'); END;
CREATE TRIGGER retained_workspace_validation_policy BEFORE DELETE ON workspace_validation_policies
BEGIN SELECT RAISE(ABORT,'Workspace validation policy history is retained'); END;
CREATE TRIGGER immutable_run_validation_policy BEFORE UPDATE ON run_validation_policies
BEGIN SELECT RAISE(ABORT,'Run validation policy is immutable'); END;
CREATE TRIGGER retained_run_validation_policy BEFORE DELETE ON run_validation_policies
BEGIN SELECT RAISE(ABORT,'Run validation policy is retained'); END;
CREATE TRIGGER immutable_run_validation_assessment BEFORE UPDATE ON run_validation_assessments
BEGIN SELECT RAISE(ABORT,'Terminal validation assessment is immutable'); END;
CREATE TRIGGER retained_run_validation_assessment BEFORE DELETE ON run_validation_assessments
BEGIN SELECT RAISE(ABORT,'Terminal validation assessment is retained'); END;

CREATE TRIGGER validation_policy_freeze_origin BEFORE INSERT ON run_validation_policies
WHEN NOT EXISTS (
    SELECT 1 FROM runs r WHERE r.id=NEW.run_id AND r.workspace_id=NEW.workspace_id
    AND r.status='queued' AND r.execution_epoch=0
) OR (NEW.policy_version IS NULL AND (NEW.document<>'{"profile":"devflow.workspace-validation-policy.v1","scopes":[]}'
    OR NEW.policy_hash<>'7b9ca4c11b91b572dad7499d1ade188c9e7f81ac4fc4921d12a4fe7571f6c82c'
    OR NEW.requirements_ref IS NOT NULL))
OR (NEW.policy_version IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM workspace_validation_policies p WHERE p.workspace_id=NEW.workspace_id
    AND p.version=NEW.policy_version AND p.document=NEW.document AND p.policy_hash=NEW.policy_hash
)) OR ((json_array_length(NEW.document,'$.scopes')>0) <> (NEW.requirements_ref IS NOT NULL))
OR (NEW.requirements_ref IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM artifacts a WHERE a.id=NEW.requirements_ref AND a.run_id=NEW.run_id
    AND a.classification='restricted_raw' AND a.kind='validation_requirements'
))
BEGIN SELECT RAISE(ABORT,'Validation selection requires its new Run and original policy'); END;

CREATE TRIGGER validation_assessment_original BEFORE INSERT ON run_validation_assessments
WHEN NOT EXISTS (
    SELECT 1 FROM artifacts a WHERE a.id=NEW.assessment_ref AND a.run_id=NEW.run_id
    AND a.classification='restricted_raw' AND a.kind='run_validation_assessment'
) OR (NEW.policy_hash IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM run_validation_policies f WHERE f.run_id=NEW.run_id AND f.policy_hash=NEW.policy_hash
))
BEGIN SELECT RAISE(ABORT,'Terminal validation assessment requires original artifacts and selection'); END;
