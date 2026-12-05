CREATE TABLE tool_group_closures (
    call_id TEXT PRIMARY KEY NOT NULL REFERENCES role_tool_mappings(call_id),
    group_ref TEXT NOT NULL REFERENCES role_tool_groups(group_ref),
    run_id TEXT NOT NULL REFERENCES runs(id),
    reason TEXT NOT NULL CHECK(reason IN ('superseded','denied')),
    evidence_ref TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY(evidence_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
CREATE TRIGGER tool_group_closure_binding BEFORE INSERT ON tool_group_closures
WHEN NOT EXISTS (SELECT 1 FROM role_tool_mappings m WHERE m.call_id=NEW.call_id
    AND m.group_ref=NEW.group_ref AND m.run_id=NEW.run_id)
    OR EXISTS (SELECT 1 FROM tool_calls c WHERE c.id=NEW.call_id AND c.status IN ('started','unknown'))
BEGIN SELECT RAISE(ABORT,'Closure requires an original unreserved call'); END;
CREATE TRIGGER closed_tool_call_no_insert BEFORE INSERT ON tool_calls
WHEN EXISTS (SELECT 1 FROM tool_group_closures g WHERE g.call_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'Closed mapped call cannot be planned again'); END;
CREATE TRIGGER closed_tool_call_no_restart BEFORE UPDATE OF status ON tool_calls
WHEN NEW.status IN ('planned','started')
    AND EXISTS (SELECT 1 FROM tool_group_closures g WHERE g.call_id=NEW.id)
BEGIN SELECT RAISE(ABORT,'Closed mapped call cannot be reserved again'); END;
CREATE TABLE tool_group_results (
    group_ref TEXT PRIMARY KEY NOT NULL REFERENCES role_tool_groups(group_ref),
    run_id TEXT NOT NULL REFERENCES runs(id),
    evidence_ref TEXT NOT NULL,
    document TEXT NOT NULL CHECK(json_valid(document)),
    recorded_at TEXT NOT NULL,
    FOREIGN KEY(evidence_ref,run_id) REFERENCES artifacts(id,run_id)
) STRICT;
CREATE TRIGGER tool_group_result_binding BEFORE INSERT ON tool_group_results
WHEN NOT EXISTS (SELECT 1 FROM role_tool_groups g WHERE g.group_ref=NEW.group_ref AND g.run_id=NEW.run_id)
BEGIN SELECT RAISE(ABORT,'Tool result group belongs to its original Run'); END;
CREATE TRIGGER immutable_tool_group_closure BEFORE UPDATE ON tool_group_closures
BEGIN SELECT RAISE(ABORT,'Tool group closure is immutable'); END;
CREATE TRIGGER retained_tool_group_closure BEFORE DELETE ON tool_group_closures
BEGIN SELECT RAISE(ABORT,'Tool group closure is retained'); END;
CREATE TRIGGER immutable_tool_group_result BEFORE UPDATE ON tool_group_results
BEGIN SELECT RAISE(ABORT,'Tool group result is immutable'); END;
CREATE TRIGGER retained_tool_group_result BEFORE DELETE ON tool_group_results
BEGIN SELECT RAISE(ABORT,'Tool group result is retained'); END;
