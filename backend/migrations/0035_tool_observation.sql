-- Extend only the operation CHECK; preserve every existing ledger and rowid.
-- The migration runner owns the transaction and keeps foreign keys enabled.
CREATE TABLE observation_upgrade_tool_calls AS SELECT rowid AS original_rowid,* FROM tool_calls;
CREATE TABLE observation_upgrade_tool_hook_audit AS SELECT rowid AS original_rowid,* FROM tool_hook_audit;
CREATE TABLE observation_upgrade_tool_observations AS SELECT rowid AS original_rowid,* FROM tool_observations;
CREATE TABLE observation_upgrade_tool_call_input_invalidations AS SELECT rowid AS original_rowid,* FROM tool_call_input_invalidations;
CREATE TABLE observation_upgrade_change_sets AS SELECT rowid AS original_rowid,* FROM change_sets;
CREATE TABLE observation_upgrade_patch_authorizations AS SELECT rowid AS original_rowid,* FROM patch_authorizations;
CREATE TABLE observation_upgrade_file_changes AS SELECT rowid AS original_rowid,* FROM file_changes;
CREATE TABLE observation_upgrade_process_plans AS SELECT rowid AS original_rowid,* FROM process_plans;
CREATE TABLE observation_upgrade_process_authorizations AS SELECT rowid AS original_rowid,* FROM process_authorizations;
CREATE TABLE observation_upgrade_process_results AS SELECT rowid AS original_rowid,* FROM process_results;
CREATE TABLE observation_upgrade_validation_requests AS SELECT rowid AS original_rowid,* FROM validation_requests;
CREATE TABLE observation_upgrade_validation_precaptures AS SELECT rowid AS original_rowid,* FROM validation_precaptures;
CREATE TABLE observation_upgrade_validation_records AS SELECT rowid AS original_rowid,* FROM validation_records;
DROP TRIGGER change_set_binding;
DROP TRIGGER closed_tool_call_no_insert;
DROP TRIGGER closed_tool_call_no_restart;
DROP TRIGGER file_change_ownership;
DROP TRIGGER file_input_disposition;
DROP TRIGGER file_step_reservation;
DROP TRIGGER immutable_change_set;
DROP TRIGGER immutable_file_change;
DROP TRIGGER immutable_patch_authorization;
DROP TRIGGER immutable_process_authorization;
DROP TRIGGER immutable_process_plan;
DROP TRIGGER immutable_process_result;
DROP TRIGGER immutable_tool_call;
DROP TRIGGER immutable_tool_hook_audit;
DROP TRIGGER immutable_tool_input_invalidation;
DROP TRIGGER immutable_tool_observation;
DROP TRIGGER immutable_validation_precapture;
DROP TRIGGER immutable_validation_record;
DROP TRIGGER immutable_validation_request;
DROP TRIGGER no_superseded_tool_reservation;
DROP TRIGGER no_unapproved_patch_reservation;
DROP TRIGGER no_unapproved_process_reservation;
DROP TRIGGER patch_authorization_binding;
DROP TRIGGER process_authorization_binding;
DROP TRIGGER process_plan_binding;
DROP TRIGGER process_result_binding;
DROP TRIGGER retained_change_set;
DROP TRIGGER retained_file_change;
DROP TRIGGER retained_patch_authorization;
DROP TRIGGER retained_process_authorization;
DROP TRIGGER retained_process_plan;
DROP TRIGGER retained_process_result;
DROP TRIGGER retained_tool_call;
DROP TRIGGER retained_tool_hook_audit;
DROP TRIGGER retained_tool_input_invalidation;
DROP TRIGGER retained_tool_observation;
DROP TRIGGER retained_validation_precapture;
DROP TRIGGER retained_validation_record;
DROP TRIGGER retained_validation_request;
DROP TRIGGER tool_artifact_ownership;
DROP TRIGGER tool_input_invalidation_binding;
DROP TRIGGER tool_observation_ownership;
DROP TRIGGER tool_projection_ownership;
DROP TRIGGER validation_precapture_binding;
DROP TRIGGER validation_record_binding;
DROP TRIGGER validation_request_binding;
-- Break the validation supersession cycle only inside this transaction.
-- Original references are retained above and restored before trigger creation.
UPDATE validation_requests SET supersedes_id=NULL;
DROP TABLE validation_records;
DROP TABLE validation_precaptures;
DROP TABLE validation_requests;
DROP TABLE process_results;
DROP TABLE process_authorizations;
DROP TABLE process_plans;
DROP TABLE file_changes;
DROP TABLE patch_authorizations;
DROP TABLE change_sets;
DROP TABLE tool_call_input_invalidations;
DROP TABLE tool_observations;
DROP TABLE tool_hook_audit;
DROP TABLE tool_calls;
CREATE TABLE tool_calls (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    worker_id TEXT NOT NULL,
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    request TEXT NOT NULL CHECK(json_valid(request)),
    tool_id TEXT NOT NULL,
    tool_version INTEGER NOT NULL,
    tool_ref TEXT NOT NULL CHECK(json_valid(tool_ref)),
    operation TEXT NOT NULL CHECK(operation IN ('list_files','read_file','search_text','apply_patch','execute_process','observe')),
    based_input_seq INTEGER NOT NULL CHECK(based_input_seq >= 0),
    context_revision INTEGER NOT NULL CHECK(context_revision >= 0),
    arguments_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    source_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    arguments_projection_id TEXT REFERENCES artifacts(id),
    reservation_id TEXT UNIQUE,
    invocation TEXT CHECK(invocation IS NULL OR json_valid(invocation)),
    status TEXT NOT NULL CHECK(status IN ('planned','started','succeeded','failed','cancelled','denied','unknown')),
    result TEXT CHECK(result IS NULL OR json_valid(result)),
    result_projection_id TEXT REFERENCES artifacts(id),
    adopted INTEGER NOT NULL DEFAULT 0 CHECK(adopted IN (0,1)),
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    FOREIGN KEY(tool_id,tool_version) REFERENCES tool_definitions(tool_id,version),
    CHECK((status IN ('planned','started')) = (finished_at IS NULL)),
    CHECK(status IN ('planned','started') OR result IS NOT NULL),
    CHECK(adopted = 0 OR status = 'succeeded')
) STRICT;
CREATE TABLE tool_hook_audit (
    id INTEGER PRIMARY KEY,
    call_id TEXT NOT NULL REFERENCES tool_calls(id),
    hook_id TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('before','after')),
    outcome TEXT NOT NULL CHECK(outcome IN ('continue','veto','completed','failed')),
    reason_code TEXT,
    evidence_ref TEXT CHECK(evidence_ref IS NULL OR json_valid(evidence_ref)),
    occurred_at TEXT NOT NULL
) STRICT;
CREATE TABLE tool_observations (
    id TEXT PRIMARY KEY NOT NULL,
    call_id TEXT NOT NULL UNIQUE REFERENCES tool_calls(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL,
    based_input_seq INTEGER NOT NULL,
    context_revision INTEGER NOT NULL,
    data_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    evidence_artifact_id TEXT NOT NULL REFERENCES artifacts(id),
    truncated INTEGER NOT NULL CHECK(truncated IN (0,1)),
    adopted INTEGER NOT NULL CHECK(adopted IN (0,1)),
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE tool_call_input_invalidations (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES tool_calls(id),
    input_id TEXT NOT NULL REFERENCES run_input_entries(id),
    reason TEXT NOT NULL CHECK(reason='superseded_by_input'),
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE change_sets (
    id TEXT PRIMARY KEY NOT NULL,
    call_id TEXT NOT NULL UNIQUE REFERENCES tool_calls(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    manifest_ref TEXT NOT NULL REFERENCES artifacts(id),
    manifest_hash TEXT NOT NULL CHECK(length(manifest_hash)=64),
    status TEXT NOT NULL CHECK(status IN ('planned','applying','applied','partial','failed','unknown')),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    CHECK((status IN ('planned','applying'))=(finished_at IS NULL))
) STRICT;
CREATE TABLE patch_authorizations (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES tool_calls(id),
    approval_id TEXT NOT NULL REFERENCES approvals(id),
    approval_revision INTEGER NOT NULL CHECK(approval_revision>0),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    intent_id TEXT NOT NULL UNIQUE REFERENCES human_resume_intents(id),
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE file_changes (
    id TEXT PRIMARY KEY NOT NULL,
    change_set_id TEXT NOT NULL REFERENCES change_sets(id),
    ordinal INTEGER NOT NULL CHECK(ordinal>=0),
    path TEXT NOT NULL,
    operation TEXT NOT NULL CHECK(operation IN ('create','modify','delete')),
    plan TEXT NOT NULL CHECK(json_valid(plan)),
    before_ref TEXT REFERENCES artifacts(id),
    after_ref TEXT REFERENCES artifacts(id),
    status TEXT NOT NULL CHECK(status IN ('planned','started','applied','failed','not_applied','unknown')),
    evidence_ref TEXT REFERENCES artifacts(id),
    error_code TEXT,
    not_dispatched_input_id TEXT REFERENCES run_input_entries(id),
    started_at TEXT,
    finished_at TEXT,
    UNIQUE(change_set_id,ordinal),
    UNIQUE(change_set_id,path),
    CHECK((status IN ('planned','started'))=(finished_at IS NULL)),
    CHECK((operation='create' AND before_ref IS NULL AND after_ref IS NOT NULL)
        OR (operation='modify' AND before_ref IS NOT NULL AND after_ref IS NOT NULL)
        OR (operation='delete' AND before_ref IS NOT NULL AND after_ref IS NULL)),
    CHECK(status<>'planned' OR started_at IS NULL),
    CHECK(status NOT IN ('started','applied','failed','unknown') OR started_at IS NOT NULL),
    CHECK(status IN ('planned','started') OR evidence_ref IS NOT NULL OR not_dispatched_input_id IS NOT NULL),
    CHECK(not_dispatched_input_id IS NULL OR (status='not_applied' AND started_at IS NULL AND evidence_ref IS NULL)),
    CHECK(status<>'applied' OR error_code IS NULL)
) STRICT;
CREATE TABLE process_plans (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES tool_calls(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    manifest_ref TEXT NOT NULL REFERENCES artifacts(id),
    manifest_hash TEXT NOT NULL CHECK(length(manifest_hash)=64),
    reservation_id TEXT NOT NULL UNIQUE,
    spec TEXT NOT NULL CHECK(json_valid(spec)),
    spec_digest TEXT NOT NULL CHECK(length(spec_digest)=64),
    workspace TEXT NOT NULL CHECK(json_valid(workspace)),
    environment_digest TEXT NOT NULL CHECK(length(environment_digest)=64),
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE process_authorizations (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES process_plans(call_id),
    approval_id TEXT NOT NULL REFERENCES approvals(id),
    approval_revision INTEGER NOT NULL CHECK(approval_revision>0),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    intent_id TEXT NOT NULL UNIQUE REFERENCES human_resume_intents(id),
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE process_results (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES process_plans(call_id),
    evidence_ref TEXT NOT NULL REFERENCES artifacts(id),
    stdout_ref TEXT NOT NULL REFERENCES artifacts(id),
    stderr_ref TEXT NOT NULL REFERENCES artifacts(id),
    observation TEXT CHECK(observation IS NULL OR json_valid(observation)),
    outcome TEXT NOT NULL CHECK(outcome IN ('succeeded','failed','cancelled','unknown')),
    disposed INTEGER NOT NULL CHECK(disposed IN (0,1)),
    observed_at TEXT NOT NULL
) STRICT;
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
INSERT INTO tool_calls (rowid,id,run_id,execution_epoch,worker_id,request_hash,request,tool_id,tool_version,tool_ref,operation,based_input_seq,context_revision,arguments_artifact_id,source_artifact_id,arguments_projection_id,reservation_id,invocation,status,result,result_projection_id,adopted,created_at,started_at,finished_at) SELECT original_rowid,id,run_id,execution_epoch,worker_id,request_hash,request,tool_id,tool_version,tool_ref,operation,based_input_seq,context_revision,arguments_artifact_id,source_artifact_id,arguments_projection_id,reservation_id,invocation,status,result,result_projection_id,adopted,created_at,started_at,finished_at FROM observation_upgrade_tool_calls;
INSERT INTO tool_hook_audit (rowid,id,call_id,hook_id,phase,outcome,reason_code,evidence_ref,occurred_at) SELECT original_rowid,id,call_id,hook_id,phase,outcome,reason_code,evidence_ref,occurred_at FROM observation_upgrade_tool_hook_audit;
INSERT INTO tool_observations (rowid,id,call_id,run_id,execution_epoch,based_input_seq,context_revision,data_artifact_id,evidence_artifact_id,truncated,adopted,recorded_at) SELECT original_rowid,id,call_id,run_id,execution_epoch,based_input_seq,context_revision,data_artifact_id,evidence_artifact_id,truncated,adopted,recorded_at FROM observation_upgrade_tool_observations;
INSERT INTO tool_call_input_invalidations (rowid,call_id,input_id,reason,recorded_at) SELECT original_rowid,call_id,input_id,reason,recorded_at FROM observation_upgrade_tool_call_input_invalidations;
INSERT INTO change_sets (rowid,id,call_id,run_id,manifest_ref,manifest_hash,status,created_at,finished_at) SELECT original_rowid,id,call_id,run_id,manifest_ref,manifest_hash,status,created_at,finished_at FROM observation_upgrade_change_sets;
INSERT INTO patch_authorizations (rowid,call_id,approval_id,approval_revision,binding_hash,intent_id,recorded_at) SELECT original_rowid,call_id,approval_id,approval_revision,binding_hash,intent_id,recorded_at FROM observation_upgrade_patch_authorizations;
INSERT INTO file_changes (rowid,id,change_set_id,ordinal,path,operation,plan,before_ref,after_ref,status,evidence_ref,error_code,not_dispatched_input_id,started_at,finished_at) SELECT original_rowid,id,change_set_id,ordinal,path,operation,plan,before_ref,after_ref,status,evidence_ref,error_code,not_dispatched_input_id,started_at,finished_at FROM observation_upgrade_file_changes;
INSERT INTO process_plans (rowid,call_id,run_id,manifest_ref,manifest_hash,reservation_id,spec,spec_digest,workspace,environment_digest,created_at) SELECT original_rowid,call_id,run_id,manifest_ref,manifest_hash,reservation_id,spec,spec_digest,workspace,environment_digest,created_at FROM observation_upgrade_process_plans;
INSERT INTO process_authorizations (rowid,call_id,approval_id,approval_revision,binding_hash,intent_id,recorded_at) SELECT original_rowid,call_id,approval_id,approval_revision,binding_hash,intent_id,recorded_at FROM observation_upgrade_process_authorizations;
INSERT INTO process_results (rowid,call_id,evidence_ref,stdout_ref,stderr_ref,observation,outcome,disposed,observed_at) SELECT original_rowid,call_id,evidence_ref,stdout_ref,stderr_ref,observation,outcome,disposed,observed_at FROM observation_upgrade_process_results;
INSERT INTO validation_requests (rowid,call_id,run_id,execution_epoch,scope_id,request_ref,request_hash,document,source_ref,requirements_ref,spec_digest,supersedes_id,worker_id,created_at) SELECT original_rowid,call_id,run_id,execution_epoch,scope_id,request_ref,request_hash,document,source_ref,requirements_ref,spec_digest,NULL,worker_id,created_at FROM observation_upgrade_validation_requests;
INSERT INTO validation_precaptures (rowid,call_id,capture_id,request_hash,reservation_id,documents,capture_ref,captured_at) SELECT original_rowid,call_id,capture_id,request_hash,reservation_id,documents,capture_ref,captured_at FROM observation_upgrade_validation_precaptures;
INSERT INTO validation_records (rowid,id,call_id,run_id,request_hash,capture_id,result_ref,observed_result,documents,validation_status,applicability,supersedes_id,completed_at) SELECT original_rowid,id,call_id,run_id,request_hash,capture_id,result_ref,observed_result,documents,validation_status,applicability,supersedes_id,completed_at FROM observation_upgrade_validation_records;
UPDATE validation_requests SET supersedes_id=(SELECT original.supersedes_id FROM observation_upgrade_validation_requests original WHERE original.call_id=validation_requests.call_id);
CREATE UNIQUE INDEX one_active_tool_call ON tool_calls(run_id) WHERE status IN ('started','unknown');
CREATE TRIGGER change_set_binding BEFORE INSERT ON change_sets
WHEN NOT EXISTS (SELECT 1 FROM tool_calls WHERE id=NEW.call_id AND run_id=NEW.run_id AND operation='apply_patch' AND status='planned')
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.manifest_ref AND run_id=NEW.run_id
        AND classification='restricted_raw' AND content_hash=NEW.manifest_hash)
BEGIN SELECT RAISE(ABORT, 'Change set must bind its planned call and immutable manifest'); END;
CREATE TRIGGER closed_tool_call_no_insert BEFORE INSERT ON tool_calls
WHEN EXISTS (SELECT 1 FROM tool_group_closures g WHERE g.call_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'Closed mapped call cannot be planned again'); END;
CREATE TRIGGER closed_tool_call_no_restart BEFORE UPDATE OF status ON tool_calls
WHEN NEW.status IN ('planned','started')
    AND EXISTS (SELECT 1 FROM tool_group_closures g WHERE g.call_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'Closed mapped call cannot be reserved again'); END;
CREATE TRIGGER file_change_ownership BEFORE INSERT ON file_changes
WHEN NOT EXISTS (SELECT 1 FROM change_sets s WHERE s.id=NEW.change_set_id AND s.status='planned'
    AND (NEW.before_ref IS NULL OR EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.before_ref AND run_id=s.run_id AND classification='restricted_raw'))
    AND (NEW.after_ref IS NULL OR EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.after_ref AND run_id=s.run_id AND classification='restricted_raw')))
BEGIN SELECT RAISE(ABORT, 'File images must belong to the same planned Run'); END;
CREATE TRIGGER file_input_disposition BEFORE UPDATE OF not_dispatched_input_id ON file_changes
WHEN NEW.not_dispatched_input_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM change_sets s JOIN tool_calls c ON c.id=s.call_id
    JOIN tool_call_input_invalidations i ON i.call_id=c.id
    WHERE s.id=NEW.change_set_id AND c.status='cancelled' AND c.reservation_id IS NULL
    AND i.input_id=NEW.not_dispatched_input_id AND OLD.status='planned')
BEGIN SELECT RAISE(ABORT, 'Undispatched patch requires its original cancelling input'); END;
CREATE TRIGGER file_step_reservation BEFORE UPDATE OF status ON file_changes
WHEN NEW.status='started' AND (OLD.status<>'planned' OR NOT EXISTS (
    SELECT 1 FROM change_sets s JOIN tool_calls c ON c.id=s.call_id
    WHERE s.id=NEW.change_set_id AND s.status='applying' AND c.status='started' AND c.reservation_id IS NOT NULL)
    OR EXISTS (SELECT 1 FROM file_changes prior WHERE prior.change_set_id=NEW.change_set_id
        AND prior.ordinal<NEW.ordinal AND prior.status<>'applied'))
BEGIN SELECT RAISE(ABORT, 'File intent requires the reserved call and settled prior files'); END;
CREATE TRIGGER immutable_change_set BEFORE UPDATE ON change_sets
WHEN NEW.id<>OLD.id OR NEW.call_id<>OLD.call_id OR NEW.run_id<>OLD.run_id
    OR NEW.manifest_ref<>OLD.manifest_ref OR NEW.manifest_hash<>OLD.manifest_hash OR NEW.created_at<>OLD.created_at
    OR OLD.status NOT IN ('planned','applying') OR NEW.status='planned'
BEGIN SELECT RAISE(ABORT, 'Change set identity and completed evidence are immutable'); END;
CREATE TRIGGER immutable_file_change BEFORE UPDATE ON file_changes
WHEN NEW.id<>OLD.id OR NEW.change_set_id<>OLD.change_set_id OR NEW.ordinal<>OLD.ordinal
    OR NEW.path<>OLD.path OR NEW.operation<>OLD.operation OR NEW.plan<>OLD.plan
    OR NEW.before_ref IS NOT OLD.before_ref OR NEW.after_ref IS NOT OLD.after_ref
    OR OLD.status NOT IN ('planned','started') OR NEW.status='planned'
    OR (OLD.started_at IS NOT NULL AND NEW.started_at IS NOT OLD.started_at)
    OR (NEW.evidence_ref IS NOT NULL AND NOT EXISTS (SELECT 1 FROM artifacts a JOIN change_sets s ON s.run_id=a.run_id
        WHERE s.id=NEW.change_set_id AND a.id=NEW.evidence_ref AND a.classification='restricted_raw'))
BEGIN SELECT RAISE(ABORT, 'File plan and settled outcome are immutable'); END;
CREATE TRIGGER immutable_patch_authorization BEFORE UPDATE ON patch_authorizations
BEGIN SELECT RAISE(ABORT, 'Patch authorization is immutable'); END;
CREATE TRIGGER immutable_process_authorization BEFORE UPDATE ON process_authorizations
BEGIN SELECT RAISE(ABORT,'Process authorization is immutable'); END;
CREATE TRIGGER immutable_process_plan BEFORE UPDATE ON process_plans
BEGIN SELECT RAISE(ABORT,'Process plan is immutable'); END;
CREATE TRIGGER immutable_process_result BEFORE UPDATE ON process_results
BEGIN SELECT RAISE(ABORT,'Process result is immutable'); END;
CREATE TRIGGER immutable_tool_call BEFORE UPDATE ON tool_calls
WHEN NEW.id <> OLD.id OR NEW.run_id <> OLD.run_id OR NEW.execution_epoch <> OLD.execution_epoch
    OR NEW.worker_id <> OLD.worker_id OR NEW.request_hash <> OLD.request_hash OR NEW.request <> OLD.request
    OR NEW.tool_id <> OLD.tool_id OR NEW.tool_version <> OLD.tool_version OR NEW.tool_ref <> OLD.tool_ref
    OR NEW.operation <> OLD.operation OR NEW.based_input_seq <> OLD.based_input_seq
    OR NEW.context_revision <> OLD.context_revision OR NEW.arguments_artifact_id <> OLD.arguments_artifact_id
    OR NEW.source_artifact_id <> OLD.source_artifact_id OR NEW.created_at <> OLD.created_at
    OR (OLD.arguments_projection_id IS NOT NULL AND NEW.arguments_projection_id IS NOT OLD.arguments_projection_id)
    OR (OLD.reservation_id IS NOT NULL AND NEW.reservation_id IS NOT OLD.reservation_id)
    OR (OLD.invocation IS NOT NULL AND NEW.invocation IS NOT OLD.invocation)
    OR OLD.status NOT IN ('planned','started')
BEGIN SELECT RAISE(ABORT, 'Tool identity and terminal evidence are immutable'); END;
CREATE TRIGGER immutable_tool_hook_audit BEFORE UPDATE ON tool_hook_audit
BEGIN SELECT RAISE(ABORT, 'Hook audit is immutable'); END;
CREATE TRIGGER immutable_tool_input_invalidation BEFORE UPDATE ON tool_call_input_invalidations
BEGIN SELECT RAISE(ABORT, 'Input invalidation is immutable'); END;
CREATE TRIGGER immutable_tool_observation BEFORE UPDATE ON tool_observations
BEGIN SELECT RAISE(ABORT, 'Tool observation is immutable'); END;
CREATE TRIGGER immutable_validation_precapture BEFORE UPDATE ON validation_precaptures
BEGIN SELECT RAISE(ABORT,'Validation captures are immutable'); END;
CREATE TRIGGER immutable_validation_record BEFORE UPDATE ON validation_records
BEGIN SELECT RAISE(ABORT,'Validation records are immutable'); END;
CREATE TRIGGER immutable_validation_request BEFORE UPDATE ON validation_requests
BEGIN SELECT RAISE(ABORT,'Validation requests are immutable'); END;
CREATE TRIGGER no_superseded_tool_reservation BEFORE UPDATE OF reservation_id ON tool_calls
WHEN OLD.reservation_id IS NULL AND NEW.reservation_id IS NOT NULL
    AND EXISTS (SELECT 1 FROM tool_call_input_invalidations WHERE call_id=NEW.id)
BEGIN SELECT RAISE(ABORT, 'Input-superseded call cannot acquire a reservation'); END;
CREATE TRIGGER no_unapproved_patch_reservation BEFORE UPDATE OF reservation_id ON tool_calls
WHEN NEW.operation='apply_patch' AND OLD.reservation_id IS NULL AND NEW.reservation_id IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM patch_authorizations WHERE call_id=NEW.id)
BEGIN SELECT RAISE(ABORT, 'Patch reservation requires committed approval binding'); END;
CREATE TRIGGER no_unapproved_process_reservation BEFORE UPDATE OF reservation_id ON tool_calls
WHEN NEW.operation='execute_process' AND OLD.reservation_id IS NULL AND NEW.reservation_id IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM process_plans p JOIN process_authorizations a USING(call_id)
        WHERE p.call_id=NEW.id AND p.reservation_id=NEW.reservation_id)
BEGIN SELECT RAISE(ABORT,'Process reservation requires its exact spec and consumed approval'); END;
CREATE TRIGGER patch_authorization_binding BEFORE INSERT ON patch_authorizations
WHEN NOT EXISTS (SELECT 1 FROM tool_calls c JOIN approvals a ON a.call_id=c.id AND a.run_id=c.run_id
    JOIN human_proposals p ON p.request_id=a.request_id JOIN human_resume_intents i ON i.approval_id=a.id
    JOIN graph_segments g ON g.id=i.dispatch_segment_id
    WHERE c.id=NEW.call_id AND c.operation='apply_patch' AND c.status='planned' AND c.reservation_id IS NULL
    AND a.id=NEW.approval_id AND a.revision=NEW.approval_revision AND a.status='approved' AND a.decision='approve'
    AND a.settled=1 AND p.binding_hash=NEW.binding_hash AND p.arguments_ref=c.arguments_artifact_id
    AND i.id=NEW.intent_id AND i.kind='decision' AND i.status='settled'
    AND g.status='settled' AND g.operation='resume' AND a.confirmed_segment_id=g.id
    AND NOT EXISTS (SELECT 1 FROM approvals newer WHERE newer.run_id=a.run_id AND newer.call_id=a.call_id AND newer.revision>a.revision))
BEGIN SELECT RAISE(ABORT, 'Patch reservation requires the exact consumed approval'); END;
CREATE TRIGGER process_authorization_binding BEFORE INSERT ON process_authorizations
WHEN NOT EXISTS (SELECT 1 FROM tool_calls c JOIN approvals a ON a.call_id=c.id AND a.run_id=c.run_id
    JOIN human_proposals p ON p.request_id=a.request_id JOIN human_resume_intents i ON i.approval_id=a.id
    JOIN graph_segments g ON g.id=i.dispatch_segment_id
    WHERE c.id=NEW.call_id AND c.operation='execute_process' AND c.status='planned' AND c.reservation_id IS NULL
    AND a.id=NEW.approval_id AND a.revision=NEW.approval_revision AND a.status='approved' AND a.decision='approve'
    AND a.settled=1 AND p.binding_hash=NEW.binding_hash AND p.arguments_ref=c.arguments_artifact_id
    AND i.id=NEW.intent_id AND i.kind='decision' AND i.status='settled'
    AND g.status='settled' AND g.operation='resume' AND a.confirmed_segment_id=g.id
    AND NOT EXISTS (SELECT 1 FROM approvals newer WHERE newer.run_id=a.run_id AND newer.call_id=a.call_id AND newer.revision>a.revision))
BEGIN SELECT RAISE(ABORT,'Process requires the exact consumed approval'); END;
CREATE TRIGGER process_plan_binding BEFORE INSERT ON process_plans
WHEN NOT EXISTS (SELECT 1 FROM tool_calls c JOIN artifacts a ON a.run_id=c.run_id
    WHERE c.id=NEW.call_id AND c.run_id=NEW.run_id AND c.operation='execute_process' AND c.status='planned'
    AND a.id=NEW.manifest_ref AND a.content_hash=NEW.manifest_hash AND a.classification='restricted_raw'
    AND json_extract(NEW.spec,'$.call_id')=c.id AND json_extract(NEW.spec,'$.run_id')=c.run_id
    AND json_extract(NEW.spec,'$.run_epoch')=c.execution_epoch
    AND json_extract(NEW.spec,'$.reservation_id')=NEW.reservation_id
    AND json_extract(NEW.workspace,'$.environment_digest')=NEW.environment_digest)
BEGIN SELECT RAISE(ABORT,'Process plan requires its original call and manifest'); END;
CREATE TRIGGER process_result_binding BEFORE INSERT ON process_results
WHEN NOT EXISTS (SELECT 1 FROM tool_calls c JOIN artifacts a ON a.run_id=c.run_id
    JOIN artifacts o ON o.run_id=c.run_id JOIN artifacts e ON e.run_id=c.run_id
    WHERE c.id=NEW.call_id AND c.operation='execute_process' AND c.status='started'
    AND a.id=NEW.evidence_ref AND a.classification='restricted_raw'
    AND o.id=NEW.stdout_ref AND o.classification='restricted_raw'
    AND e.id=NEW.stderr_ref AND e.classification='restricted_raw')
    OR (NEW.outcome<>'unknown' AND (NEW.disposed<>1 OR NEW.observation IS NULL
        OR json_extract(NEW.observation,'$.state') IS NOT 'stopped'
        OR json_extract(NEW.observation,'$.tree_stopped') IS NOT 1
        OR json_extract(NEW.observation,'$.writers_drained') IS NOT 1
        OR json_extract(NEW.observation,'$.active_processes') IS NOT 0
        OR json_extract(NEW.observation,'$.exit_code') IS NULL))
    OR (NEW.observation IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM process_plans p WHERE p.call_id=NEW.call_id
        AND json_extract(NEW.observation,'$.identity.call_id')=p.call_id
        AND json_extract(NEW.observation,'$.identity.reservation_id')=p.reservation_id
        AND json_extract(NEW.observation,'$.identity.run_id')=p.run_id
        AND json_extract(NEW.observation,'$.identity.run_epoch')=json_extract(p.spec,'$.run_epoch')
        AND json_extract(NEW.observation,'$.identity.execution_workspace_ref')=json_extract(p.spec,'$.execution_workspace_ref')))
BEGIN SELECT RAISE(ABORT,'Process facts require same-Run evidence and verified disposal'); END;
CREATE TRIGGER retained_change_set BEFORE DELETE ON change_sets
BEGIN SELECT RAISE(ABORT, 'Change set is retained'); END;
CREATE TRIGGER retained_file_change BEFORE DELETE ON file_changes
BEGIN SELECT RAISE(ABORT, 'File journal is retained'); END;
CREATE TRIGGER retained_patch_authorization BEFORE DELETE ON patch_authorizations
BEGIN SELECT RAISE(ABORT, 'Patch authorization is retained'); END;
CREATE TRIGGER retained_process_authorization BEFORE DELETE ON process_authorizations
BEGIN SELECT RAISE(ABORT,'Process authorization is retained'); END;
CREATE TRIGGER retained_process_plan BEFORE DELETE ON process_plans
BEGIN SELECT RAISE(ABORT,'Process plan is retained'); END;
CREATE TRIGGER retained_process_result BEFORE DELETE ON process_results
BEGIN SELECT RAISE(ABORT,'Process result is retained'); END;
CREATE TRIGGER retained_tool_call BEFORE DELETE ON tool_calls
BEGIN SELECT RAISE(ABORT, 'Tool call evidence is retained'); END;
CREATE TRIGGER retained_tool_hook_audit BEFORE DELETE ON tool_hook_audit
BEGIN SELECT RAISE(ABORT, 'Hook audit is retained'); END;
CREATE TRIGGER retained_tool_input_invalidation BEFORE DELETE ON tool_call_input_invalidations
BEGIN SELECT RAISE(ABORT, 'Input invalidation is retained'); END;
CREATE TRIGGER retained_tool_observation BEFORE DELETE ON tool_observations
BEGIN SELECT RAISE(ABORT, 'Tool observation is retained'); END;
CREATE TRIGGER retained_validation_precapture BEFORE DELETE ON validation_precaptures
BEGIN SELECT RAISE(ABORT,'Validation captures are retained'); END;
CREATE TRIGGER retained_validation_record BEFORE DELETE ON validation_records
BEGIN SELECT RAISE(ABORT,'Validation records are retained'); END;
CREATE TRIGGER retained_validation_request BEFORE DELETE ON validation_requests
BEGIN SELECT RAISE(ABORT,'Validation requests are retained'); END;
CREATE TRIGGER tool_artifact_ownership BEFORE INSERT ON tool_calls
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.arguments_artifact_id AND run_id=NEW.run_id AND classification='restricted_raw')
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.source_artifact_id AND run_id=NEW.run_id AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT, 'Tool arguments and source must belong to the Run'); END;
CREATE TRIGGER tool_input_invalidation_binding BEFORE INSERT ON tool_call_input_invalidations
WHEN NOT EXISTS (SELECT 1 FROM tool_calls c JOIN run_input_entries i ON i.run_id=c.run_id
    WHERE c.id=NEW.call_id AND i.id=NEW.input_id AND c.status='planned' AND c.reservation_id IS NULL
    AND c.based_input_seq<i.input_seq)
