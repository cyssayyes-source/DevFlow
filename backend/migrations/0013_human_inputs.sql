CREATE TABLE question_proposals (
    request_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch > 0),
    question_key TEXT NOT NULL,
    proposal_ref TEXT NOT NULL UNIQUE REFERENCES artifacts(id),
    request TEXT NOT NULL CHECK(json_valid(request)),
    question TEXT NOT NULL CHECK(json_valid(question)),
    binding_hash TEXT NOT NULL CHECK(length(binding_hash)=64),
    created_at TEXT NOT NULL
) STRICT;
CREATE TRIGGER question_proposal_ownership BEFORE INSERT ON question_proposals
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.proposal_ref AND run_id=NEW.run_id AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT, 'Question proposal must bind its Run artifact'); END;
CREATE TRIGGER immutable_question_proposal BEFORE UPDATE ON question_proposals
BEGIN SELECT RAISE(ABORT, 'Question proposal is immutable'); END;
CREATE TRIGGER retained_question_proposal BEFORE DELETE ON question_proposals
BEGIN SELECT RAISE(ABORT, 'Question proposal is retained'); END;

CREATE TABLE questions (
    id TEXT PRIMARY KEY NOT NULL,
    request_id TEXT NOT NULL UNIQUE REFERENCES question_proposals(request_id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch>0),
    question_key TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version>0),
    status TEXT NOT NULL CHECK(status IN ('preparing','pending','answered','skipped','withdrawn','expired')),
    answer_input_id TEXT UNIQUE REFERENCES run_input_entries(id) DEFERRABLE INITIALLY DEFERRED,
    invalidation_reason TEXT,
    entry_dispatch_id TEXT UNIQUE,
    entry_origin TEXT CHECK(entry_origin IS NULL OR json_valid(entry_origin)),
    entry_outcome TEXT CHECK(entry_outcome IN ('enter','withdrawn_unentered')),
    unentered_recorded INTEGER NOT NULL DEFAULT 0 CHECK(unentered_recorded IN (0,1)),
    wait_position TEXT CHECK(wait_position IS NULL OR json_valid(wait_position)),
    confirmed_segment_id TEXT REFERENCES graph_segments(id),
    settled INTEGER NOT NULL DEFAULT 0 CHECK(settled IN (0,1)),
    created_at TEXT NOT NULL,
    UNIQUE(run_id,question_key,revision),
    CHECK((status IN ('answered','skipped'))=(answer_input_id IS NOT NULL)),
    CHECK((entry_dispatch_id IS NULL)=(entry_origin IS NULL)),
    CHECK((entry_dispatch_id IS NULL)=(entry_outcome IS NULL)),
    CHECK(unentered_recorded=0 OR entry_outcome='withdrawn_unentered')
) STRICT;
CREATE UNIQUE INDEX one_unsettled_question ON questions(run_id) WHERE settled=0;
CREATE TRIGGER question_wait_exclusion BEFORE INSERT ON questions
WHEN EXISTS (SELECT 1 FROM approvals WHERE run_id=NEW.run_id AND settled=0)
BEGIN SELECT RAISE(ABORT, 'Run already has an approval wait'); END;
CREATE TRIGGER approval_wait_exclusion BEFORE INSERT ON approvals
WHEN EXISTS (SELECT 1 FROM questions WHERE run_id=NEW.run_id AND settled=0)
BEGIN SELECT RAISE(ABORT, 'Run already has a question wait'); END;
CREATE TRIGGER question_proposal_binding BEFORE INSERT ON questions
WHEN NOT EXISTS (SELECT 1 FROM question_proposals WHERE request_id=NEW.request_id AND run_id=NEW.run_id
    AND execution_epoch=NEW.execution_epoch AND question_key=NEW.question_key)
BEGIN SELECT RAISE(ABORT, 'Question must match its immutable proposal'); END;
CREATE TRIGGER question_state_transition BEFORE UPDATE ON questions
WHEN (NEW.status<>OLD.status AND NOT (
    (OLD.status='preparing' AND NEW.status IN ('pending','withdrawn','expired'))
    OR (OLD.status='pending' AND NEW.status IN ('answered','skipped','withdrawn','expired'))))
    OR (NEW.status<>OLD.status AND NEW.version<=OLD.version)
