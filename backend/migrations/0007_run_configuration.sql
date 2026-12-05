CREATE TABLE run_configurations (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES runs(id),
    provider_config_id TEXT NOT NULL,
    provider_config_version INTEGER NOT NULL,
    provider_id TEXT NOT NULL CHECK(provider_id IN ('openai', 'deepseek')),
    model_id TEXT NOT NULL CHECK(length(model_id) BETWEEN 1 AND 256),
    api_profile TEXT NOT NULL,
    graph_version TEXT NOT NULL CHECK(length(graph_version) BETWEEN 1 AND 256),
    state_schema_version INTEGER NOT NULL CHECK(state_schema_version BETWEEN 1 AND 9007199254740991),
    execution_mode TEXT NOT NULL CHECK(execution_mode = 'controlled_local'),
    permission_preset TEXT NOT NULL CHECK(permission_preset = 'ask'),
    execution_policy_digest TEXT NOT NULL CHECK(length(execution_policy_digest) = 64),
    catalog_owner_id TEXT NOT NULL,
    catalog_artifact_id TEXT NOT NULL,
    config_snapshot TEXT NOT NULL CHECK(json_valid(config_snapshot)),
    config_hash TEXT NOT NULL CHECK(length(config_hash) = 64),
    budget_limits TEXT NOT NULL CHECK(json_valid(budget_limits)),
    deadline_at TEXT NOT NULL,
    FOREIGN KEY(provider_config_id, provider_config_version)
        REFERENCES provider_configurations(config_id, config_version),
    FOREIGN KEY(catalog_artifact_id, catalog_owner_id) REFERENCES catalog_artifacts(id, owner_id),
    CHECK((provider_id = 'openai' AND api_profile = 'openai.responses.v1') OR
          (provider_id = 'deepseek' AND api_profile = 'deepseek.chat-completions.v1'))
) STRICT;

CREATE TRIGGER immutable_run_configuration BEFORE UPDATE ON run_configurations
BEGIN
    SELECT RAISE(ABORT, 'Run configuration is immutable');
END;

CREATE TRIGGER retained_run_configuration BEFORE DELETE ON run_configurations
BEGIN
    SELECT RAISE(ABORT, 'Run configuration history is retained');
END;

CREATE TABLE run_inputs (
    run_id TEXT PRIMARY KEY NOT NULL REFERENCES runs(id),
    trigger_message_id TEXT NOT NULL UNIQUE,
    source_message_ids TEXT NOT NULL CHECK(json_valid(source_message_ids)),
    input_snapshot TEXT NOT NULL CHECK(json_valid(input_snapshot)),
    input_hash TEXT NOT NULL CHECK(length(input_hash) = 64),
    FOREIGN KEY(trigger_message_id, run_id) REFERENCES messages(id, run_id)
) STRICT;

CREATE TRIGGER verify_trigger_message BEFORE INSERT ON run_inputs
WHEN NOT EXISTS (
    SELECT 1 FROM messages WHERE id = NEW.trigger_message_id AND run_id = NEW.run_id
    AND role = 'user' AND status = 'final' AND source_input_entry_id IS NULL
    AND source_model_step_id IS NULL AND source_attempt_id IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'Initial input requires its Run user message');
END;

CREATE TRIGGER immutable_run_input BEFORE UPDATE ON run_inputs
BEGIN
    SELECT RAISE(ABORT, 'Initial Run input is immutable');
END;

CREATE TRIGGER retained_run_input BEFORE DELETE ON run_inputs
BEGIN
    SELECT RAISE(ABORT, 'Initial Run input history is retained');
END;

CREATE TABLE run_source_messages (
    run_id TEXT NOT NULL REFERENCES run_inputs(run_id),
    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 99),
    source_message_id TEXT NOT NULL REFERENCES messages(id),
    source_version INTEGER NOT NULL CHECK(source_version BETWEEN 1 AND 9007199254740991),
    PRIMARY KEY(run_id, ordinal),
    UNIQUE(run_id, source_message_id)
) STRICT;

CREATE TRIGGER verify_source_message_session BEFORE INSERT ON run_source_messages
WHEN NOT EXISTS (
    SELECT 1 FROM runs AS r JOIN messages AS m ON m.session_id = r.session_id
    WHERE r.id = NEW.run_id AND m.id = NEW.source_message_id AND m.version = NEW.source_version
)
BEGIN
    SELECT RAISE(ABORT, 'Source message must match the Run Session and version');
END;

CREATE TRIGGER immutable_run_source BEFORE UPDATE ON run_source_messages
BEGIN
    SELECT RAISE(ABORT, 'Run source selection is immutable');
END;

CREATE TRIGGER retained_run_source BEFORE DELETE ON run_source_messages
BEGIN
    SELECT RAISE(ABORT, 'Run source history is retained');
END;