BEGIN SELECT RAISE(ABORT, 'Only unreserved old calls may be invalidated by input'); END;
CREATE TRIGGER tool_observation_ownership BEFORE INSERT ON tool_observations
WHEN NOT EXISTS (SELECT 1 FROM tool_calls WHERE id=NEW.call_id AND run_id=NEW.run_id
    AND execution_epoch=NEW.execution_epoch AND based_input_seq=NEW.based_input_seq
    AND context_revision=NEW.context_revision AND status='succeeded' AND adopted=NEW.adopted)
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.data_artifact_id AND run_id=NEW.run_id AND classification='restricted_raw')
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.evidence_artifact_id AND run_id=NEW.run_id AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT, 'Observation must match its successful call and Run artifacts'); END;
CREATE TRIGGER tool_projection_ownership BEFORE UPDATE ON tool_calls
WHEN (NEW.arguments_projection_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM artifacts WHERE id=NEW.arguments_projection_id AND run_id=NEW.run_id AND classification='redacted_projection'))
    OR (NEW.result_projection_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM artifacts WHERE id=NEW.result_projection_id AND run_id=NEW.run_id AND classification='redacted_projection'))
BEGIN SELECT RAISE(ABORT, 'Tool projections must belong to the Run'); END;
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
DROP TABLE observation_upgrade_validation_records;
DROP TABLE observation_upgrade_validation_precaptures;
DROP TABLE observation_upgrade_validation_requests;
DROP TABLE observation_upgrade_process_results;
DROP TABLE observation_upgrade_process_authorizations;
DROP TABLE observation_upgrade_process_plans;
DROP TABLE observation_upgrade_file_changes;
DROP TABLE observation_upgrade_patch_authorizations;
DROP TABLE observation_upgrade_change_sets;
DROP TABLE observation_upgrade_tool_call_input_invalidations;
DROP TABLE observation_upgrade_tool_observations;
DROP TABLE observation_upgrade_tool_hook_audit;
DROP TABLE observation_upgrade_tool_calls;