BEGIN SELECT RAISE(ABORT, 'Question answers and terminal states cannot be replaced'); END;
CREATE TRIGGER immutable_question_binding BEFORE UPDATE ON questions
WHEN NEW.id<>OLD.id OR NEW.request_id<>OLD.request_id OR NEW.run_id<>OLD.run_id
    OR NEW.execution_epoch<>OLD.execution_epoch OR NEW.question_key<>OLD.question_key
    OR NEW.revision<>OLD.revision OR NEW.created_at<>OLD.created_at OR NEW.version<OLD.version
    OR NEW.settled<OLD.settled OR NEW.unentered_recorded<OLD.unentered_recorded
    OR (OLD.answer_input_id IS NOT NULL AND NEW.answer_input_id IS NOT OLD.answer_input_id)
    OR (OLD.entry_dispatch_id IS NOT NULL AND (NEW.entry_dispatch_id IS NOT OLD.entry_dispatch_id
        OR NEW.entry_origin IS NOT OLD.entry_origin OR NEW.entry_outcome IS NOT OLD.entry_outcome))
    OR (OLD.wait_position IS NOT NULL AND NEW.wait_position IS NOT OLD.wait_position)
BEGIN SELECT RAISE(ABORT, 'Question origin and historical answer are immutable'); END;
CREATE TRIGGER retained_question BEFORE DELETE ON questions
BEGIN SELECT RAISE(ABORT, 'Question is retained'); END;

CREATE TABLE question_resume_intents (
    id TEXT PRIMARY KEY NOT NULL,
    question_id TEXT NOT NULL UNIQUE REFERENCES questions(id),
    kind TEXT NOT NULL CHECK(kind IN ('answer','withdraw')),
    target TEXT NOT NULL CHECK(json_valid(target)),
    payload TEXT NOT NULL CHECK(json_valid(payload)),
    status TEXT NOT NULL CHECK(status IN ('pending','dispatched','settled')),
    dispatch_segment_id TEXT UNIQUE REFERENCES graph_segments(id) DEFERRABLE INITIALLY DEFERRED,
    created_at TEXT NOT NULL,
    settled_at TEXT,
    CHECK((status='settled')=(settled_at IS NOT NULL)),
    CHECK(status<>'dispatched' OR dispatch_segment_id IS NOT NULL)
) STRICT;
CREATE TRIGGER immutable_question_intent BEFORE UPDATE ON question_resume_intents
WHEN NEW.id<>OLD.id OR NEW.question_id<>OLD.question_id OR NEW.kind<>OLD.kind
    OR NEW.target<>OLD.target OR NEW.payload<>OLD.payload OR NEW.created_at<>OLD.created_at
    OR (OLD.dispatch_segment_id IS NOT NULL AND NEW.dispatch_segment_id IS NOT OLD.dispatch_segment_id)
    OR OLD.status='settled' OR (OLD.status='dispatched' AND NEW.status='pending')
BEGIN SELECT RAISE(ABORT, 'Original question intent is immutable'); END;
CREATE TRIGGER retained_question_intent BEFORE DELETE ON question_resume_intents
BEGIN SELECT RAISE(ABORT, 'Question intent is retained'); END;

CREATE TABLE run_input_entries (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    input_seq INTEGER NOT NULL CHECK(input_seq BETWEEN 1 AND 9007199254740991),
    kind TEXT NOT NULL CHECK(kind IN ('guidance','answer')),
    message_id TEXT NOT NULL UNIQUE,
    received_at TEXT NOT NULL,
    payload TEXT NOT NULL CHECK(json_valid(payload)),
    payload_hash TEXT NOT NULL CHECK(length(payload_hash)=64),
    payload_bytes INTEGER NOT NULL CHECK(payload_bytes BETWEEN 1 AND 65536),
    message_text TEXT NOT NULL,
    message_hash TEXT NOT NULL CHECK(length(message_hash)=64),
    based_input_seq INTEGER NOT NULL CHECK(based_input_seq>=0),
    context_revision INTEGER NOT NULL CHECK(context_revision>=0),
    question_id TEXT REFERENCES questions(id),
    question_revision INTEGER,
    status TEXT NOT NULL DEFAULT 'received' CHECK(status IN ('received','applied','not_applied')),
    not_applied_reason TEXT,
    UNIQUE(run_id,input_seq),
    UNIQUE(id,run_id),
    FOREIGN KEY(message_id,run_id) REFERENCES messages(id,run_id) DEFERRABLE INITIALLY DEFERRED,
    CHECK((kind='answer')=(question_id IS NOT NULL)),
    CHECK((kind='answer')=(question_revision IS NOT NULL)),
    CHECK((status='not_applied')=(not_applied_reason IS NOT NULL))
) STRICT;
CREATE TRIGGER input_answer_binding BEFORE INSERT ON run_input_entries
WHEN NEW.kind='answer' AND NOT EXISTS (SELECT 1 FROM questions WHERE id=NEW.question_id
    AND run_id=NEW.run_id AND revision=NEW.question_revision AND status='pending')
BEGIN SELECT RAISE(ABORT, 'Answer must bind the original pending question'); END;
CREATE TRIGGER input_sequence_binding BEFORE INSERT ON run_input_entries
WHEN NOT EXISTS (SELECT 1 FROM runs WHERE id=NEW.run_id AND received_input_seq+1=NEW.input_seq
    AND applied_input_seq=NEW.based_input_seq AND context_revision=NEW.context_revision)
