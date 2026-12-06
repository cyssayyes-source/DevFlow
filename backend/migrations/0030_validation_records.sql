CREATE TABLE validation_requests (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES process_plans(call_id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch>=1),
    scope_id TEXT NOT NULL,
    request_ref TEXT NOT NULL REFERENCES artifacts(id),
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    document TEXT NOT NULL CHECK(json_valid(document)),
    source_ref TEXT NOT NULL REFERENCES artifacts(id),
    requirements_ref TEXT NOT NULL REFERENCES artifacts(id),
    spec_digest TEXT NOT NULL CHECK(length(spec_digest)=64),
    supersedes_id TEXT REFERENCES validation_records(id),
    worker_id TEXT NOT NULL,
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE validation_precaptures (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES validation_requests(call_id),
    capture_id TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    reservation_id TEXT NOT NULL UNIQUE,
    documents TEXT NOT NULL CHECK(json_valid(documents) AND json_type(documents)='object'),
    capture_ref TEXT NOT NULL REFERENCES artifacts(id),
    captured_at TEXT NOT NULL
) STRICT;
CREATE TABLE validation_records (
    id TEXT PRIMARY KEY NOT NULL,
    call_id TEXT NOT NULL UNIQUE REFERENCES validation_precaptures(call_id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    capture_id TEXT NOT NULL REFERENCES validation_precaptures(capture_id),
    result_ref TEXT NOT NULL REFERENCES artifacts(id),
    observed_result TEXT NOT NULL CHECK(json_valid(observed_result)),
    documents TEXT NOT NULL CHECK(json_valid(documents) AND json_type(documents)='object'),
    validation_status TEXT NOT NULL CHECK(validation_status='inconclusive'),
    applicability TEXT NOT NULL CHECK(json_valid(applicability)),
    supersedes_id TEXT REFERENCES validation_records(id),
    completed_at TEXT NOT NULL
) STRICT;
CREATE TRIGGER validation_request_binding BEFORE INSERT ON validation_requests
WHEN NOT EXISTS (
    SELECT 1 FROM tool_calls c JOIN process_plans p ON p.call_id=c.id
    JOIN artifacts a ON a.id=NEW.request_ref JOIN artifacts s ON s.id=NEW.source_ref
    JOIN artifacts r ON r.id=NEW.requirements_ref
    WHERE c.id=NEW.call_id AND c.run_id=NEW.run_id AND c.execution_epoch=NEW.execution_epoch
    AND c.worker_id=NEW.worker_id AND c.status='planned' AND c.reservation_id IS NULL
    AND c.operation='execute_process' AND c.source_artifact_id=NEW.source_ref
    AND p.spec_digest=NEW.spec_digest AND a.run_id=c.run_id AND s.run_id=c.run_id AND r.run_id=c.run_id
    AND a.classification='restricted_raw' AND s.classification='restricted_raw' AND r.classification='restricted_raw'
    AND a.kind='validation_request' AND a.content_hash=NEW.request_hash
    AND json_extract(NEW.document,'$.options.call_id')=c.id
    AND json_extract(NEW.document,'$.options.identity.run_id')=c.run_id
    AND json_extract(NEW.document,'$.options.identity.execution_epoch')=c.execution_epoch
    AND json_extract(NEW.document,'$.options.request.selection.scope_id')=NEW.scope_id
    AND json_extract(NEW.document,'$.options.based_input_seq')=c.based_input_seq
    AND json_extract(NEW.document,'$.options.context_revision')=c.context_revision
    AND json_extract(NEW.document,'$.options.source_ref.artifact_id')=NEW.source_ref
    AND json_extract(NEW.document,'$.options.request.requirements_ref.artifact_id')=NEW.requirements_ref
    AND json_extract(NEW.document,'$.arguments')=json_extract(c.request,'$.arguments')
)
OR (NEW.supersedes_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM validation_records r JOIN validation_requests v ON v.call_id=r.call_id
    WHERE r.id=NEW.supersedes_id AND r.run_id=NEW.run_id AND v.scope_id=NEW.scope_id
    AND json_extract(v.document,'$.options.request.selection')=json_extract(NEW.document,'$.options.request.selection')
))
BEGIN SELECT RAISE(ABORT,'Validation request requires its original approved process specification'); END;
CREATE TRIGGER validation_precapture_binding BEFORE INSERT ON validation_precaptures
WHEN NOT EXISTS (
    SELECT 1 FROM validation_requests v JOIN tool_calls c ON c.id=v.call_id
    JOIN process_authorizations h ON h.call_id=c.id JOIN process_plans p ON p.call_id=c.id
    JOIN artifacts a ON a.id=NEW.capture_ref
    WHERE v.call_id=NEW.call_id AND c.status='started' AND v.request_hash=NEW.request_hash
    AND c.reservation_id=NEW.reservation_id AND p.reservation_id=NEW.reservation_id
    AND a.run_id=v.run_id AND a.classification='restricted_raw' AND a.kind='validation_precapture'
    AND json_extract(NEW.documents,'$.capture.reference.artifact_id')=a.id
)
OR NOT EXISTS (SELECT 1 FROM json_each(NEW.documents))
OR EXISTS (
    SELECT 1 FROM json_each(NEW.documents) d
    WHERE NOT EXISTS (
        SELECT 1 FROM artifacts a JOIN validation_requests v ON v.call_id=NEW.call_id
        WHERE a.id=json_extract(d.value,'$.reference.artifact_id') AND a.run_id=v.run_id
        AND a.classification='restricted_raw' AND a.kind=json_extract(d.value,'$.kind')
        AND a.content_hash=json_extract(d.value,'$.reference.sha256') AND a.size=json_extract(d.value,'$.reference.size_bytes')
    )
)
BEGIN SELECT RAISE(ABORT,'Validation precapture requires its reserved original and complete raw artifacts'); END;
CREATE TRIGGER validation_record_binding BEFORE INSERT ON validation_records
WHEN NOT EXISTS (
    SELECT 1 FROM validation_requests v JOIN validation_precaptures p ON p.call_id=v.call_id
    JOIN tool_calls c ON c.id=v.call_id JOIN artifacts a ON a.id=NEW.result_ref
    WHERE v.call_id=NEW.call_id AND v.run_id=NEW.run_id AND v.request_hash=NEW.request_hash
    AND p.capture_id=NEW.capture_id AND p.request_hash=NEW.request_hash AND c.status='started'
    AND a.run_id=NEW.run_id AND a.classification='restricted_raw' AND a.kind='validation_result'
    AND json_extract(NEW.documents,'$.result.reference.artifact_id')=a.id
    AND json_extract(NEW.observed_result,'$.request_hash')=NEW.request_hash
    AND json_extract(NEW.observed_result,'$.capture_id')=NEW.capture_id
    AND json_extract(NEW.observed_result,'$.validation_status')='inconclusive'
    AND NEW.supersedes_id IS v.supersedes_id
)
OR EXISTS (
    SELECT 1 FROM json_each(NEW.documents) d
    WHERE NOT EXISTS (
        SELECT 1 FROM artifacts a WHERE a.id=json_extract(d.value,'$.reference.artifact_id')
        AND a.run_id=NEW.run_id AND a.classification='restricted_raw' AND a.kind=json_extract(d.value,'$.kind')
        AND a.content_hash=json_extract(d.value,'$.reference.sha256') AND a.size=json_extract(d.value,'$.reference.size_bytes')
    )
)
OR EXISTS (
    SELECT 1 FROM validation_precaptures p, json_each(p.documents) d
    WHERE p.call_id=NEW.call_id AND NOT EXISTS (
        SELECT 1 FROM json_each(NEW.documents) n WHERE n.key=d.key AND n.value=d.value
    )
)
BEGIN SELECT RAISE(ABORT,'Validation result requires its original capture and complete raw artifacts'); END;
CREATE TRIGGER immutable_validation_request BEFORE UPDATE ON validation_requests
BEGIN SELECT RAISE(ABORT,'Validation requests are immutable'); END;
CREATE TRIGGER retained_validation_request BEFORE DELETE ON validation_requests
BEGIN SELECT RAISE(ABORT,'Validation requests are retained'); END;
CREATE TRIGGER immutable_validation_precapture BEFORE UPDATE ON validation_precaptures
BEGIN SELECT RAISE(ABORT,'Validation captures are immutable'); END;
CREATE TRIGGER retained_validation_precapture BEFORE DELETE ON validation_precaptures
BEGIN SELECT RAISE(ABORT,'Validation captures are retained'); END;
CREATE TRIGGER immutable_validation_record BEFORE UPDATE ON validation_records
BEGIN SELECT RAISE(ABORT,'Validation records are immutable'); END;
CREATE TRIGGER retained_validation_record BEFORE DELETE ON validation_records
BEGIN SELECT RAISE(ABORT,'Validation records are retained'); END;
