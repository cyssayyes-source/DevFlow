CREATE TABLE compaction_adoptions (
    successor_id TEXT PRIMARY KEY NOT NULL REFERENCES compaction_successors(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    model_step_id TEXT NOT NULL UNIQUE REFERENCES model_steps(id),
    graph_segment_id TEXT NOT NULL REFERENCES graph_segments(id),
    link_hash TEXT NOT NULL CHECK(length(link_hash)=64),
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER compaction_adoption_origin BEFORE INSERT ON compaction_adoptions
WHEN NOT EXISTS (
    SELECT 1 FROM compaction_successors c
    JOIN agent_role_requests q ON q.id=c.original_request_id AND q.run_id=c.run_id
    JOIN model_steps s ON s.run_id=c.run_id AND s.request_id=c.id
    JOIN graph_segments g ON g.run_id=c.run_id
    JOIN runs r ON r.id=c.run_id
    WHERE c.id=NEW.successor_id AND c.run_id=NEW.run_id
    AND s.id=NEW.model_step_id AND s.id=c.id AND s.role=q.role
    AND s.input_artifact_id=c.input_ref AND s.status='prepared'
    AND s.current_attempt_id IS NULL AND s.accepted_attempt_id IS NULL AND s.response_ref IS NULL
    AND NOT EXISTS (SELECT 1 FROM model_attempts a WHERE a.model_step_id=s.id)
    AND g.id=NEW.graph_segment_id AND g.status='settled' AND g.operation='advance'
    AND g.execution_epoch=r.execution_epoch AND g.worker_id=r.worker_id
    AND g.position IS NOT NULL AND g.drain IS NOT NULL
)
BEGIN SELECT RAISE(ABORT,'Adoption requires its original prepared successor and settled link'); END;

CREATE TRIGGER immutable_compaction_adoption BEFORE UPDATE ON compaction_adoptions
BEGIN SELECT RAISE(ABORT,'Compaction adoption is immutable'); END;
CREATE TRIGGER retained_compaction_adoption BEFORE DELETE ON compaction_adoptions
BEGIN SELECT RAISE(ABORT,'Compaction adoption is retained'); END;
