CREATE TABLE human_proposals (
    request_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    call_id TEXT NOT NULL,
    proposal_ref TEXT NOT NULL UNIQUE REFERENCES artifacts(id),
    arguments_ref TEXT NOT NULL REFERENCES artifacts(id),
    request TEXT NOT NULL CHECK(json_valid(request)),
    review TEXT NOT NULL CHECK(json_valid(review)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash) = 64),
    expires_at TEXT,
    created_at TEXT NOT NULL
) STRICT;

CREATE TRIGGER human_proposal_ownership BEFORE INSERT ON human_proposals
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.proposal_ref AND run_id=NEW.run_id AND classification='restricted_raw')
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.arguments_ref AND run_id=NEW.run_id AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT, 'Human proposal must bind Run-owned raw artifacts'); END;
CREATE TRIGGER immutable_human_proposal BEFORE UPDATE ON human_proposals
BEGIN SELECT RAISE(ABORT, 'Human proposal is immutable'); END;
CREATE TRIGGER retained_human_proposal BEFORE DELETE ON human_proposals
BEGIN SELECT RAISE(ABORT, 'Human proposal is retained'); END;

CREATE TABLE approvals (
    id TEXT PRIMARY KEY NOT NULL,
    request_id TEXT NOT NULL UNIQUE REFERENCES human_proposals(request_id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    call_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision > 0),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version > 0),
    status TEXT NOT NULL CHECK(status IN ('preparing','pending','approved','denied','invalidated','expired')),
    decision TEXT CHECK(decision IN ('approve','deny')),
    decided_at TEXT,
    invalidation_reason TEXT,
    entry_dispatch_id TEXT UNIQUE,
    entry_origin TEXT CHECK(entry_origin IS NULL OR json_valid(entry_origin)),
    entry_outcome TEXT CHECK(entry_outcome IN ('enter','withdrawn_unentered')),
    unentered_recorded INTEGER NOT NULL DEFAULT 0 CHECK(unentered_recorded IN (0,1)),
    wait_position TEXT CHECK(wait_position IS NULL OR json_valid(wait_position)),
    confirmed_segment_id TEXT REFERENCES graph_segments(id),
    settled INTEGER NOT NULL DEFAULT 0 CHECK(settled IN (0,1)),
    created_at TEXT NOT NULL,
    UNIQUE(run_id,call_id,revision),
    CHECK((decision IS NULL) = (decided_at IS NULL)),
    CHECK(status NOT IN ('approved','denied') OR decision IS NOT NULL),
    CHECK((entry_dispatch_id IS NULL) = (entry_origin IS NULL)),
    CHECK((entry_dispatch_id IS NULL) = (entry_outcome IS NULL)),
    CHECK(unentered_recorded = 0 OR entry_outcome = 'withdrawn_unentered')
) STRICT;
CREATE UNIQUE INDEX one_unsettled_approval ON approvals(run_id) WHERE settled=0;
CREATE TRIGGER approval_proposal_binding BEFORE INSERT ON approvals
WHEN NOT EXISTS (SELECT 1 FROM human_proposals WHERE request_id=NEW.request_id AND run_id=NEW.run_id
    AND execution_epoch=NEW.execution_epoch AND call_id=NEW.call_id)
BEGIN SELECT RAISE(ABORT, 'Approval must match its immutable proposal'); END;
CREATE TRIGGER approval_state_transition BEFORE UPDATE ON approvals
WHEN (NEW.status <> OLD.status AND NOT (
    (OLD.status='preparing' AND NEW.status IN ('pending','invalidated','expired'))
    OR (OLD.status='pending' AND NEW.status IN ('approved','denied','invalidated','expired'))
    OR (OLD.status='approved' AND NEW.status IN ('invalidated','expired'))))
    OR (NEW.status <> OLD.status AND NEW.version <= OLD.version)
BEGIN SELECT RAISE(ABORT, 'Approval decisions cannot reopen or lose their version'); END;
CREATE TRIGGER immutable_approval_binding BEFORE UPDATE ON approvals
WHEN NEW.id <> OLD.id OR NEW.request_id <> OLD.request_id OR NEW.run_id <> OLD.run_id
    OR NEW.execution_epoch <> OLD.execution_epoch OR NEW.call_id <> OLD.call_id
    OR NEW.revision <> OLD.revision OR NEW.created_at <> OLD.created_at OR NEW.version < OLD.version
    OR NEW.settled < OLD.settled OR NEW.unentered_recorded < OLD.unentered_recorded
    OR (OLD.decision IS NOT NULL AND (NEW.decision IS NOT OLD.decision OR NEW.decided_at IS NOT OLD.decided_at))
    OR (OLD.entry_dispatch_id IS NOT NULL AND (NEW.entry_dispatch_id IS NOT OLD.entry_dispatch_id
        OR NEW.entry_origin IS NOT OLD.entry_origin OR NEW.entry_outcome IS NOT OLD.entry_outcome))
    OR (OLD.wait_position IS NOT NULL AND NEW.wait_position IS NOT OLD.wait_position)
BEGIN SELECT RAISE(ABORT, 'Approval binding and historical decision are immutable'); END;
CREATE TRIGGER retained_approval BEFORE DELETE ON approvals
BEGIN SELECT RAISE(ABORT, 'Approval is retained'); END;

CREATE TABLE human_resume_intents (
    id TEXT PRIMARY KEY NOT NULL,
    approval_id TEXT NOT NULL UNIQUE REFERENCES approvals(id),
    kind TEXT NOT NULL CHECK(kind IN ('decision','refresh','withdraw')),
    target TEXT NOT NULL CHECK(json_valid(target)),
    payload TEXT NOT NULL CHECK(json_valid(payload)),
    status TEXT NOT NULL CHECK(status IN ('pending','dispatched','settled')),
    dispatch_segment_id TEXT UNIQUE REFERENCES graph_segments(id) DEFERRABLE INITIALLY DEFERRED,
    created_at TEXT NOT NULL,
    settled_at TEXT,
    CHECK((status='settled') = (settled_at IS NOT NULL)),
    CHECK(status <> 'dispatched' OR dispatch_segment_id IS NOT NULL)
) STRICT;
CREATE TRIGGER immutable_human_intent BEFORE UPDATE ON human_resume_intents
WHEN NEW.id <> OLD.id OR NEW.approval_id <> OLD.approval_id OR NEW.kind <> OLD.kind
    OR NEW.target <> OLD.target OR NEW.payload <> OLD.payload OR NEW.created_at <> OLD.created_at
    OR (OLD.dispatch_segment_id IS NOT NULL AND NEW.dispatch_segment_id IS NOT OLD.dispatch_segment_id)
    OR OLD.status = 'settled' OR (OLD.status = 'dispatched' AND NEW.status = 'pending')
BEGIN SELECT RAISE(ABORT, 'Original human resume intent is immutable'); END;
CREATE TRIGGER retained_human_intent BEFORE DELETE ON human_resume_intents
BEGIN SELECT RAISE(ABORT, 'Human resume intent is retained'); END;
