CREATE TABLE run_creation_intents (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    idempotency_key TEXT NOT NULL CHECK(length(idempotency_key) BETWEEN 1 AND 128),
    worker_id TEXT NOT NULL REFERENCES backend_owners(worker_id),
    instance_id TEXT NOT NULL REFERENCES backend_owners(instance_id),
    confirmation_scope TEXT NOT NULL CHECK(length(confirmation_scope) BETWEEN 1 AND 128),
    document TEXT NOT NULL CHECK(json_valid(document)),
    document_hash TEXT NOT NULL CHECK(length(document_hash)=64),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('prepared','consumed','revoked')),
    run_id TEXT UNIQUE REFERENCES runs(id),
    confirmation_id TEXT,
    receipt_hash TEXT CHECK(receipt_hash IS NULL OR length(receipt_hash)=64),
    consumed_at TEXT,
    revoked_at TEXT,
    UNIQUE(session_id,idempotency_key),
    UNIQUE(instance_id,confirmation_scope,confirmation_id),
    CHECK((status='prepared' AND run_id IS NULL AND confirmation_id IS NULL
           AND receipt_hash IS NULL AND consumed_at IS NULL AND revoked_at IS NULL)
       OR (status='consumed' AND run_id IS NOT NULL AND confirmation_id IS NOT NULL
           AND length(confirmation_id) BETWEEN 1 AND 128 AND receipt_hash IS NOT NULL
           AND consumed_at IS NOT NULL AND revoked_at IS NULL)
       OR (status='revoked' AND run_id IS NULL AND confirmation_id IS NULL
           AND receipt_hash IS NULL AND consumed_at IS NULL AND revoked_at IS NOT NULL))
) STRICT;

CREATE TRIGGER creation_intent_owner BEFORE INSERT ON run_creation_intents
WHEN NOT EXISTS (SELECT 1 FROM backend_owners WHERE worker_id=NEW.worker_id AND instance_id=NEW.instance_id)
BEGIN SELECT RAISE(ABORT, 'Creation intent requires its registered backend owner'); END;

CREATE TRIGGER immutable_creation_intent BEFORE UPDATE OF id,session_id,idempotency_key,worker_id,
    instance_id,confirmation_scope,document,document_hash,created_at,expires_at ON run_creation_intents
BEGIN SELECT RAISE(ABORT, 'Creation intent is immutable'); END;

CREATE TRIGGER final_creation_intent BEFORE UPDATE ON run_creation_intents WHEN OLD.status!='prepared'
BEGIN SELECT RAISE(ABORT, 'Creation intent has already been resolved'); END;

CREATE TRIGGER consumed_creation_intent BEFORE UPDATE ON run_creation_intents
WHEN NEW.status='consumed' AND NOT EXISTS (
    SELECT 1 FROM runs r JOIN run_configurations c ON c.run_id=r.id
    JOIN command_receipts receipt ON receipt.scope='create_run:' || NEW.session_id
      AND receipt.idempotency_key=NEW.idempotency_key
    WHERE r.id=NEW.run_id AND r.session_id=NEW.session_id AND r.status='queued'
      AND r.execution_epoch=0 AND r.worker_id IS NULL
      AND json_extract(c.config_snapshot,'$.creation_intent_id')=NEW.id
      AND json_extract(c.config_snapshot,'$.creation_intent_hash')=NEW.document_hash
      AND receipt.response_status=201 AND json_extract(receipt.response_body,'$.id')=NEW.run_id)
BEGIN SELECT RAISE(ABORT, 'Consumption requires the original queued Run and creation receipt'); END;

CREATE TRIGGER retained_creation_intent BEFORE DELETE ON run_creation_intents
BEGIN SELECT RAISE(ABORT, 'Creation intent history is retained'); END;
