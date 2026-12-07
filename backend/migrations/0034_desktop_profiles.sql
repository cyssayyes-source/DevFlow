CREATE TABLE desktop_profile_versions (
    config_id TEXT NOT NULL,
    config_version INTEGER NOT NULL,
    proposal TEXT NOT NULL CHECK(json_valid(proposal) AND json_type(proposal)='object'),
    profile_document TEXT NOT NULL CHECK(json_valid(profile_document) AND json_type(profile_document)='object'),
    profile_hash TEXT NOT NULL CHECK(length(profile_hash)=64 AND profile_hash NOT GLOB '*[^0-9a-f]*'),
    created_at TEXT NOT NULL,
    PRIMARY KEY(config_id, config_version),
    FOREIGN KEY(config_id, config_version) REFERENCES provider_configurations(config_id, config_version)
) STRICT;

CREATE TRIGGER immutable_desktop_profile_version BEFORE UPDATE ON desktop_profile_versions
BEGIN SELECT RAISE(ABORT, 'Desktop profile versions are immutable'); END;

CREATE TRIGGER retained_desktop_profile_version BEFORE DELETE ON desktop_profile_versions
BEGIN SELECT RAISE(ABORT, 'Desktop profile history is retained'); END;
