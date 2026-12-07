# Immutable Run Runtime Profiles

## Scope

A49 fixes the internal creation-to-configuration boundary. A trusted composition
provides `FrozenRunProfile` values and an explicit `TrustedRunProfiles` registry.
The existing `CreateRunRequest.model.configuration_ref`, provider, model, and API
profile must select exactly one profile. Missing and ambiguous selections fail.
No HTTP capability, secret reader, graph pump, or credential grant is introduced.

The profile fixes provider and model bindings, catalog and actor aliases,
capabilities, graph/state versions, tool-call bound, output/timeout/transport
settings, capacity and estimation policy, requirements, loop policy, and all
four role instruction versions/hashes. It contains references, never secret
values. Canonical bytes are bounded to 1 MiB. Historical decoding does not replace
old instructions with current ones; execution configuration checks compatibility.

## Consumption

- `RunService(..., health=original_health)` registers creation operations with the
  lifecycle gate and rechecks health before observation and transaction commit.
- `create_profiled(session_id, request, idempotency_key=..., profiles=...)` checks
  the original receipt before selecting or reading the current profile. It stores
  the full profile and its hash in the existing immutable Run configuration.
  Trigger, sources, configuration, events, and receipt commit together.
- `runtime_profile(run_id)` reads and validates the original snapshot. A legacy
  Run without a profile refuses automatic reconstruction from today's presets.
- `AgentRuntimeService.configure_from_run(identity, original_run_service)` uses
  the same database and HealthGate, reconstructs exact four-role dispatch specs,
  and reuses registered exposures after an interrupted configuration. Existing
  roles are immutable. Missing role configuration after graph dispatch refuses.
- Direct `configure(...)` also checks the stored profile, so it cannot substitute
  a different output limit, thinking/streaming mode, role exposure, or policy.

Provider revocation and current catalog/source checks remain independent of
historical profile reads. The profile is configuration, not permission to spend
or execute. Public Run creation/control and trusted generation setup remain
closed until the production retained driver and lifecycle are assembled.

## Validation

- Existing Run creation: 20 tests, 24.597 seconds.
- Creation lifecycle/storage boundary: 5 tests, 32.688 seconds.
- Frozen profile validation: 11 tests, 59.403 seconds; two final selection cases
  rerun in 8.101 seconds.
- Profiled queued creation/reopen/rollback: 6 tests, 84.823 seconds.
- Existing real Agent facade: 10 tests, 72.062 seconds.
- Initial actual profiled facade consumer: 3 tests, 60.924 seconds. Real separate
  workspace, original four-role settings, whole-database/artifact replay checks,
  original unsent checkpoint reopened, and one offline DeepSeek SDK request.

Independent review reproduced two faults: missing last health check in role
configuration and missing shared fault broadcast on configuration storage error.
Both were fixed, including the policy ledger's final commit check. Dedicated
transaction regressions passed with the three actual consumer cases (five tests,
93.229 seconds; root rerun 113.586 seconds). Root nonincremental strict mypy passed
83 entries, and the final two changed configuration modules passed independently.
Two additional cases cover healthy refusal of legacy profiles and policy-commit
maintenance rollback. The first combined run passed the legacy case but used
the wrong expected error code for the policy case; corrected to the existing
`BACKEND_NOT_READY` code, that case passed in 10.015 seconds. No production guard
was relaxed. There are 59 distinct selected tests across this round's modules.
Initial consumer fixture assumptions about OpenAI thinking and omitted
empty tools were corrected; no protocol or provider validation was relaxed.

These checks cover same-process service/saver rebuild with explicit fixture
ownership. They do not prove old-owner takeover, automatic production scheduling,
installed active shutdown, machine validation, or G3/G4 completion.
