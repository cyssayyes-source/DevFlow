CREATE TABLE provider_configurations (
    config_id TEXT NOT NULL CHECK(length(config_id) BETWEEN 1 AND 256),
    config_version INTEGER NOT NULL CHECK(config_version BETWEEN 1 AND 9007199254740991),
    provider_id TEXT NOT NULL CHECK(provider_id IN ('openai', 'deepseek')),
    api_profile TEXT NOT NULL,
    endpoint TEXT NOT NULL CHECK(length(endpoint) BETWEEN 1 AND 2048),
    credential_ref TEXT NOT NULL CHECK(length(credential_ref) BETWEEN 1 AND 256),
    purpose TEXT NOT NULL CHECK(purpose = 'generation'),
    trusted_local_development INTEGER NOT NULL CHECK(trusted_local_development IN (0, 1)),
    created_at TEXT NOT NULL,
    PRIMARY KEY(config_id, config_version),
    CHECK((provider_id = 'openai' AND api_profile = 'openai.responses.v1')
       OR (provider_id = 'deepseek' AND api_profile = 'deepseek.chat-completions.v1'))
) STRICT;

CREATE TRIGGER immutable_provider_configuration BEFORE UPDATE ON provider_configurations
BEGIN
    SELECT RAISE(ABORT, 'Provider configuration versions are immutable');
END;

CREATE TRIGGER retained_provider_configuration BEFORE DELETE ON provider_configurations
BEGIN
    SELECT RAISE(ABORT, 'Provider configuration history is retained');
END;

CREATE TABLE provider_configuration_heads (
    config_id TEXT PRIMARY KEY NOT NULL,
    config_version INTEGER NOT NULL,
    revoked_at TEXT,
    FOREIGN KEY(config_id, config_version) REFERENCES provider_configurations(config_id, config_version)
) STRICT;

CREATE TRIGGER monotonic_provider_configuration_head BEFORE UPDATE ON provider_configuration_heads
WHEN NEW.config_id <> OLD.config_id OR NEW.config_version < OLD.config_version
    OR (NEW.config_version = OLD.config_version AND OLD.revoked_at IS NOT NULL
        AND NEW.revoked_at IS NOT OLD.revoked_at)
BEGIN
    SELECT RAISE(ABORT, 'Provider configuration cannot regress or revive a revoked version');
END;

CREATE TRIGGER retained_provider_configuration_head BEFORE DELETE ON provider_configuration_heads
BEGIN
    SELECT RAISE(ABORT, 'Provider configuration head is retained');
END;

CREATE TABLE provider_configuration_audit (
    id INTEGER PRIMARY KEY,
    config_id TEXT NOT NULL,
    config_version INTEGER NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('registered', 'revoked')),
    occurred_at TEXT NOT NULL,
    FOREIGN KEY(config_id, config_version) REFERENCES provider_configurations(config_id, config_version),
    UNIQUE(config_id, config_version, action)
) STRICT;

CREATE TRIGGER immutable_provider_configuration_audit BEFORE UPDATE ON provider_configuration_audit
BEGIN
    SELECT RAISE(ABORT, 'Provider configuration audit is immutable');
END;

CREATE TRIGGER retained_provider_configuration_audit BEFORE DELETE ON provider_configuration_audit
BEGIN
    SELECT RAISE(ABORT, 'Provider configuration audit is retained');
END;
