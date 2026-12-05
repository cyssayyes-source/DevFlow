CREATE TABLE graph_terminal_retirements (
    segment_id TEXT PRIMARY KEY NOT NULL REFERENCES graph_segments(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch BETWEEN 1 AND 9007199254740991),
    worker_id TEXT NOT NULL,
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    evidence_ref TEXT NOT NULL REFERENCES artifacts(id),
    result_message_id TEXT NOT NULL REFERENCES messages(id),
    proof TEXT NOT NULL CHECK(json_valid(proof)),
    recorded_at TEXT NOT NULL,
    CHECK(json_extract(proof,'$.segment_id') IS segment_id),
    CHECK(json_extract(proof,'$.request_hash') IS request_hash),
    CHECK(json_extract(proof,'$.status') IS 'unknown'),
    CHECK((json_extract(proof,'$.never_dispatched') IS 1 AND json_type(proof,'$.never_dispatched') IS 'true'
           AND json_type(proof,'$.drain') IS 'null' AND json_type(proof,'$.failure_code') IS 'null') OR
          (json_type(proof,'$.never_dispatched') IS 'false'
           AND json_extract(proof,'$.drain.type') IS 'DrainEvidence'
           AND json_extract(proof,'$.drain.schema_version') IS 1
           AND json_extract(proof,'$.drain.value.identity.run_id') IS run_id
           AND json_extract(proof,'$.drain.value.identity.execution_epoch') IS execution_epoch
           AND json_type(proof,'$.drain.value.driver_stopped') IS 'true'
           AND json_type(proof,'$.drain.value.writers_stopped') IS 'true'
           AND json_extract(proof,'$.drain.value.pending_writes') IS 0
           AND json_extract(proof,'$.drain.value.write_failures') IS 0))
) STRICT;

CREATE TRIGGER graph_terminal_retirement_binding BEFORE INSERT ON graph_terminal_retirements
WHEN NOT EXISTS (
    SELECT 1 FROM graph_segments g JOIN runs r ON r.id=g.run_id
    JOIN run_configurations c ON c.run_id=r.id
    JOIN artifacts a ON a.id=NEW.evidence_ref
    JOIN messages m ON m.id=NEW.result_message_id
    WHERE g.id=NEW.segment_id AND g.run_id=NEW.run_id AND g.status='unknown'
      AND g.execution_epoch=NEW.execution_epoch AND g.worker_id=NEW.worker_id
      AND g.request_hash=NEW.request_hash
      AND r.execution_epoch=NEW.execution_epoch AND r.worker_id=NEW.worker_id
      AND r.status IN ('failed','cancelled') AND r.result_message_id=NEW.result_message_id
      AND (json_type(NEW.proof,'$.never_dispatched')='true' OR
           (json_extract(NEW.proof,'$.drain.value.identity.graph_thread_id') IS r.graph_thread_id
            AND json_extract(NEW.proof,'$.drain.value.identity.graph_version') IS c.graph_version
            AND json_extract(NEW.proof,'$.drain.value.identity.state_schema_version') IS c.state_schema_version))
      AND a.run_id=NEW.run_id AND a.kind='run_terminal_evidence' AND a.classification='restricted_raw'
      AND m.run_id=NEW.run_id AND m.role='assistant' AND m.status='final' AND m.usage_class='run_result')
BEGIN SELECT RAISE(ABORT, 'Terminal graph retirement requires original binding and formal result'); END;

CREATE TRIGGER immutable_graph_terminal_retirement BEFORE UPDATE ON graph_terminal_retirements
BEGIN SELECT RAISE(ABORT, 'Terminal graph retirement is immutable'); END;
CREATE TRIGGER retained_graph_terminal_retirement BEFORE DELETE ON graph_terminal_retirements
BEGIN SELECT RAISE(ABORT, 'Terminal graph retirement is retained'); END;
CREATE TRIGGER retired_graph_segment BEFORE UPDATE ON graph_segments
WHEN EXISTS (SELECT 1 FROM graph_terminal_retirements WHERE segment_id=OLD.id)
BEGIN SELECT RAISE(ABORT, 'Terminal graph evidence cannot become replayable'); END;
