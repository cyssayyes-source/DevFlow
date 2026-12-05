CREATE TABLE pause_confirmations (
    run_id TEXT NOT NULL REFERENCES runs(id),
    pause_generation INTEGER NOT NULL CHECK(pause_generation BETWEEN 1 AND 9007199254740991),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch BETWEEN 1 AND 9007199254740991),
    worker_id TEXT NOT NULL,
    run_version INTEGER NOT NULL,
    evidence TEXT NOT NULL CHECK(json_valid(evidence)),
    confirmed_at TEXT NOT NULL,
    PRIMARY KEY(run_id,pause_generation),
    CHECK(json_extract(evidence,'$.identity.run_id') IS run_id),
    CHECK(json_extract(evidence,'$.identity.execution_epoch') IS execution_epoch),
    CHECK(json_extract(evidence,'$.worker_id') IS worker_id)
) STRICT;
CREATE TRIGGER pause_confirmation_binding BEFORE INSERT ON pause_confirmations
WHEN NOT EXISTS (SELECT 1 FROM runs r JOIN workspace_claims c ON c.run_id=r.id
    WHERE r.id=NEW.run_id AND r.execution_epoch=NEW.execution_epoch AND r.worker_id=NEW.worker_id
      AND r.pause_generation=NEW.pause_generation AND r.pause_status='paused' AND r.version=NEW.run_version
      AND r.status IN ('running','waiting_approval','waiting_input')
      AND r.cancel_requested_at IS NULL AND r.stop_reason IS NULL AND c.workspace_id=r.workspace_id)
BEGIN SELECT RAISE(ABORT, 'Pause confirmation requires the exact current quiescent owner'); END;
CREATE TRIGGER immutable_pause_confirmation BEFORE UPDATE ON pause_confirmations
BEGIN SELECT RAISE(ABORT, 'Pause confirmation is immutable'); END;
CREATE TRIGGER retained_pause_confirmation BEFORE DELETE ON pause_confirmations
BEGIN SELECT RAISE(ABORT, 'Pause confirmation is retained'); END;
