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

## Loop-Only Follow-Up

A1 reserves **0036** for explicit loop-only configuration and accounting storage.
It follows A2's 0035; neither number is to be repurposed. Shared helper/field
semantics and remaining integration are recorded in
[loop-only-execution-status.md](loop-only-execution-status.md). The shared
helper alone does not publish the new Run mode. A2 can prepare its isolated
tool deadline consumers against that interface, retaining an original fixed
per-invocation timeout and exact old catalog identities. Final catalog numbers
are assigned at integration after checking all isolated source versions.

## A68 Integration

A1 integrated A2 `cd4a0ea`'s exact 0035 migration, SQL blob
`bb3b071e7d7b69468a8f3aebc5f2e4bac9ec9211`, with its scoped 34-to-35 migration
consumer. This does not integrate or activate the isolated observation Gateway
or catalog. Migration 0036 now follows it and provides nullable explicit
loop-only storage while preserving old rows, rowids, FKs and original timers.
The three new limits upgrade tests, three actual Windows observation upgrade
consumers and 47 old storage/active-time tests passed. Full evidence and current
runtime limitations are in the linked loop-only status document.

A2 can use A67 `4dee810`'s immutable `RunLimits` helper and this storage schema.
Normal Run creation still emits the legacy configuration; a production
loop-only fixture and the final catalog version allocation are pending. Do not
mutate an old configuration to pretend it is a new-mode execution fixture.
