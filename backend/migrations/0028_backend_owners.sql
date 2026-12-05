CREATE TABLE backend_owners (
    worker_id TEXT PRIMARY KEY NOT NULL,
    instance_id TEXT NOT NULL UNIQUE,
    process_identity TEXT NOT NULL CHECK(json_valid(process_identity)),
    storage_binding TEXT NOT NULL CHECK(json_valid(storage_binding)),
    registered_at TEXT NOT NULL
) STRICT;
CREATE TRIGGER immutable_backend_owner BEFORE UPDATE ON backend_owners
BEGIN SELECT RAISE(ABORT, 'Backend owner identity is immutable'); END;
CREATE TRIGGER retained_backend_owner BEFORE DELETE ON backend_owners
BEGIN SELECT RAISE(ABORT, 'Backend owner history is retained'); END;

CREATE TABLE run_backend_owners (
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch BETWEEN 1 AND 9007199254740991),
    worker_id TEXT NOT NULL REFERENCES backend_owners(worker_id),
    bound_at TEXT NOT NULL,
    PRIMARY KEY(run_id,execution_epoch),
    UNIQUE(run_id,execution_epoch,worker_id)
) STRICT;
CREATE TRIGGER run_backend_owner_binding BEFORE INSERT ON run_backend_owners
WHEN NOT EXISTS (SELECT 1 FROM runs r JOIN workspace_claims c ON c.run_id=r.id
    WHERE r.id=NEW.run_id AND r.execution_epoch=NEW.execution_epoch AND r.worker_id=NEW.worker_id
      AND c.workspace_id=r.workspace_id AND r.status='running')
BEGIN SELECT RAISE(ABORT, 'Backend owner requires the current claimed Run epoch'); END;
CREATE TRIGGER immutable_run_backend_owner BEFORE UPDATE ON run_backend_owners
BEGIN SELECT RAISE(ABORT, 'Run owner history is immutable'); END;
CREATE TRIGGER retained_run_backend_owner BEFORE DELETE ON run_backend_owners
BEGIN SELECT RAISE(ABORT, 'Run owner history is retained'); END;

CREATE TABLE unstarted_recoveries (
    recovery_id TEXT PRIMARY KEY NOT NULL,
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    run_id TEXT NOT NULL REFERENCES runs(id),
    old_epoch INTEGER NOT NULL,
    old_worker_id TEXT NOT NULL,
    new_epoch INTEGER NOT NULL CHECK(new_epoch=old_epoch+1),
    new_worker_id TEXT NOT NULL,
    run_version INTEGER NOT NULL,
    evidence TEXT NOT NULL CHECK(json_valid(evidence)),
    identity TEXT NOT NULL CHECK(json_valid(identity)),
    recovered_at TEXT NOT NULL,
    UNIQUE(run_id,old_epoch),
    FOREIGN KEY(run_id,old_epoch,old_worker_id) REFERENCES run_backend_owners(run_id,execution_epoch,worker_id),
    FOREIGN KEY(run_id,new_epoch,new_worker_id) REFERENCES run_backend_owners(run_id,execution_epoch,worker_id),
    CHECK(json_extract(identity,'$.run_id') IS run_id),
    CHECK(json_extract(identity,'$.execution_epoch') IS new_epoch)
) STRICT;
CREATE TRIGGER unstarted_recovery_binding BEFORE INSERT ON unstarted_recoveries
WHEN NOT EXISTS (SELECT 1 FROM runs r JOIN workspace_claims c ON c.run_id=r.id
    WHERE r.id=NEW.run_id AND r.execution_epoch=NEW.new_epoch AND r.worker_id=NEW.new_worker_id
      AND r.version=NEW.run_version AND r.status='running' AND c.workspace_id=r.workspace_id)
BEGIN SELECT RAISE(ABORT, 'Recovery receipt requires the current claimed Run epoch'); END;
CREATE TRIGGER immutable_unstarted_recovery BEFORE UPDATE ON unstarted_recoveries
BEGIN SELECT RAISE(ABORT, 'Recovery receipt is immutable'); END;
CREATE TRIGGER retained_unstarted_recovery BEFORE DELETE ON unstarted_recoveries
BEGIN SELECT RAISE(ABORT, 'Recovery receipt is retained'); END;
