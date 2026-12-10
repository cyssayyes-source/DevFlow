-- Preserve historical plan completions and admit explicitly plan-free entry answers.
CREATE TEMP TABLE entry_completion_candidates AS
SELECT rowid AS original_rowid,* FROM agent_completion_candidates;
DROP TABLE agent_completion_candidates;
CREATE TABLE agent_completion_candidates (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES agent_configurations(run_id),
    plan_id TEXT,
    plan_version INTEGER,
    model_step_id TEXT NOT NULL UNIQUE REFERENCES agent_decisions(model_step_id),
    report_ref TEXT NOT NULL REFERENCES artifacts(id),
    basis TEXT NOT NULL CHECK(json_valid(basis)),
    recorded_at TEXT NOT NULL,
    CHECK((plan_id IS NULL) = (plan_version IS NULL)),
    FOREIGN KEY(run_id,plan_id,plan_version) REFERENCES agent_plans(run_id,plan_id,version)
) STRICT;
INSERT INTO agent_completion_candidates(rowid,id,run_id,plan_id,plan_version,model_step_id,report_ref,basis,recorded_at)
SELECT original_rowid,id,run_id,plan_id,plan_version,model_step_id,report_ref,basis,recorded_at
FROM entry_completion_candidates;
DROP TABLE entry_completion_candidates;
CREATE TRIGGER agent_completion_decision_binding BEFORE INSERT ON agent_completion_candidates
WHEN NOT EXISTS (SELECT 1 FROM agent_decisions WHERE model_step_id=NEW.model_step_id
    AND run_id=NEW.run_id AND candidate_ref=NEW.report_ref
    AND json_extract(document,'$.type')='FinalReport'
    AND ((NEW.plan_id IS NULL AND role='planner') OR (NEW.plan_id IS NOT NULL AND role IN ('planner','reporter'))))
BEGIN SELECT RAISE(ABORT,'Completion must reference its registered final answer'); END;
CREATE TRIGGER immutable_agent_completion BEFORE UPDATE ON agent_completion_candidates
BEGIN SELECT RAISE(ABORT,'Completion candidate is immutable'); END;
CREATE TRIGGER retained_agent_completion BEFORE DELETE ON agent_completion_candidates
BEGIN SELECT RAISE(ABORT,'Completion candidate is retained'); END;