BEGIN SELECT RAISE(ABORT, 'Input must extend its Run receipt sequence'); END;
CREATE TRIGGER question_answer_binding BEFORE UPDATE OF answer_input_id ON questions
WHEN NEW.answer_input_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM run_input_entries
    WHERE id=NEW.answer_input_id AND run_id=NEW.run_id AND question_id=NEW.id AND question_revision=NEW.revision)
BEGIN SELECT RAISE(ABORT, 'Question answer must bind its original input'); END;
CREATE TRIGGER immutable_input_entry BEFORE UPDATE ON run_input_entries
WHEN NEW.id<>OLD.id OR NEW.run_id<>OLD.run_id OR NEW.input_seq<>OLD.input_seq
    OR NEW.kind<>OLD.kind OR NEW.message_id<>OLD.message_id OR NEW.received_at<>OLD.received_at
    OR NEW.payload<>OLD.payload OR NEW.payload_hash<>OLD.payload_hash OR NEW.payload_bytes<>OLD.payload_bytes
    OR NEW.message_text<>OLD.message_text OR NEW.message_hash<>OLD.message_hash
    OR NEW.based_input_seq<>OLD.based_input_seq OR NEW.context_revision<>OLD.context_revision
    OR NEW.question_id IS NOT OLD.question_id OR NEW.question_revision IS NOT OLD.question_revision
    OR OLD.status<>'received'
BEGIN SELECT RAISE(ABORT, 'Input content and application outcome are immutable'); END;
CREATE TRIGGER retained_input_entry BEFORE DELETE ON run_input_entries
BEGIN SELECT RAISE(ABORT, 'Input history is retained'); END;

DROP TRIGGER reject_unverified_message_source;
CREATE TRIGGER reject_unverified_message_source BEFORE INSERT ON messages
WHEN NEW.source_model_step_id IS NOT NULL OR NEW.source_attempt_id IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'Model message source ledger is not available'); END;
CREATE TRIGGER input_message_source BEFORE INSERT ON messages
WHEN NEW.source_input_entry_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM run_input_entries i WHERE i.id=NEW.source_input_entry_id AND i.run_id=NEW.run_id
    AND i.message_id=NEW.id AND i.message_text=NEW.content AND i.message_hash=NEW.content_hash
    AND i.based_input_seq=NEW.based_input_seq AND i.context_revision=NEW.context_revision
    AND NEW.role='user' AND NEW.status='final' AND NEW.usage_class='process')
BEGIN SELECT RAISE(ABORT, 'Message must match its real input origin'); END;

CREATE TABLE input_applications (
    id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    execution_epoch INTEGER NOT NULL CHECK(execution_epoch>0),
    expected_applied_input_seq INTEGER NOT NULL CHECK(expected_applied_input_seq>=0),
    from_seq INTEGER NOT NULL,
    to_seq INTEGER NOT NULL CHECK(to_seq>=from_seq),
    previous_context_revision INTEGER NOT NULL CHECK(previous_context_revision>=0),
    context_revision INTEGER NOT NULL,
    input_ids TEXT NOT NULL CHECK(json_valid(input_ids)),
    input_ids_hash TEXT NOT NULL CHECK(length(input_ids_hash)=64),
    inputs_ref TEXT NOT NULL REFERENCES artifacts(id),
    origin TEXT NOT NULL CHECK(json_valid(origin)),
    batch TEXT NOT NULL CHECK(json_valid(batch)),
    status TEXT NOT NULL CHECK(status IN ('prepared','confirmed','abandoned')),
    dispatch_segment_id TEXT UNIQUE REFERENCES graph_segments(id) DEFERRABLE INITIALLY DEFERRED,
    evidence TEXT CHECK(evidence IS NULL OR json_valid(evidence)),
    created_at TEXT NOT NULL,
    confirmed_at TEXT,
    CHECK(from_seq=expected_applied_input_seq+1),
    CHECK(context_revision=previous_context_revision+1),
    CHECK((status='confirmed')=(confirmed_at IS NOT NULL)),
    CHECK(status<>'confirmed' OR (evidence IS NOT NULL AND dispatch_segment_id IS NOT NULL))
) STRICT;
CREATE UNIQUE INDEX one_prepared_input_application ON input_applications(run_id) WHERE status='prepared';
CREATE TRIGGER input_application_ownership BEFORE INSERT ON input_applications
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.inputs_ref AND run_id=NEW.run_id AND classification='restricted_raw')
BEGIN SELECT RAISE(ABORT, 'Input application requires its registered Run payload'); END;
CREATE TRIGGER immutable_input_application BEFORE UPDATE ON input_applications
WHEN NEW.id<>OLD.id OR NEW.run_id<>OLD.run_id OR NEW.execution_epoch<>OLD.execution_epoch
    OR NEW.expected_applied_input_seq<>OLD.expected_applied_input_seq OR NEW.from_seq<>OLD.from_seq
    OR NEW.to_seq<>OLD.to_seq OR NEW.previous_context_revision<>OLD.previous_context_revision
    OR NEW.context_revision<>OLD.context_revision OR NEW.input_ids<>OLD.input_ids
    OR NEW.input_ids_hash<>OLD.input_ids_hash OR NEW.inputs_ref<>OLD.inputs_ref OR NEW.origin<>OLD.origin
    OR NEW.batch<>OLD.batch OR NEW.created_at<>OLD.created_at OR OLD.status<>'prepared'
    OR (OLD.dispatch_segment_id IS NOT NULL AND NEW.dispatch_segment_id IS NOT OLD.dispatch_segment_id)
