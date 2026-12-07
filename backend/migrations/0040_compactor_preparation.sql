-- Extend preparation storage only; no current runtime/profile enables compaction.
-- Original rowids, cyclic ledgers and all other constraints stay unchanged.
-- The migration runner owns the transaction and keeps foreign keys enabled.
CREATE TEMP TABLE compactor_upgrade_agent_role_configurations AS SELECT rowid AS original_rowid,* FROM agent_role_configurations;
CREATE TEMP TABLE compactor_upgrade_model_steps AS SELECT rowid AS original_rowid,* FROM model_steps;
CREATE TEMP TABLE compactor_upgrade_agent_role_requests AS SELECT rowid AS original_rowid,* FROM agent_role_requests;
CREATE TEMP TABLE compactor_upgrade_model_attempts AS SELECT rowid AS original_rowid,* FROM model_attempts;
CREATE TEMP TABLE compactor_upgrade_agent_decisions AS SELECT rowid AS original_rowid,* FROM agent_decisions;
CREATE TEMP TABLE compactor_upgrade_model_retirements AS SELECT rowid AS original_rowid,* FROM model_retirements;
CREATE TEMP TABLE compactor_upgrade_model_usage_evidence AS SELECT rowid AS original_rowid,* FROM model_usage_evidence;
CREATE TEMP TABLE compactor_upgrade_role_candidates AS SELECT rowid AS original_rowid,* FROM role_candidates;
CREATE TEMP TABLE compactor_upgrade_agent_loop_events AS SELECT rowid AS original_rowid,* FROM agent_loop_events;
CREATE TEMP TABLE compactor_upgrade_agent_plans AS SELECT rowid AS original_rowid,* FROM agent_plans;
CREATE TEMP TABLE compactor_upgrade_agent_replans AS SELECT rowid AS original_rowid,* FROM agent_replans;
CREATE TEMP TABLE compactor_upgrade_question_candidate_sources AS SELECT rowid AS original_rowid,* FROM question_candidate_sources;
CREATE TEMP TABLE compactor_upgrade_role_tool_groups AS SELECT rowid AS original_rowid,* FROM role_tool_groups;
CREATE TEMP TABLE compactor_upgrade_agent_completion_candidates AS SELECT rowid AS original_rowid,* FROM agent_completion_candidates;
CREATE TEMP TABLE compactor_upgrade_agent_plan_heads AS SELECT rowid AS original_rowid,* FROM agent_plan_heads;
CREATE TEMP TABLE compactor_upgrade_agent_plan_invalidations AS SELECT rowid AS original_rowid,* FROM agent_plan_invalidations;
CREATE TEMP TABLE compactor_upgrade_agent_step_acceptances AS SELECT rowid AS original_rowid,* FROM agent_step_acceptances;
CREATE TEMP TABLE compactor_upgrade_model_replay_sources AS SELECT rowid AS original_rowid,* FROM model_replay_sources;
CREATE TEMP TABLE compactor_upgrade_role_tool_mappings AS SELECT rowid AS original_rowid,* FROM role_tool_mappings;
CREATE TEMP TABLE compactor_upgrade_tool_group_results AS SELECT rowid AS original_rowid,* FROM tool_group_results;
CREATE TEMP TABLE compactor_upgrade_agent_acceptance_invalidations AS SELECT rowid AS original_rowid,* FROM agent_acceptance_invalidations;
CREATE TEMP TABLE compactor_upgrade_tool_group_closures AS SELECT rowid AS original_rowid,* FROM tool_group_closures;
DROP TRIGGER agent_acceptance_decision_binding;
DROP TRIGGER agent_completion_decision_binding;
DROP TRIGGER agent_decision_adoption;
DROP TRIGGER agent_plan_decision_binding;
DROP TRIGGER agent_plan_head_version;
DROP TRIGGER agent_replan_decision_binding;
DROP TRIGGER agent_role_configuration_binding;
DROP TRIGGER agent_role_request_binding;
DROP TRIGGER final_model_attempt;
DROP TRIGGER immutable_agent_acceptance;
DROP TRIGGER immutable_agent_acceptance_invalidation;
DROP TRIGGER immutable_agent_completion;
DROP TRIGGER immutable_agent_decision;
DROP TRIGGER immutable_agent_loop_event;
DROP TRIGGER immutable_agent_plan;
DROP TRIGGER immutable_agent_plan_invalidation;
DROP TRIGGER immutable_agent_replan;
DROP TRIGGER immutable_agent_role_configuration;
DROP TRIGGER immutable_agent_role_request;
DROP TRIGGER immutable_attempt_identity;
DROP TRIGGER immutable_model_adoption;
DROP TRIGGER immutable_model_attempt_result;
DROP TRIGGER immutable_model_replay;
DROP TRIGGER immutable_model_step_input;
DROP TRIGGER immutable_question_candidate;
DROP TRIGGER immutable_retirement;
DROP TRIGGER immutable_role_candidates;
DROP TRIGGER immutable_role_tool_groups;
DROP TRIGGER immutable_role_tool_mappings;
DROP TRIGGER immutable_tool_group_closure;
DROP TRIGGER immutable_tool_group_result;
DROP TRIGGER immutable_usage_evidence;
DROP TRIGGER model_attempt_limits_mode;
DROP TRIGGER question_candidate_binding;
DROP TRIGGER replay_requires_adopted_retired_model;
DROP TRIGGER retained_agent_acceptance;
DROP TRIGGER retained_agent_acceptance_invalidation;
DROP TRIGGER retained_agent_completion;
DROP TRIGGER retained_agent_decision;
DROP TRIGGER retained_agent_loop_event;
DROP TRIGGER retained_agent_plan;
DROP TRIGGER retained_agent_plan_head;
DROP TRIGGER retained_agent_plan_invalidation;
DROP TRIGGER retained_agent_replan;
DROP TRIGGER retained_agent_role_configuration;
DROP TRIGGER retained_agent_role_request;
DROP TRIGGER retained_model_attempts;
DROP TRIGGER retained_model_replay;
DROP TRIGGER retained_model_retirements;
DROP TRIGGER retained_model_steps;
DROP TRIGGER retained_model_usage;
DROP TRIGGER retained_question_candidate;
DROP TRIGGER retained_role_candidates;
DROP TRIGGER retained_role_tool_groups;
DROP TRIGGER retained_role_tool_mappings;
DROP TRIGGER retained_tool_group_closure;
DROP TRIGGER retained_tool_group_result;
DROP TRIGGER role_candidate_requires_adoption;
DROP TRIGGER role_mapping_matches_group;
DROP TRIGGER tool_group_closure_binding;
DROP TRIGGER tool_group_result_binding;
DROP TRIGGER verify_retirement_reference;
UPDATE model_steps SET current_attempt_id=NULL,accepted_attempt_id=NULL,response_ref=NULL,status='prepared';
DROP TABLE tool_group_closures;
DROP TABLE agent_acceptance_invalidations;
DROP TABLE tool_group_results;
DROP TABLE role_tool_mappings;
DROP TABLE model_replay_sources;
DROP TABLE agent_step_acceptances;
DROP TABLE agent_plan_invalidations;
DROP TABLE agent_plan_heads;
DROP TABLE agent_completion_candidates;
DROP TABLE role_tool_groups;
DROP TABLE question_candidate_sources;
DROP TABLE agent_replans;
DROP TABLE agent_plans;
DROP TABLE agent_loop_events;
DROP TABLE role_candidates;
DROP TABLE model_usage_evidence;
DROP TABLE model_retirements;
DROP TABLE agent_decisions;
DROP TABLE model_attempts;
DROP TABLE agent_role_requests;
DROP TABLE model_steps;
DROP TABLE agent_role_configurations;
CREATE TABLE agent_role_configurations (
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    role TEXT NOT NULL CHECK(role IN ('planner','actor','evaluator','reporter','compactor')),
    dispatch_spec TEXT NOT NULL CHECK(json_valid(dispatch_spec)),
    dispatch_hash TEXT NOT NULL CHECK(length(dispatch_hash)=64),
    instruction_ref TEXT NOT NULL,
    instruction_hash TEXT NOT NULL CHECK(length(instruction_hash)=64),
    instruction_version TEXT NOT NULL,
    expected_output_schema TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id,role),
    FOREIGN KEY(instruction_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
CREATE TABLE model_steps (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES run_configurations(run_id),
    request_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('planner','actor','evaluator','reporter','compactor')),
    expected_output_schema TEXT NOT NULL,
    request TEXT NOT NULL CHECK(json_valid(request)),
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    basis TEXT NOT NULL CHECK(json_valid(basis)),
    input_artifact_id TEXT NOT NULL,
    input_hash TEXT NOT NULL CHECK(length(input_hash)=64),
    input_bound INTEGER NOT NULL CHECK(input_bound >= 0),
    counter_version TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    status TEXT NOT NULL CHECK(status IN ('prepared','requesting','retry_wait','completed','failed','cancelled','superseded')),
    current_attempt_id TEXT,
    accepted_attempt_id TEXT,
    response_ref TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(id, run_id),
    UNIQUE(run_id, request_id),
    FOREIGN KEY(input_artifact_id, run_id) REFERENCES artifacts(id, run_id),
    FOREIGN KEY(response_ref, run_id) REFERENCES artifacts(id, run_id),
    FOREIGN KEY(current_attempt_id, id, run_id) REFERENCES model_attempts(id, model_step_id, run_id),
    FOREIGN KEY(accepted_attempt_id, id, run_id) REFERENCES model_attempts(id, model_step_id, run_id),
    CHECK((accepted_attempt_id IS NULL) = (response_ref IS NULL)),
    CHECK(status <> 'completed' OR accepted_attempt_id IS NOT NULL)
) STRICT;
CREATE TABLE agent_role_requests (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    role TEXT NOT NULL,
    identity TEXT NOT NULL CHECK(json_valid(identity)),
    origin TEXT NOT NULL CHECK(json_valid(origin)),
    purpose_ref TEXT NOT NULL,
    plan_step_id TEXT,
    based_input_seq INTEGER NOT NULL CHECK(based_input_seq>=0),
    context_revision INTEGER NOT NULL CHECK(context_revision>=0),
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id,role) REFERENCES agent_role_configurations(run_id,role),
    UNIQUE(run_id,origin)
) STRICT;
CREATE TABLE model_attempts (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    model_step_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK(attempt_no BETWEEN 1 AND 9007199254740991),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    worker_id TEXT NOT NULL,
    request_id TEXT NOT NULL UNIQUE,
    request TEXT NOT NULL CHECK(json_valid(request)),
    status TEXT NOT NULL CHECK(status IN ('reserved','requesting','completed','failed','cancelled','unknown')),
    reserved_tokens INTEGER NOT NULL CHECK(reserved_tokens >= 0),
    reserved_seconds REAL NOT NULL CHECK(reserved_seconds >= 0),
    charged_tokens INTEGER NOT NULL DEFAULT 0 CHECK(charged_tokens >= 0),
    measurement_quality TEXT NOT NULL DEFAULT 'unknown' CHECK(measurement_quality IN ('measured','estimated','unknown')),
    usage TEXT CHECK(usage IS NULL OR json_valid(usage)),
    currency_cost TEXT,
    price_version TEXT,
    response_ref TEXT,
    result TEXT CHECK(result IS NULL OR json_valid(result)),
    error_code TEXT,
    local_finished_at TEXT,
    local_retirement_ref TEXT UNIQUE,
    reserved_at TEXT NOT NULL,
    started_at TEXT,
    retry_at TEXT,
    retry_ref TEXT UNIQUE,
    UNIQUE(model_step_id, attempt_no),
    UNIQUE(id, model_step_id, run_id),
    FOREIGN KEY(model_step_id, run_id) REFERENCES model_steps(id, run_id),
    FOREIGN KEY(response_ref, run_id) REFERENCES artifacts(id, run_id),
    CHECK(local_retirement_ref IS NULL OR local_finished_at IS NOT NULL)
) STRICT;
CREATE TABLE agent_decisions (
    model_step_id TEXT PRIMARY KEY NOT NULL REFERENCES model_steps(id),
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    attempt_id TEXT NOT NULL REFERENCES model_attempts(id),
    response_ref TEXT NOT NULL REFERENCES artifacts(id),
    role TEXT NOT NULL CHECK(role IN ('planner','actor','evaluator','reporter')),
    document TEXT NOT NULL CHECK(json_valid(document)),
    candidate_ref TEXT NOT NULL REFERENCES artifacts(id),
    candidate_hash TEXT NOT NULL CHECK(length(candidate_hash)=64),
    candidate_document TEXT NOT NULL CHECK(json_valid(candidate_document)),
    created_at TEXT NOT NULL
) STRICT;
CREATE TABLE model_retirements (
    id TEXT PRIMARY KEY NOT NULL,
    attempt_id TEXT NOT NULL UNIQUE REFERENCES model_attempts(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    worker_id TEXT NOT NULL,
    request_task_done INTEGER NOT NULL CHECK(request_task_done=1),
    provider_closed INTEGER NOT NULL CHECK(provider_closed=1),
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE model_usage_evidence (
    attempt_id TEXT NOT NULL REFERENCES model_attempts(id),
    evidence_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0),
    usage TEXT NOT NULL CHECK(json_valid(usage)),
    usage_hash TEXT NOT NULL CHECK(length(usage_hash)=64),
    charged_tokens INTEGER NOT NULL CHECK(charged_tokens >= 0),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(attempt_id,evidence_id),
    UNIQUE(attempt_id,revision)
) STRICT;
CREATE TABLE role_candidates (
    model_step_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    response_ref TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('planner','actor','evaluator','reporter')),
    kind TEXT NOT NULL,
    source TEXT NOT NULL CHECK(json_valid(source)),
    trusted_context TEXT NOT NULL CHECK(json_valid(trusted_context)),
    adoption_hash TEXT NOT NULL CHECK(length(adoption_hash)=64),
    candidate_ref TEXT NOT NULL UNIQUE,
    candidate_hash TEXT NOT NULL CHECK(length(candidate_hash)=64),
    candidate_document TEXT NOT NULL CHECK(json_valid(candidate_document)),
    decision TEXT NOT NULL CHECK(json_valid(decision)),
    created_at TEXT NOT NULL,
    UNIQUE(model_step_id,attempt_id,run_id),
    FOREIGN KEY(model_step_id,run_id) REFERENCES model_steps(id,run_id),
    FOREIGN KEY(attempt_id,model_step_id,run_id) REFERENCES model_attempts(id,model_step_id,run_id),
    FOREIGN KEY(response_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(candidate_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
CREATE TABLE agent_loop_events (
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    event_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal>0),
    event TEXT NOT NULL CHECK(json_valid(event)),
    previous_state TEXT NOT NULL CHECK(json_valid(previous_state)),
    update_document TEXT NOT NULL CHECK(json_valid(update_document)),
    model_step_id TEXT NOT NULL REFERENCES agent_decisions(model_step_id),
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(run_id,event_id),
    UNIQUE(run_id,ordinal)
) STRICT;
CREATE TABLE agent_plans (
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    plan_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>0),
    model_step_id TEXT NOT NULL UNIQUE REFERENCES agent_decisions(model_step_id),
    proposal_ref TEXT NOT NULL REFERENCES artifacts(id),
    document TEXT NOT NULL CHECK(json_valid(document)),
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id,plan_id,version)
) STRICT;
CREATE TABLE agent_replans (
    model_step_id TEXT PRIMARY KEY NOT NULL REFERENCES agent_decisions(model_step_id),
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    reason_ref TEXT NOT NULL REFERENCES artifacts(id),
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE question_candidate_sources (
    request_id TEXT PRIMARY KEY NOT NULL REFERENCES question_proposals(request_id),
    model_step_id TEXT NOT NULL UNIQUE REFERENCES role_candidates(model_step_id),
    decision TEXT NOT NULL CHECK(json_valid(decision))
) STRICT;
CREATE TABLE role_tool_groups (
    group_ref TEXT PRIMARY KEY NOT NULL,
    model_step_id TEXT NOT NULL UNIQUE,
    attempt_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    document TEXT NOT NULL CHECK(json_valid(document)),
    UNIQUE(group_ref,model_step_id,attempt_id,run_id),
    FOREIGN KEY(model_step_id,attempt_id,run_id) REFERENCES role_candidates(model_step_id,attempt_id,run_id),
    FOREIGN KEY(group_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
CREATE TABLE agent_completion_candidates (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    plan_version INTEGER NOT NULL,
    model_step_id TEXT NOT NULL UNIQUE REFERENCES agent_decisions(model_step_id),
    report_ref TEXT NOT NULL REFERENCES artifacts(id),
    basis TEXT NOT NULL CHECK(json_valid(basis)),
    recorded_at TEXT NOT NULL,
    FOREIGN KEY(run_id,plan_id,plan_version) REFERENCES agent_plans(run_id,plan_id,version)
) STRICT;
CREATE TABLE agent_plan_heads (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES agent_configurations(run_id),
    plan_id TEXT,
    plan_version INTEGER,
    generation INTEGER NOT NULL DEFAULT 0 CHECK(generation>=0),
    FOREIGN KEY(run_id,plan_id,plan_version) REFERENCES agent_plans(run_id,plan_id,version),
    CHECK((plan_id IS NULL)=(plan_version IS NULL))
) STRICT;
CREATE TABLE agent_plan_invalidations (
    run_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    plan_version INTEGER NOT NULL,
    reason TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(run_id,plan_id,plan_version),
    FOREIGN KEY(run_id,plan_id,plan_version) REFERENCES agent_plans(run_id,plan_id,version)
) STRICT;
CREATE TABLE agent_step_acceptances (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    plan_version INTEGER NOT NULL,
    step_id TEXT NOT NULL,
    model_step_id TEXT NOT NULL UNIQUE REFERENCES agent_decisions(model_step_id),
    basis TEXT NOT NULL CHECK(json_valid(basis)),
    evidence TEXT NOT NULL CHECK(json_valid(evidence)),
    recorded_at TEXT NOT NULL,
    FOREIGN KEY(run_id,plan_id,plan_version) REFERENCES agent_plans(run_id,plan_id,version)
) STRICT;
CREATE TABLE model_replay_sources (
    response_ref TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL,
    model_step_id TEXT NOT NULL UNIQUE,
    attempt_id TEXT NOT NULL,
    group_ref TEXT UNIQUE,
    result_ref TEXT UNIQUE,
    document TEXT NOT NULL CHECK(json_valid(document)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL,
    CHECK((group_ref IS NULL)=(result_ref IS NULL)),
    FOREIGN KEY(response_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(model_step_id,run_id) REFERENCES model_steps(id,run_id),
    FOREIGN KEY(attempt_id,model_step_id,run_id) REFERENCES model_attempts(id,model_step_id,run_id),
    FOREIGN KEY(group_ref) REFERENCES role_tool_groups(group_ref),
    FOREIGN KEY(result_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
CREATE TABLE role_tool_mappings (
    call_id TEXT PRIMARY KEY NOT NULL,
    group_ref TEXT NOT NULL,
    model_step_id TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    provider_call_id TEXT NOT NULL,
    provider_name TEXT NOT NULL,
    document TEXT NOT NULL CHECK(json_valid(document)),
    UNIQUE(group_ref,ordinal),
    UNIQUE(attempt_id,provider_call_id),
    FOREIGN KEY(group_ref,model_step_id,attempt_id,run_id)
        REFERENCES role_tool_groups(group_ref,model_step_id,attempt_id,run_id)
) STRICT;
CREATE TABLE tool_group_results (
    group_ref TEXT PRIMARY KEY NOT NULL REFERENCES role_tool_groups(group_ref),
    run_id TEXT NOT NULL REFERENCES runs(id),
    evidence_ref TEXT NOT NULL,
    document TEXT NOT NULL CHECK(json_valid(document)),
    recorded_at TEXT NOT NULL,
    FOREIGN KEY(evidence_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
CREATE TABLE agent_acceptance_invalidations (
    acceptance_id TEXT PRIMARY KEY NOT NULL REFERENCES agent_step_acceptances(id),
    reason TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE tool_group_closures (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES role_tool_mappings(call_id),
    group_ref TEXT NOT NULL REFERENCES role_tool_groups(group_ref),
    run_id TEXT NOT NULL REFERENCES runs(id),
    reason TEXT NOT NULL CHECK(reason IN ('superseded','denied')),
    evidence_ref TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY(evidence_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
INSERT INTO agent_role_configurations(rowid,run_id,role,dispatch_spec,dispatch_hash,instruction_ref,instruction_hash,instruction_version,expected_output_schema,created_at)
SELECT original_rowid,run_id,role,dispatch_spec,dispatch_hash,instruction_ref,instruction_hash,instruction_version,expected_output_schema,created_at FROM compactor_upgrade_agent_role_configurations;
INSERT INTO model_steps(rowid,id,run_id,request_id,role,expected_output_schema,request,request_hash,basis,input_artifact_id,input_hash,input_bound,counter_version,version,status,current_attempt_id,accepted_attempt_id,response_ref,created_at)
SELECT original_rowid,id,run_id,request_id,role,expected_output_schema,request,request_hash,basis,input_artifact_id,input_hash,input_bound,counter_version,version,'prepared',NULL,NULL,NULL,created_at FROM compactor_upgrade_model_steps;
INSERT INTO agent_role_requests(rowid,id,run_id,role,identity,origin,purpose_ref,plan_step_id,based_input_seq,context_revision,created_at)
SELECT original_rowid,id,run_id,role,identity,origin,purpose_ref,plan_step_id,based_input_seq,context_revision,created_at FROM compactor_upgrade_agent_role_requests;
INSERT INTO model_attempts(rowid,id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,request_id,request,status,reserved_tokens,reserved_seconds,charged_tokens,measurement_quality,usage,currency_cost,price_version,response_ref,result,error_code,local_finished_at,local_retirement_ref,reserved_at,started_at,retry_at,retry_ref)
SELECT original_rowid,id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,request_id,request,status,reserved_tokens,reserved_seconds,charged_tokens,measurement_quality,usage,currency_cost,price_version,response_ref,result,error_code,local_finished_at,local_retirement_ref,reserved_at,started_at,retry_at,retry_ref FROM compactor_upgrade_model_attempts;
INSERT INTO agent_decisions(rowid,model_step_id,run_id,attempt_id,response_ref,role,document,candidate_ref,candidate_hash,candidate_document,created_at)
SELECT original_rowid,model_step_id,run_id,attempt_id,response_ref,role,document,candidate_ref,candidate_hash,candidate_document,created_at FROM compactor_upgrade_agent_decisions;
INSERT INTO model_retirements(rowid,id,attempt_id,execution_epoch,worker_id,request_task_done,provider_closed,recorded_at)
SELECT original_rowid,id,attempt_id,execution_epoch,worker_id,request_task_done,provider_closed,recorded_at FROM compactor_upgrade_model_retirements;
INSERT INTO model_usage_evidence(rowid,attempt_id,evidence_id,revision,usage,usage_hash,charged_tokens,recorded_at)
SELECT original_rowid,attempt_id,evidence_id,revision,usage,usage_hash,charged_tokens,recorded_at FROM compactor_upgrade_model_usage_evidence;
INSERT INTO role_candidates(rowid,model_step_id,run_id,attempt_id,response_ref,role,kind,source,trusted_context,adoption_hash,candidate_ref,candidate_hash,candidate_document,decision,created_at)
SELECT original_rowid,model_step_id,run_id,attempt_id,response_ref,role,kind,source,trusted_context,adoption_hash,candidate_ref,candidate_hash,candidate_document,decision,created_at FROM compactor_upgrade_role_candidates;
INSERT INTO agent_loop_events(rowid,run_id,event_id,ordinal,event,previous_state,update_document,model_step_id,recorded_at)
SELECT original_rowid,run_id,event_id,ordinal,event,previous_state,update_document,model_step_id,recorded_at FROM compactor_upgrade_agent_loop_events;
INSERT INTO agent_plans(rowid,run_id,plan_id,version,model_step_id,proposal_ref,document,created_at)
SELECT original_rowid,run_id,plan_id,version,model_step_id,proposal_ref,document,created_at FROM compactor_upgrade_agent_plans;
INSERT INTO agent_replans(rowid,model_step_id,run_id,reason_ref,recorded_at)
SELECT original_rowid,model_step_id,run_id,reason_ref,recorded_at FROM compactor_upgrade_agent_replans;
INSERT INTO question_candidate_sources(rowid,request_id,model_step_id,decision)
SELECT original_rowid,request_id,model_step_id,decision FROM compactor_upgrade_question_candidate_sources;
INSERT INTO role_tool_groups(rowid,group_ref,model_step_id,attempt_id,run_id,document)
SELECT original_rowid,group_ref,model_step_id,attempt_id,run_id,document FROM compactor_upgrade_role_tool_groups;
INSERT INTO agent_completion_candidates(rowid,id,run_id,plan_id,plan_version,model_step_id,report_ref,basis,recorded_at)
SELECT original_rowid,id,run_id,plan_id,plan_version,model_step_id,report_ref,basis,recorded_at FROM compactor_upgrade_agent_completion_candidates;
INSERT INTO agent_plan_heads(rowid,run_id,plan_id,plan_version,generation)
SELECT original_rowid,run_id,plan_id,plan_version,generation FROM compactor_upgrade_agent_plan_heads;
INSERT INTO agent_plan_invalidations(rowid,run_id,plan_id,plan_version,reason,recorded_at)
SELECT original_rowid,run_id,plan_id,plan_version,reason,recorded_at FROM compactor_upgrade_agent_plan_invalidations;
INSERT INTO agent_step_acceptances(rowid,id,run_id,plan_id,plan_version,step_id,model_step_id,basis,evidence,recorded_at)
SELECT original_rowid,id,run_id,plan_id,plan_version,step_id,model_step_id,basis,evidence,recorded_at FROM compactor_upgrade_agent_step_acceptances;
INSERT INTO model_replay_sources(rowid,response_ref,run_id,model_step_id,attempt_id,group_ref,result_ref,document,binding_hash,created_at)
SELECT original_rowid,response_ref,run_id,model_step_id,attempt_id,group_ref,result_ref,document,binding_hash,created_at FROM compactor_upgrade_model_replay_sources;
INSERT INTO role_tool_mappings(rowid,call_id,group_ref,model_step_id,attempt_id,run_id,ordinal,provider_call_id,provider_name,document)
SELECT original_rowid,call_id,group_ref,model_step_id,attempt_id,run_id,ordinal,provider_call_id,provider_name,document FROM compactor_upgrade_role_tool_mappings;
INSERT INTO tool_group_results(rowid,group_ref,run_id,evidence_ref,document,recorded_at)
SELECT original_rowid,group_ref,run_id,evidence_ref,document,recorded_at FROM compactor_upgrade_tool_group_results;
INSERT INTO agent_acceptance_invalidations(rowid,acceptance_id,reason,recorded_at)
SELECT original_rowid,acceptance_id,reason,recorded_at FROM compactor_upgrade_agent_acceptance_invalidations;
INSERT INTO tool_group_closures(rowid,call_id,group_ref,run_id,reason,evidence_ref,recorded_at)
SELECT original_rowid,call_id,group_ref,run_id,reason,evidence_ref,recorded_at FROM compactor_upgrade_tool_group_closures;
UPDATE model_steps SET current_attempt_id=(SELECT current_attempt_id FROM compactor_upgrade_model_steps old WHERE old.id=model_steps.id),accepted_attempt_id=(SELECT accepted_attempt_id FROM compactor_upgrade_model_steps old WHERE old.id=model_steps.id),response_ref=(SELECT response_ref FROM compactor_upgrade_model_steps old WHERE old.id=model_steps.id),status=(SELECT status FROM compactor_upgrade_model_steps old WHERE old.id=model_steps.id);
CREATE UNIQUE INDEX one_live_model_attempt_per_run ON model_attempts(run_id)
WHERE local_retirement_ref IS NULL;
CREATE TRIGGER agent_acceptance_decision_binding BEFORE INSERT ON agent_step_acceptances
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND role='evaluator')
BEGIN SELECT RAISE(ABORT,'Acceptance must reference its registered evaluator decision'); END;
CREATE TRIGGER agent_completion_decision_binding BEFORE INSERT ON agent_completion_candidates
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND role='reporter' AND candidate_ref=NEW.report_ref)
BEGIN SELECT RAISE(ABORT,'Completion must reference its registered reporter decision'); END;
CREATE TRIGGER agent_decision_adoption BEFORE INSERT ON agent_decisions
WHEN NOT EXISTS (SELECT 1 FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id
    JOIN artifacts p ON p.id=NEW.candidate_ref
    WHERE s.id=NEW.model_step_id AND s.run_id=NEW.run_id AND s.role=NEW.role AND s.status='completed'
    AND s.accepted_attempt_id=NEW.attempt_id AND s.response_ref=NEW.response_ref
    AND a.status='completed' AND a.response_ref=NEW.response_ref AND a.local_retirement_ref IS NOT NULL
    AND p.run_id=NEW.run_id AND p.classification='restricted_raw' AND p.content_hash=NEW.candidate_hash)
BEGIN SELECT RAISE(ABORT,'Agent decision requires its adopted model response and candidate'); END;
CREATE TRIGGER agent_plan_decision_binding BEFORE INSERT ON agent_plans
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND role='planner' AND candidate_ref=NEW.proposal_ref)
BEGIN SELECT RAISE(ABORT,'Plan must reference its registered planner decision'); END;
CREATE TRIGGER agent_plan_head_version BEFORE UPDATE ON agent_plan_heads
WHEN NEW.run_id<>OLD.run_id OR NEW.generation<>OLD.generation+1
BEGIN SELECT RAISE(ABORT,'Plan pointer requires a monotone generation'); END;
CREATE TRIGGER agent_replan_decision_binding BEFORE INSERT ON agent_replans
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND role IN ('actor','evaluator') AND candidate_ref=NEW.reason_ref)
BEGIN SELECT RAISE(ABORT,'Replan must reference its registered role decision'); END;
CREATE TRIGGER agent_role_configuration_binding BEFORE INSERT ON agent_role_configurations
WHEN json_extract(NEW.dispatch_spec,'$.run_id') IS NOT NEW.run_id
    OR json_extract(NEW.dispatch_spec,'$.role') IS NOT NEW.role
    OR NOT EXISTS (SELECT 1 FROM artifacts a WHERE a.id=NEW.instruction_ref AND a.run_id=NEW.run_id
        AND a.kind='context_instruction' AND a.classification='restricted_raw' AND a.content_hash=NEW.instruction_hash)
BEGIN SELECT RAISE(ABORT,'Role configuration requires its exact trusted instruction'); END;
CREATE TRIGGER agent_role_request_binding BEFORE INSERT ON agent_role_requests
WHEN json_extract(NEW.identity,'$.run_id') IS NOT NEW.run_id
    OR NOT EXISTS (SELECT 1 FROM runs r WHERE r.id=NEW.run_id
        AND r.execution_epoch=json_extract(NEW.identity,'$.execution_epoch')
        AND r.graph_thread_id=json_extract(NEW.identity,'$.graph_thread_id')
        AND r.applied_input_seq=NEW.based_input_seq AND r.received_input_seq=NEW.based_input_seq
        AND r.context_revision=NEW.context_revision AND r.status='running')
BEGIN SELECT RAISE(ABORT,'Role request requires its current Run and input basis'); END;
CREATE TRIGGER final_model_attempt BEFORE UPDATE OF status ON model_attempts
WHEN OLD.status NOT IN ('reserved','requesting') AND NEW.status <> OLD.status
BEGIN SELECT RAISE(ABORT,'Model attempt terminal status is immutable'); END;
CREATE TRIGGER immutable_agent_acceptance BEFORE UPDATE ON agent_step_acceptances
BEGIN SELECT RAISE(ABORT,'Step acceptance is immutable'); END;
CREATE TRIGGER immutable_agent_acceptance_invalidation BEFORE UPDATE ON agent_acceptance_invalidations
BEGIN SELECT RAISE(ABORT,'Acceptance invalidation is immutable'); END;
CREATE TRIGGER immutable_agent_completion BEFORE UPDATE ON agent_completion_candidates
BEGIN SELECT RAISE(ABORT,'Completion candidate is immutable'); END;
CREATE TRIGGER immutable_agent_decision BEFORE UPDATE ON agent_decisions
BEGIN SELECT RAISE(ABORT,'Agent decision is immutable'); END;
CREATE TRIGGER immutable_agent_loop_event BEFORE UPDATE ON agent_loop_events
BEGIN SELECT RAISE(ABORT,'Loop event is immutable'); END;
CREATE TRIGGER immutable_agent_plan BEFORE UPDATE ON agent_plans
BEGIN SELECT RAISE(ABORT,'Agent plan is immutable'); END;
CREATE TRIGGER immutable_agent_plan_invalidation BEFORE UPDATE ON agent_plan_invalidations
BEGIN SELECT RAISE(ABORT,'Plan invalidation is immutable'); END;
CREATE TRIGGER immutable_agent_replan BEFORE UPDATE ON agent_replans
BEGIN SELECT RAISE(ABORT,'Replan is immutable'); END;
CREATE TRIGGER immutable_agent_role_configuration BEFORE UPDATE ON agent_role_configurations
BEGIN SELECT RAISE(ABORT,'Role configuration is immutable'); END;
CREATE TRIGGER immutable_agent_role_request BEFORE UPDATE ON agent_role_requests
BEGIN SELECT RAISE(ABORT,'Role request is immutable'); END;
CREATE TRIGGER immutable_attempt_identity BEFORE UPDATE OF
    id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,request_id,request,
    reserved_tokens,reserved_seconds,reserved_at ON model_attempts
BEGIN SELECT RAISE(ABORT,'Model attempt identity is immutable'); END;
CREATE TRIGGER immutable_model_adoption BEFORE UPDATE OF accepted_attempt_id,response_ref ON model_steps
WHEN OLD.accepted_attempt_id IS NOT NULL AND
    (NEW.accepted_attempt_id IS NOT OLD.accepted_attempt_id OR NEW.response_ref IS NOT OLD.response_ref)
BEGIN SELECT RAISE(ABORT,'Model adoption is immutable'); END;
CREATE TRIGGER immutable_model_attempt_result BEFORE UPDATE OF result,response_ref ON model_attempts
WHEN OLD.result IS NOT NULL AND (NEW.result IS NOT OLD.result OR NEW.response_ref IS NOT OLD.response_ref)
BEGIN SELECT RAISE(ABORT,'Model attempt result is immutable'); END;
CREATE TRIGGER immutable_model_replay BEFORE UPDATE ON model_replay_sources
BEGIN SELECT RAISE(ABORT,'Model replay is immutable'); END;
CREATE TRIGGER immutable_model_step_input BEFORE UPDATE OF
    id,run_id,request_id,role,expected_output_schema,request,request_hash,basis,
    input_artifact_id,input_hash,input_bound,counter_version,created_at ON model_steps
BEGIN SELECT RAISE(ABORT,'Model step input is immutable'); END;
CREATE TRIGGER immutable_question_candidate BEFORE UPDATE ON question_candidate_sources
BEGIN SELECT RAISE(ABORT, 'Question candidate binding is immutable'); END;
CREATE TRIGGER immutable_retirement BEFORE UPDATE ON model_retirements
BEGIN SELECT RAISE(ABORT,'Model retirement is immutable'); END;
CREATE TRIGGER immutable_role_candidates BEFORE UPDATE ON role_candidates
BEGIN SELECT RAISE(ABORT,'Role candidate is immutable'); END;
CREATE TRIGGER immutable_role_tool_groups BEFORE UPDATE ON role_tool_groups
BEGIN SELECT RAISE(ABORT,'Native tool group is immutable'); END;
CREATE TRIGGER immutable_role_tool_mappings BEFORE UPDATE ON role_tool_mappings
BEGIN SELECT RAISE(ABORT,'Native tool mapping is immutable'); END;
CREATE TRIGGER immutable_tool_group_closure BEFORE UPDATE ON tool_group_closures
BEGIN SELECT RAISE(ABORT,'Tool group closure is immutable'); END;
CREATE TRIGGER immutable_tool_group_result BEFORE UPDATE ON tool_group_results
BEGIN SELECT RAISE(ABORT,'Tool group result is immutable'); END;
CREATE TRIGGER immutable_usage_evidence BEFORE UPDATE ON model_usage_evidence
BEGIN SELECT RAISE(ABORT,'Model usage evidence is immutable'); END;
CREATE TRIGGER model_attempt_limits_mode BEFORE INSERT ON model_attempts
WHEN NOT EXISTS (
    SELECT 1 FROM run_configurations c WHERE c.run_id=NEW.run_id AND (
        (c.budget_limits IS NOT NULL AND c.deadline_at IS NOT NULL
            AND json_extract(c.config_snapshot,'$.schema_version') IS NOT 2
            AND json_type(c.config_snapshot,'$.execution_limits') IS NULL
            AND NEW.attempt_no<=100
            AND json_extract(NEW.request,'$.contract_version') IS NOT 'model-attempt.v1')
        OR (c.budget_limits IS NULL AND c.deadline_at IS NULL
            AND json_type(c.config_snapshot,'$.schema_version') IS 'integer'
            AND json_extract(c.config_snapshot,'$.schema_version') IS 2
            AND json_extract(c.config_snapshot,'$.execution_limits.mode') IS 'loop_only.v1'
            AND json_extract(NEW.request,'$.contract_version') IS 'model-attempt.v1'
            AND json_extract(NEW.request,'$.step.contract_version') IS 'model.v2'
            AND json_type(NEW.request,'$.attempt_no') IS 'integer'
            AND json_extract(NEW.request,'$.attempt_no') IS NEW.attempt_no
            AND json_extract(NEW.request,'$.attempt_id') IS NEW.id
            AND json_extract(NEW.request,'$.request_id') IS NEW.request_id
            AND json_type(NEW.request,'$.execution_epoch') IS 'integer'
            AND json_extract(NEW.request,'$.execution_epoch') IS NEW.execution_epoch
            AND json_extract(NEW.request,'$.step.model_step_id') IS NEW.model_step_id
            AND json_extract(NEW.request,'$.step.context.run_id') IS NEW.run_id)))
BEGIN SELECT RAISE(ABORT,'Model attempt requires its original Run limits and protocol'); END;
CREATE TRIGGER question_candidate_binding BEFORE INSERT ON question_candidate_sources
WHEN NOT EXISTS (
    SELECT 1 FROM question_proposals q JOIN role_candidates r ON r.run_id=q.run_id
    WHERE q.request_id=NEW.request_id AND r.model_step_id=NEW.model_step_id
        AND r.kind='ask_question' AND r.decision=NEW.decision
        AND json_extract(r.decision,'$.value.question_key')=q.question_key
        AND json_extract(r.decision,'$.value.source.basis.execution_epoch')=q.execution_epoch
)
BEGIN SELECT RAISE(ABORT, 'Question must bind its original registered candidate'); END;
CREATE TRIGGER replay_requires_adopted_retired_model BEFORE INSERT ON model_replay_sources
WHEN NOT EXISTS (
    SELECT 1 FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id
    JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id
    WHERE s.id=NEW.model_step_id AND s.run_id=NEW.run_id AND s.status='completed'
      AND a.id=NEW.attempt_id AND a.status='completed' AND s.response_ref=NEW.response_ref
      AND a.response_ref=NEW.response_ref AND r.request_task_done=1 AND r.provider_closed=1
      AND a.execution_epoch=r.execution_epoch AND a.worker_id=r.worker_id
) OR (NEW.group_ref IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM role_tool_groups g JOIN tool_group_results r USING(group_ref,run_id)
    WHERE g.group_ref=NEW.group_ref AND g.run_id=NEW.run_id AND g.model_step_id=NEW.model_step_id
      AND g.attempt_id=NEW.attempt_id AND r.evidence_ref=NEW.result_ref
))
BEGIN SELECT RAISE(ABORT,'Replay requires adopted retirement and a complete original tool group'); END;
CREATE TRIGGER retained_agent_acceptance BEFORE DELETE ON agent_step_acceptances
BEGIN SELECT RAISE(ABORT,'Step acceptance is retained'); END;
CREATE TRIGGER retained_agent_acceptance_invalidation BEFORE DELETE ON agent_acceptance_invalidations
BEGIN SELECT RAISE(ABORT,'Acceptance invalidation is retained'); END;
CREATE TRIGGER retained_agent_completion BEFORE DELETE ON agent_completion_candidates
BEGIN SELECT RAISE(ABORT,'Completion candidate is retained'); END;
CREATE TRIGGER retained_agent_decision BEFORE DELETE ON agent_decisions
BEGIN SELECT RAISE(ABORT,'Agent decision is retained'); END;
CREATE TRIGGER retained_agent_loop_event BEFORE DELETE ON agent_loop_events
BEGIN SELECT RAISE(ABORT,'Loop event is retained'); END;
CREATE TRIGGER retained_agent_plan BEFORE DELETE ON agent_plans
BEGIN SELECT RAISE(ABORT,'Agent plan is retained'); END;
CREATE TRIGGER retained_agent_plan_head BEFORE DELETE ON agent_plan_heads
BEGIN SELECT RAISE(ABORT,'Plan pointer is retained'); END;
CREATE TRIGGER retained_agent_plan_invalidation BEFORE DELETE ON agent_plan_invalidations
BEGIN SELECT RAISE(ABORT,'Plan invalidation is retained'); END;
CREATE TRIGGER retained_agent_replan BEFORE DELETE ON agent_replans
BEGIN SELECT RAISE(ABORT,'Replan is retained'); END;
CREATE TRIGGER retained_agent_role_configuration BEFORE DELETE ON agent_role_configurations
BEGIN SELECT RAISE(ABORT,'Role configuration is retained'); END;
CREATE TRIGGER retained_agent_role_request BEFORE DELETE ON agent_role_requests
BEGIN SELECT RAISE(ABORT,'Role request is retained'); END;
CREATE TRIGGER retained_model_attempts BEFORE DELETE ON model_attempts
BEGIN SELECT RAISE(ABORT,'Model attempt history is retained'); END;
CREATE TRIGGER retained_model_replay BEFORE DELETE ON model_replay_sources
BEGIN SELECT RAISE(ABORT,'Model replay history is retained'); END;
CREATE TRIGGER retained_model_retirements BEFORE DELETE ON model_retirements
BEGIN SELECT RAISE(ABORT,'Model retirement history is retained'); END;
CREATE TRIGGER retained_model_steps BEFORE DELETE ON model_steps
BEGIN SELECT RAISE(ABORT,'Model step history is retained'); END;
CREATE TRIGGER retained_model_usage BEFORE DELETE ON model_usage_evidence
BEGIN SELECT RAISE(ABORT,'Model usage history is retained'); END;
CREATE TRIGGER retained_question_candidate BEFORE DELETE ON question_candidate_sources
BEGIN SELECT RAISE(ABORT, 'Question candidate binding is retained'); END;
CREATE TRIGGER retained_role_candidates BEFORE DELETE ON role_candidates
BEGIN SELECT RAISE(ABORT,'Role candidate history is retained'); END;
CREATE TRIGGER retained_role_tool_groups BEFORE DELETE ON role_tool_groups
BEGIN SELECT RAISE(ABORT,'Native tool group history is retained'); END;
CREATE TRIGGER retained_role_tool_mappings BEFORE DELETE ON role_tool_mappings
BEGIN SELECT RAISE(ABORT,'Native tool mapping history is retained'); END;
CREATE TRIGGER retained_tool_group_closure BEFORE DELETE ON tool_group_closures
BEGIN SELECT RAISE(ABORT,'Tool group closure is retained'); END;
CREATE TRIGGER retained_tool_group_result BEFORE DELETE ON tool_group_results
BEGIN SELECT RAISE(ABORT,'Tool group result is retained'); END;
CREATE TRIGGER role_candidate_requires_adoption BEFORE INSERT ON role_candidates
WHEN NOT EXISTS (
    SELECT 1 FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id
    JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id
        AND r.execution_epoch=a.execution_epoch AND r.worker_id=a.worker_id
    JOIN run_configurations c ON c.run_id=s.run_id
    WHERE s.id=NEW.model_step_id AND s.run_id=NEW.run_id AND s.role=NEW.role
        AND s.status='completed' AND a.status='completed'
        AND a.id=NEW.attempt_id AND s.response_ref=NEW.response_ref AND a.response_ref=NEW.response_ref
        AND json_extract(s.request,'$.contract_version')='model.v2'
        AND (
            (json_extract(a.request,'$.contract_version')='model.v2'
                AND c.budget_limits IS NOT NULL AND c.deadline_at IS NOT NULL
                AND json_extract(c.config_snapshot,'$.schema_version') IS NOT 2
                AND json_type(c.config_snapshot,'$.execution_limits') IS NULL)
            OR (
                c.budget_limits IS NULL AND c.deadline_at IS NULL
                AND json_type(c.config_snapshot,'$.schema_version') IS 'integer'
                AND json_extract(c.config_snapshot,'$.schema_version') IS 2
                AND json_extract(c.config_snapshot,'$.execution_limits.mode') IS 'loop_only.v1'
                AND json_extract(a.request,'$.contract_version') IS 'model-attempt.v1'
                AND json_extract(a.result,'$.contract_version') IS 'model-attempt.v1'
                AND r.request_task_done=1 AND r.provider_closed=1 AND a.local_finished_at IS NOT NULL
                AND json_extract(a.request,'$.attempt_id') IS a.id
                AND json_extract(a.request,'$.attempt_no') IS a.attempt_no
                AND json_extract(a.request,'$.request_id') IS a.request_id
                AND json_extract(a.request,'$.execution_epoch') IS a.execution_epoch
                AND json_extract(a.request,'$.step.model_step_id') IS s.id
                AND json_extract(a.request,'$.step.context.run_id') IS s.run_id
                AND json_extract(a.result,'$.attempt_id') IS a.id
                AND json_extract(a.result,'$.attempt_no') IS a.attempt_no
                AND json_extract(a.result,'$.status') IS 'completed'
                AND json_extract(a.result,'$.response_complete') IS 1
                AND json_extract(a.result,'$.response_ref.artifact_id') IS a.response_ref
            )
        )
)
BEGIN SELECT RAISE(ABORT,'Role candidate requires an adopted retired response in its original protocol'); END;
CREATE TRIGGER role_mapping_matches_group BEFORE INSERT ON role_tool_mappings
WHEN NOT EXISTS (
    SELECT 1 FROM role_tool_groups g WHERE g.group_ref=NEW.group_ref
      AND json_extract(g.document,'$.calls[' || NEW.ordinal || ']')=NEW.document
      AND json_extract(NEW.document,'$.call_id')=NEW.call_id
      AND json_extract(NEW.document,'$.ordinal')=NEW.ordinal
      AND json_extract(NEW.document,'$.provider_call_id')=NEW.provider_call_id
      AND json_extract(NEW.document,'$.provider_name')=NEW.provider_name
)
BEGIN SELECT RAISE(ABORT,'Native mapping must match the original immutable group'); END;
CREATE TRIGGER tool_group_closure_binding BEFORE INSERT ON tool_group_closures
WHEN NOT EXISTS (SELECT 1 FROM role_tool_mappings m WHERE m.call_id=NEW.call_id
    AND m.group_ref=NEW.group_ref AND m.run_id=NEW.run_id)
    OR EXISTS (SELECT 1 FROM tool_calls c WHERE c.id=NEW.call_id AND c.status IN ('started','unknown'))
BEGIN SELECT RAISE(ABORT,'Closure requires an original unreserved call'); END;
CREATE TRIGGER tool_group_result_binding BEFORE INSERT ON tool_group_results
WHEN NOT EXISTS (SELECT 1 FROM role_tool_groups g WHERE g.group_ref=NEW.group_ref AND g.run_id=NEW.run_id)
BEGIN SELECT RAISE(ABORT,'Tool result group belongs to its original Run'); END;
CREATE TRIGGER verify_retirement_reference BEFORE UPDATE OF local_retirement_ref ON model_attempts
WHEN NEW.local_retirement_ref IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM model_retirements WHERE id=NEW.local_retirement_ref AND attempt_id=NEW.id
    AND execution_epoch=NEW.execution_epoch AND worker_id=NEW.worker_id
)
BEGIN SELECT RAISE(ABORT,'Model retirement must match the actual attempt'); END;
DROP TABLE compactor_upgrade_tool_group_closures;
DROP TABLE compactor_upgrade_agent_acceptance_invalidations;
DROP TABLE compactor_upgrade_tool_group_results;
DROP TABLE compactor_upgrade_role_tool_mappings;
DROP TABLE compactor_upgrade_model_replay_sources;
DROP TABLE compactor_upgrade_agent_step_acceptances;
DROP TABLE compactor_upgrade_agent_plan_invalidations;
DROP TABLE compactor_upgrade_agent_plan_heads;
DROP TABLE compactor_upgrade_agent_completion_candidates;
DROP TABLE compactor_upgrade_role_tool_groups;
DROP TABLE compactor_upgrade_question_candidate_sources;
DROP TABLE compactor_upgrade_agent_replans;
DROP TABLE compactor_upgrade_agent_plans;
DROP TABLE compactor_upgrade_agent_loop_events;
DROP TABLE compactor_upgrade_role_candidates;
DROP TABLE compactor_upgrade_model_usage_evidence;
DROP TABLE compactor_upgrade_model_retirements;
DROP TABLE compactor_upgrade_agent_decisions;
DROP TABLE compactor_upgrade_model_attempts;
DROP TABLE compactor_upgrade_agent_role_requests;
DROP TABLE compactor_upgrade_model_steps;
DROP TABLE compactor_upgrade_agent_role_configurations;
