-- Existing role artifacts retain model.v2/agent.v2; only the attempt envelope changes.
DROP TRIGGER role_candidate_requires_adoption;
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
