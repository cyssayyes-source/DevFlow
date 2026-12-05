CREATE TABLE agent_configurations (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES runs(id),
    requirements TEXT NOT NULL CHECK(json_valid(requirements)),
    loop_policy TEXT NOT NULL CHECK(json_valid(loop_policy)),
    created_at TEXT NOT NULL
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
CREATE TABLE agent_acceptance_invalidations (
    acceptance_id TEXT PRIMARY KEY NOT NULL REFERENCES agent_step_acceptances(id),
    reason TEXT NOT NULL,
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TABLE agent_replans (
    model_step_id TEXT PRIMARY KEY NOT NULL REFERENCES agent_decisions(model_step_id),
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    reason_ref TEXT NOT NULL REFERENCES artifacts(id),
    recorded_at TEXT NOT NULL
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
CREATE TABLE agent_loop_states (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES agent_configurations(run_id),
    version INTEGER NOT NULL DEFAULT 0 CHECK(version>=0),
    document TEXT NOT NULL CHECK(json_valid(document))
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
CREATE TRIGGER agent_decision_adoption BEFORE INSERT ON agent_decisions
WHEN NOT EXISTS (SELECT 1 FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id
    JOIN artifacts p ON p.id=NEW.candidate_ref
    WHERE s.id=NEW.model_step_id AND s.run_id=NEW.run_id AND s.role=NEW.role AND s.status='completed'
    AND s.accepted_attempt_id=NEW.attempt_id AND s.response_ref=NEW.response_ref
    AND a.status='completed' AND a.response_ref=NEW.response_ref AND a.local_retirement_ref IS NOT NULL
    AND p.run_id=NEW.run_id AND p.classification='restricted_raw' AND p.content_hash=NEW.candidate_hash)
BEGIN SELECT RAISE(ABORT,'Agent decision requires its adopted model response and candidate'); END;
CREATE TRIGGER immutable_agent_configuration BEFORE UPDATE ON agent_configurations
BEGIN SELECT RAISE(ABORT,'Agent configuration is immutable'); END;
CREATE TRIGGER agent_plan_decision_binding BEFORE INSERT ON agent_plans
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND role='planner' AND candidate_ref=NEW.proposal_ref)
BEGIN SELECT RAISE(ABORT,'Plan must reference its registered planner decision'); END;
CREATE TRIGGER agent_acceptance_decision_binding BEFORE INSERT ON agent_step_acceptances
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND role='evaluator')
BEGIN SELECT RAISE(ABORT,'Acceptance must reference its registered evaluator decision'); END;
CREATE TRIGGER agent_completion_decision_binding BEFORE INSERT ON agent_completion_candidates
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND role='reporter' AND candidate_ref=NEW.report_ref)
BEGIN SELECT RAISE(ABORT,'Completion must reference its registered reporter decision'); END;
CREATE TRIGGER agent_replan_decision_binding BEFORE INSERT ON agent_replans
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND role IN ('actor','evaluator') AND candidate_ref=NEW.reason_ref)
BEGIN SELECT RAISE(ABORT,'Replan must reference its registered role decision'); END;
CREATE TRIGGER agent_plan_head_version BEFORE UPDATE ON agent_plan_heads
WHEN NEW.run_id<>OLD.run_id OR NEW.generation<>OLD.generation+1
BEGIN SELECT RAISE(ABORT,'Plan pointer requires a monotone generation'); END;
CREATE TRIGGER agent_loop_state_version BEFORE UPDATE ON agent_loop_states
WHEN NEW.run_id<>OLD.run_id OR NEW.version<>OLD.version+1 OR NOT EXISTS (
    SELECT 1 FROM agent_loop_events e WHERE e.run_id=NEW.run_id AND e.ordinal=NEW.version
    AND e.previous_state=OLD.document AND json_extract(e.update_document,'$.value.state')=json_extract(NEW.document,'$.value'))
BEGIN SELECT RAISE(ABORT,'Loop state requires its committed event transition'); END;
CREATE TRIGGER immutable_agent_decision BEFORE UPDATE ON agent_decisions
BEGIN SELECT RAISE(ABORT,'Agent decision is immutable'); END;
CREATE TRIGGER immutable_agent_plan BEFORE UPDATE ON agent_plans
BEGIN SELECT RAISE(ABORT,'Agent plan is immutable'); END;
CREATE TRIGGER immutable_agent_plan_invalidation BEFORE UPDATE ON agent_plan_invalidations
BEGIN SELECT RAISE(ABORT,'Plan invalidation is immutable'); END;
CREATE TRIGGER immutable_agent_acceptance BEFORE UPDATE ON agent_step_acceptances
BEGIN SELECT RAISE(ABORT,'Step acceptance is immutable'); END;
CREATE TRIGGER immutable_agent_acceptance_invalidation BEFORE UPDATE ON agent_acceptance_invalidations
BEGIN SELECT RAISE(ABORT,'Acceptance invalidation is immutable'); END;
CREATE TRIGGER immutable_agent_replan BEFORE UPDATE ON agent_replans
BEGIN SELECT RAISE(ABORT,'Replan is immutable'); END;
CREATE TRIGGER immutable_agent_completion BEFORE UPDATE ON agent_completion_candidates
BEGIN SELECT RAISE(ABORT,'Completion candidate is immutable'); END;
CREATE TRIGGER immutable_agent_loop_event BEFORE UPDATE ON agent_loop_events
BEGIN SELECT RAISE(ABORT,'Loop event is immutable'); END;
CREATE TRIGGER retained_agent_configuration BEFORE DELETE ON agent_configurations
BEGIN SELECT RAISE(ABORT,'Agent configuration is retained'); END;
CREATE TRIGGER retained_agent_decision BEFORE DELETE ON agent_decisions
BEGIN SELECT RAISE(ABORT,'Agent decision is retained'); END;
CREATE TRIGGER retained_agent_plan BEFORE DELETE ON agent_plans
BEGIN SELECT RAISE(ABORT,'Agent plan is retained'); END;
CREATE TRIGGER retained_agent_plan_invalidation BEFORE DELETE ON agent_plan_invalidations
BEGIN SELECT RAISE(ABORT,'Plan invalidation is retained'); END;
CREATE TRIGGER retained_agent_acceptance BEFORE DELETE ON agent_step_acceptances
BEGIN SELECT RAISE(ABORT,'Step acceptance is retained'); END;
CREATE TRIGGER retained_agent_acceptance_invalidation BEFORE DELETE ON agent_acceptance_invalidations
BEGIN SELECT RAISE(ABORT,'Acceptance invalidation is retained'); END;
CREATE TRIGGER retained_agent_replan BEFORE DELETE ON agent_replans
BEGIN SELECT RAISE(ABORT,'Replan is retained'); END;
CREATE TRIGGER retained_agent_completion BEFORE DELETE ON agent_completion_candidates
BEGIN SELECT RAISE(ABORT,'Completion candidate is retained'); END;
CREATE TRIGGER retained_agent_loop_event BEFORE DELETE ON agent_loop_events
BEGIN SELECT RAISE(ABORT,'Loop event is retained'); END;
CREATE TRIGGER retained_agent_plan_head BEFORE DELETE ON agent_plan_heads
BEGIN SELECT RAISE(ABORT,'Plan pointer is retained'); END;
CREATE TRIGGER retained_agent_loop_state BEFORE DELETE ON agent_loop_states
BEGIN SELECT RAISE(ABORT,'Loop state is retained'); END;
