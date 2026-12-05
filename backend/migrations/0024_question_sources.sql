CREATE TABLE question_candidate_sources (
    request_id TEXT PRIMARY KEY NOT NULL REFERENCES question_proposals(request_id),
    model_step_id TEXT NOT NULL UNIQUE REFERENCES role_candidates(model_step_id),
    decision TEXT NOT NULL CHECK(json_valid(decision))
) STRICT;
CREATE TRIGGER question_candidate_binding BEFORE INSERT ON question_candidate_sources
WHEN NOT EXISTS (
    SELECT 1 FROM question_proposals q JOIN role_candidates r ON r.run_id=q.run_id
    WHERE q.request_id=NEW.request_id AND r.model_step_id=NEW.model_step_id
        AND r.kind='ask_question' AND r.decision=NEW.decision
        AND json_extract(r.decision,'$.value.question_key')=q.question_key
        AND json_extract(r.decision,'$.value.source.basis.execution_epoch')=q.execution_epoch
)
BEGIN SELECT RAISE(ABORT, 'Question must bind its original registered candidate'); END;
CREATE TRIGGER immutable_question_candidate BEFORE UPDATE ON question_candidate_sources
BEGIN SELECT RAISE(ABORT, 'Question candidate binding is immutable'); END;
CREATE TRIGGER retained_question_candidate BEFORE DELETE ON question_candidate_sources
BEGIN SELECT RAISE(ABORT, 'Question candidate binding is retained'); END;