BEGIN SELECT RAISE(ABORT, 'Input batch identity and confirmed outcome are immutable'); END;
CREATE TRIGGER retained_input_application BEFORE DELETE ON input_applications
BEGIN SELECT RAISE(ABORT, 'Input application evidence is retained'); END;
CREATE TRIGGER input_application_confirmation BEFORE UPDATE OF status ON run_input_entries
WHEN NEW.status='applied' AND NOT EXISTS (SELECT 1 FROM input_applications
    WHERE run_id=NEW.run_id AND status='confirmed' AND NEW.input_seq BETWEEN from_seq AND to_seq)
BEGIN SELECT RAISE(ABORT, 'Input must belong to a confirmed application'); END;

CREATE TABLE tool_call_input_invalidations (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES tool_calls(id),
    input_id TEXT NOT NULL REFERENCES run_input_entries(id),
    reason TEXT NOT NULL CHECK(reason='superseded_by_input'),
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TRIGGER tool_input_invalidation_binding BEFORE INSERT ON tool_call_input_invalidations
WHEN NOT EXISTS (SELECT 1 FROM tool_calls c JOIN run_input_entries i ON i.run_id=c.run_id
    WHERE c.id=NEW.call_id AND i.id=NEW.input_id AND c.status='planned' AND c.reservation_id IS NULL
    AND c.based_input_seq<i.input_seq)
BEGIN SELECT RAISE(ABORT, 'Only unreserved old calls may be invalidated by input'); END;
CREATE TRIGGER immutable_tool_input_invalidation BEFORE UPDATE ON tool_call_input_invalidations
BEGIN SELECT RAISE(ABORT, 'Input invalidation is immutable'); END;
CREATE TRIGGER retained_tool_input_invalidation BEFORE DELETE ON tool_call_input_invalidations
BEGIN SELECT RAISE(ABORT, 'Input invalidation is retained'); END;
CREATE TRIGGER no_superseded_tool_reservation BEFORE UPDATE OF reservation_id ON tool_calls
WHEN OLD.reservation_id IS NULL AND NEW.reservation_id IS NOT NULL
    AND EXISTS (SELECT 1 FROM tool_call_input_invalidations WHERE call_id=NEW.id)
BEGIN SELECT RAISE(ABORT, 'Input-superseded call cannot acquire a reservation'); END;

CREATE TABLE human_entry_retirements (
    id TEXT PRIMARY KEY NOT NULL,
    dispatch_id TEXT NOT NULL UNIQUE,
    approval_id TEXT UNIQUE REFERENCES approvals(id),
    question_id TEXT UNIQUE REFERENCES questions(id),
    segment_id TEXT NOT NULL REFERENCES graph_segments(id),
    proof TEXT NOT NULL CHECK(json_valid(proof)),
    position TEXT NOT NULL CHECK(json_valid(position)),
    created_at TEXT NOT NULL,
    CHECK((approval_id IS NULL)<>(question_id IS NULL))
) STRICT;
CREATE TRIGGER immutable_human_retirement BEFORE UPDATE ON human_entry_retirements
BEGIN SELECT RAISE(ABORT, 'Wait entry retirement evidence is immutable'); END;
CREATE TRIGGER retained_human_retirement BEFORE DELETE ON human_entry_retirements
BEGIN SELECT RAISE(ABORT, 'Wait entry retirement evidence is retained'); END;
CREATE TABLE human_unentered_receipts (
    retirement_id TEXT PRIMARY KEY NOT NULL REFERENCES human_entry_retirements(id),
    recorded_at TEXT NOT NULL
) STRICT;
CREATE TRIGGER immutable_unentered_receipt BEFORE UPDATE ON human_unentered_receipts
BEGIN SELECT RAISE(ABORT, 'Unentered graph receipt is immutable'); END;
CREATE TRIGGER retained_unentered_receipt BEFORE DELETE ON human_unentered_receipts
BEGIN SELECT RAISE(ABORT, 'Unentered graph receipt is retained'); END;
