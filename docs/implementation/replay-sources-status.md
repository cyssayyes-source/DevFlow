# Adopted Model And Tool Replay

Implemented and verified for internal facade integration. No commit or live
model request was made. No bootstrap capability is enabled by this change.

Migration0022_model_replay.sql. ReplaySourceService is owned by
GenericContextSourceService. Stable internal API:

- sources.replay.acquire(identity, model_step_id, server_now=...) returns
  AcquiredReplay with immutable message bytes and response/group-result source
  versions; replay.unit(unit_id=..., ordinal=..., mandatory=...) creates one
  indivisible ContextUnit.
- sources.replay.material(run_id, response_refs, server_now=...) returns bounded
  immutable tool_artifacts and continuation artifacts. It only loads registered,
  adopted and fully settled history; no caller-provided byte authority.
- Generic prepare/register/dispatch rederive selected complete group facts and
  original source validity; changed input watermarks remain original provenance,
  not current execution permission. Revoked original sources reject replay.
- load_dispatch returns (spec, bundle, tool_material, replay_material, measurement)
  for the paired factory/meter.

Facade integration: acquire selected original accepted model_step IDs, pass each
replay.unit(...) and every replay.sources member to GenericContextBuilder. Load
replay.material(...) for exactly those response refs; merge its tool_artifacts
with the current exposure material and pass artifacts to GenericRequestMeter.
Alternatively sources.load_model_material(run_id,bundle,server_now=...) derives
the same material for an already built bundle. prepare_context independently
recomputes authorized material/measurement and register_context checks the exact
group plus lineage in its transaction. No facade-created assistant/tool wrapper
or arbitrary artifact map can substitute for registered replay authority.

The changes depend on0021/f9bfa5c. AgentSourceService._units now consumes exact
variable-length groups through replay.partition_units. Its agent state remains a
single exact message. Original output and continuation JSON preserve their exact
Provider byte strings rather than being canonical-reserialized. Generic dispatch
remeasures using the same authorized immutable map after reopening services.

Replay source checks recurse immutable original plan/evidence lineage through
AgentSourceService.replay_source_check and _lineage(historical=True). The normal
ledger/source paths retain historical=False. Current source versions, hashes,
expiry, identity and original registered dispatch/exposure remain checked. The
historical path only removes the current input-head/execution-status requirement;
it never grants permission to act. Original exposure availability and Provider
binding revocation still fail closed through existing source verification.

Boundaries:

- Only accepted, locally retired responses and entire settled original groups
  are eligible. Unknown/unsettled calls never become fabricated not_executed.
- Input-superseded closures retain their actual reason; succeeded/adopted=false
  results remain visibly nonadopted. Current execution permission is independent.
- Continuation/raw maps are immutable and bounded to512 entries/32MiB, with an
  8MiB per-artifact bound. Combined catalog material is bounded to4096/32MiB.
- Tool JSON is complete permitted data. Messages over65,536 characters reject.
  referenced_bodies_included=false explicitly excludes nested stdout/stderr/raw
  references; machine verification cannot claim those bodies were inspected.
- Test composition is real SQLite/Gateway/SDK/Windows read with explicit fixture
  orchestration and trusted role context, not production AgentRuntime scheduling,
  epoch takeover, terminal acceptance or G3.

Verification, all offline and without skips:

- Initial full replay unit suite:12 passed in186.181s.
- Latest focused replay/source evolution checks:4 passed in120.853s. This includes
  actual confirmed apply_inputs, reopened historical actor replay, then ancestor
  revocation; late nonadoption, unexecuted closure and direct revocation.
- B's unchanged test_agent_replay_lineage:1 passed in27.181s. Planner-exclusive
  source revocation rejects acquire/material/expected/binding on existing and
  reopened services, preserving the original ledger and usable transaction.
- Latest complete SDK continuation suite:4 passed in169.075s. Both Providers and
  both transport modes send the actual second request after rebuilding sources,
  factory and checkpoint driver. Request bytes match measurement, original tool
  mapping/reasoning/raw survive, and current empty exposure adds no tool authority.
- Existing generic source/dispatch suite:22 passed in263.406s.
- All four touched production modules pass nonincremental strict mypy.
- git diff --check passes. No command sessions remain running.

Initial fixture failures (workspace/control-directory overlap and an incorrect
tool drain call) were corrected without weakening production checks. Early
integration exposed noncanonical Provider JSON; exact original bytes are now
preserved and validated separately from parsed semantics.

Root owns concurrent question_source_check/_question_basis and waiting-aware
AgentSource methods. This child changed only unit slicing, replay_source_check
and _lineage in that shared file; all other root edits are retained.
