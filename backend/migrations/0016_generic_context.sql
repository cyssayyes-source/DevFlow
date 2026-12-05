CREATE TABLE context_tool_exposures (
    exposure_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    profile TEXT NOT NULL CHECK(json_valid(profile)),
    exposure TEXT NOT NULL CHECK(json_valid(exposure)),
    exposure_hash TEXT NOT NULL CHECK(length(exposure_hash)=64),
    config_hash TEXT NOT NULL CHECK(length(config_hash)=64),
    catalog_refs TEXT NOT NULL CHECK(json_valid(catalog_refs)),
    created_at TEXT NOT NULL,
    UNIQUE(exposure_id,run_id),
    FOREIGN KEY(exposure_id,run_id) REFERENCES artifacts(id,run_id)
) STRICT;

CREATE TRIGGER context_tool_exposure_artifact BEFORE INSERT ON context_tool_exposures
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.exposure_id AND run_id=NEW.run_id
    AND classification='restricted_raw' AND kind='generic_tool_exposure' AND content_hash=NEW.exposure_hash)
BEGIN SELECT RAISE(ABORT, 'Tool exposure requires exact registered Run artifact'); END;
CREATE TRIGGER immutable_context_tool_exposure BEFORE UPDATE ON context_tool_exposures
BEGIN SELECT RAISE(ABORT, 'Tool exposure is immutable'); END;
CREATE TRIGGER retained_context_tool_exposure BEFORE DELETE ON context_tool_exposures
BEGIN SELECT RAISE(ABORT, 'Tool exposure is retained'); END;

CREATE TABLE generic_context_assemblies (
    assembly_id TEXT PRIMARY KEY NOT NULL CHECK(length(assembly_id) BETWEEN 1 AND 256),
    run_id TEXT NOT NULL REFERENCES runs(id),
    identity TEXT NOT NULL CHECK(json_valid(identity)),
    context TEXT NOT NULL CHECK(json_valid(context)),
    source_guard TEXT NOT NULL CHECK(json_valid(source_guard)),
    manifest TEXT NOT NULL CHECK(json_valid(manifest)),
    input_ref TEXT NOT NULL,
    manifest_ref TEXT NOT NULL,
    assembly_ref TEXT NOT NULL,
    exposure_ref TEXT NOT NULL,
    input_hash TEXT NOT NULL CHECK(length(input_hash)=64),
    manifest_hash TEXT NOT NULL CHECK(length(manifest_hash)=64),
    assembly_hash TEXT NOT NULL CHECK(length(assembly_hash)=64),
    exposure_hash TEXT NOT NULL CHECK(length(exposure_hash)=64),
    dispatch_spec TEXT NOT NULL CHECK(json_valid(dispatch_spec)),
    dispatch_hash TEXT NOT NULL CHECK(length(dispatch_hash)=64),
    created_at TEXT NOT NULL,
    FOREIGN KEY(input_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(manifest_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(assembly_ref,run_id) REFERENCES artifacts(id,run_id),
    FOREIGN KEY(exposure_ref,run_id) REFERENCES context_tool_exposures(exposure_id,run_id)
) STRICT;

CREATE TRIGGER generic_context_assembly_artifacts BEFORE INSERT ON generic_context_assemblies
WHEN NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.input_ref AND run_id=NEW.run_id
    AND classification='restricted_raw' AND content_hash=NEW.input_hash)
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.manifest_ref AND run_id=NEW.run_id
    AND classification='restricted_raw' AND content_hash=NEW.manifest_hash)
    OR NOT EXISTS (SELECT 1 FROM artifacts WHERE id=NEW.assembly_ref AND run_id=NEW.run_id
    AND classification='restricted_raw' AND content_hash=NEW.assembly_hash)
    OR NOT EXISTS (SELECT 1 FROM context_tool_exposures WHERE exposure_id=NEW.exposure_ref
        AND run_id=NEW.run_id AND exposure_hash=NEW.exposure_hash)
BEGIN SELECT RAISE(ABORT, 'Generic context requires exact registered Run artifacts and exposure'); END;
CREATE TRIGGER immutable_generic_context_assembly BEFORE UPDATE ON generic_context_assemblies
BEGIN SELECT RAISE(ABORT, 'Generic context assembly is immutable'); END;
CREATE TRIGGER retained_generic_context_assembly BEFORE DELETE ON generic_context_assemblies
BEGIN SELECT RAISE(ABORT, 'Generic context assembly is retained'); END;
