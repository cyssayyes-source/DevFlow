CREATE TABLE agent_role_configurations (
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    role TEXT NOT NULL CHECK(role IN ('planner','actor','evaluator','reporter')),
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
CREATE TRIGGER agent_role_configuration_binding BEFORE INSERT ON agent_role_configurations
WHEN json_extract(NEW.dispatch_spec,'$.run_id') IS NOT NEW.run_id
    OR json_extract(NEW.dispatch_spec,'$.role') IS NOT NEW.role
    OR NOT EXISTS (SELECT 1 FROM artifacts a WHERE a.id=NEW.instruction_ref AND a.run_id=NEW.run_id
        AND a.kind='context_instruction' AND a.classification='restricted_raw' AND a.content_hash=NEW.instruction_hash)
BEGIN SELECT RAISE(ABORT,'Role configuration requires its exact trusted instruction'); END;
CREATE TRIGGER immutable_agent_role_configuration BEFORE UPDATE ON agent_role_configurations
BEGIN SELECT RAISE(ABORT,'Role configuration is immutable'); END;
CREATE TRIGGER retained_agent_role_configuration BEFORE DELETE ON agent_role_configurations
BEGIN SELECT RAISE(ABORT,'Role configuration is retained'); END;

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
CREATE TRIGGER agent_role_request_binding BEFORE INSERT ON agent_role_requests
WHEN json_extract(NEW.identity,'$.run_id') IS NOT NEW.run_id
    OR NOT EXISTS (SELECT 1 FROM runs r WHERE r.id=NEW.run_id
        AND r.execution_epoch=json_extract(NEW.identity,'$.execution_epoch')
        AND r.graph_thread_id=json_extract(NEW.identity,'$.graph_thread_id')
        AND r.applied_input_seq=NEW.based_input_seq AND r.received_input_seq=NEW.based_input_seq
        AND r.context_revision=NEW.context_revision AND r.status='running')
BEGIN SELECT RAISE(ABORT,'Role request requires its current Run and input basis'); END;
CREATE TRIGGER immutable_agent_role_request BEFORE UPDATE ON agent_role_requests
BEGIN SELECT RAISE(ABORT,'Role request is immutable'); END;
CREATE TRIGGER retained_agent_role_request BEFORE DELETE ON agent_role_requests
BEGIN SELECT RAISE(ABORT,'Role request is retained'); END;
