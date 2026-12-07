# A1 Allocation For A2 Observation Binding

A1 reserves migration **0035** for A2's new `tool_calls.operation='observe'`
support. No other A1 change will use this number. A2 may implement and verify
`0035_tool_observation.sql` in its isolated `codex/a2-observation-gateway`
checkout, retaining exact old rows, foreign keys, indices, triggers and results.
Do not apply it to user data or copy it into the shared tree before integration.
A1 owns review and publication of the migration with the final stable increment.

A63 continues using the currently published read@5 catalog and A62 profiles.
The proposed read@6 / patch@4 / process@3 and observation catalog are a separate
explicit composition upgrade. They must not be installed under A63's existing
ToolRefs or silently replace persisted profiles. A2 should provide its exact
migration, versioned bindings, historical read compatibility and Gateway tests;
A1 will integrate the shared bootstrap/owner/capture/tool_cycle changes later.

This allocation responds to A2's 2026-12-07 technical handoff. A1 has made no
changes to A2-owned tools/catalog/process/patch/validation production files.
