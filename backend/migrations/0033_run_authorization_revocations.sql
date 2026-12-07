CREATE TABLE run_authorization_revocations (
    intent_id TEXT PRIMARY KEY NOT NULL REFERENCES run_creation_intents(id),
    run_id TEXT UNIQUE NOT NULL REFERENCES runs(id),
    idempotency_key TEXT NOT NULL CHECK(length(idempotency_key) BETWEEN 1 AND 128),
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    response TEXT NOT NULL CHECK(json_valid(response)),
    response_hash TEXT NOT NULL CHECK(length(response_hash)=64),
    cancellation_key TEXT,
    revoked_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER bound_run_authorization_revocation BEFORE INSERT ON run_authorization_revocations
WHEN NOT EXISTS (
    SELECT 1 FROM run_creation_intents i JOIN runs r ON r.id=i.run_id
    WHERE i.id=NEW.intent_id AND i.run_id=NEW.run_id AND i.status='consumed'
      AND (r.cancel_requested_at IS NOT NULL OR r.status IN ('succeeded','failed','cancelled')))
OR (NEW.cancellation_key IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM command_receipts c WHERE c.scope='cancel:' || NEW.run_id
      AND c.idempotency_key=NEW.cancellation_key
      AND json_extract(c.response_body,'$.run_id')=NEW.run_id))
BEGIN SELECT RAISE(ABORT, 'Revocation requires its consumed intent and cancellation facts'); END;

CREATE TRIGGER immutable_run_authorization_revocation BEFORE UPDATE ON run_authorization_revocations
BEGIN SELECT RAISE(ABORT, 'Run authorization revocation is immutable'); END;

CREATE TRIGGER retained_run_authorization_revocation BEFORE DELETE ON run_authorization_revocations
BEGIN SELECT RAISE(ABORT, 'Run authorization revocation is retained'); END;
