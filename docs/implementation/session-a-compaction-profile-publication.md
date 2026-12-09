# A120 - Explicit Compaction Profile Publication

Status: versioned registration, normal source CLI and actual dynamic HTTP
execution verified in the shared checkout. Builds on A118 `5f8916c` and A119
`258c3e2`. Installed desktop selection and response-latency acceptance remain
separate; neither B6 nor the overall A responsibilities are complete.

## Stable Interface

The explicit `--desktop-compaction-agent` flag requires the original fd3 owner
pipe and v2 startup frame, alongside `--desktop --data-dir <absolute path>`.
It is mutually exclusive with the three existing Agent flags. The trusted
Python equivalent is `run_desktop(..., compaction_agent=True)`; no startup
document or renderer-supplied field selects a graph or tool permission.

`DesktopProfileRegistry(..., logical=True, compaction=True)` requires the actual
combined catalog. `build_desktop_agent_profile(..., compaction=True)` freezes
`desktop-agent-compaction-v1`, profile3/state12, `langchain_attempt_v1`, the
default `CompactionPolicy()` and the original compactor instruction fingerprint.
The policy triggers at80% and retains four recent groups; A118 selection stays
bounded to complete contiguous optional formal results. Original summary calls
count as logical steps. Technical call/context bounds and per-call approvals
remain; no synthetic Run deadline or hidden seven-budget configuration appears.

The capability is `desktop-profiles.v4`, with seven fixed authenticated POSTs:
`/desktop-profiles/v4/{register,resolve-register,revoke,resolve-revoke,get,list,history}`.
The request shapes remain the original nonsecret proposal/CAS/key/query shapes.
The response adds original `compaction_policy` and `compaction_instruction` only
for compaction records. Prior budget, readonly-logical and combined-logical
records retain their original fields and policy values. Replaying an old key
returns its original receipt; only explicit CAS registration changes policy.
Old APIs reading profile3 return409 `DESKTOP_PROFILE_PROTOCOL_MISMATCH`, without
classifying that valid history as storage corruption.

Request16KiB/response256KiB bounds, final-envelope byte pagination, original
instance binding, health, active-Run mutation refusal and callback ownership
remain unchanged. Contract release2.15.0 adds only the new schema; all previous
frozen documents and baseline files remain unchanged. Default metadata startup
and the other Agent modes do not select compaction. The new mode continues to
use `desktop-generation.v2`, existing logical observation/control and the exact
packaged combined catalog. No catalog source digest, version or migration changes.

## Verification

260 distinct contract/runtime/API/CLI/integration/architecture tests passed
without skips across the focused commands:

- New registry/preset tests8 in496.399s; selected old-mode regressions5 in73.244s.
  Real SQLite/catalog/create_profiled fixtures verify source-first filtering,
  historical replay, explicit CAS, current instruction checking, active-Run
  protection, unchanged original ToolRefs and zero registration execution.
- New authenticated HTTP tests3 in190.270s. They cover v4 registration,
  canonical binding, history pagination/revocation/rebuilt-service resolution,
  old-domain mismatch and closed/authenticated/capability-gated requests.
- Actual fd3 CLI rejection case passed in the initial two-case command. The
  initial startup case timed out at the unchanged20-second gate while other
  tests ran; command duration32.075s. After those commands ended, the same
  register/prepare/revoke/restart test passed alone in24.403s. Both launches
  retain the original20-second gate. No Run, credential read or model request
  occurs; an outbound-connection audit rejects external network use.
- Dynamic composition flag rejection passed. The first actual generation
  consumer timed out reading confirm at its original30-second bound; whole
  two-case command65.100s, with original cleanup completed. The fixture now
  permits only secretless original-intent resolve after that exact timeout,
  never another confirm/key/credential upload. Its final actual request,
  observation/SSE, pause/continue/guidance, active-config refusal and retained
  cancellation case passed in72.077s. This does not establish that the final
  run exercised the timeout branch or close the earlier latency defect.
- Full `contracts.check --base-ref 258c3e2` passed236 tests in15.237s and validated
  42 schemas, OpenAPI and18 release baselines. The agent's29 v1-v4 tests are a
  subset, not counted twice. Architecture4 passed in3.290s.

The dynamic consumer registers through v4, prepares/confirms through generation
v2, and executes the ordinary state12 planner via the original Gateway with an
offline transport. Its original HTTP close is blocked during cancellation;
lease/claim and nonterminal status persist until that close completes. Final
state is exactly one cancelled/not_run result with zero reservations/claim,
one request/close, unchanged workspace and no secret/hash in SQL/artifacts.
It does not repeat A118's useful-summary/fallback Owner matrix.

Independent narrow static review found no definite blocker in mode selection,
history/CAS/receipt, API projection and lifecycle wiring. Shared performance
hunks were excluded from that review. Standard nonincremental strict mypy
reported only two missing imports in concurrent telemetry/sdk.py:
`langfuse.api.opentelemetry` and `langfuse.api.client`. It did not pass globally.
Using the same repository options with `ignore_missing_imports=True` only for
those two exact modules passed all seven changed production modules. No source
or repository typecheck setting was weakened, and no Langfuse dependency was
restored. This scoped result is not telemetry typecheck acceptance.

```powershell
uv run --no-sync python -m unittest -v tests.runtime.test_desktop_compaction_policy
uv run --no-sync python -m unittest -v tests.api.test_compaction_profiles
uv run --no-sync python -m unittest -v tests.integration.test_compaction_cli
uv run --no-sync python -m unittest -v tests.integration.test_compaction_cli.CompactionCliTests.test_register_prepare_revoke_restart_preserves_original_profile_and_availability
uv run --no-sync python -m unittest -v tests.integration.test_logical_desktop_generation.CompactionDesktopGenerationTests
uv run --no-sync python -m unittest -v tests.integration.test_logical_desktop_generation.CompactionDesktopGenerationTests.test_current_profile_send_observation_controls_and_retained_shutdown
uv run --no-sync python -m contracts.freeze 2.15.0
uv run --no-sync python -m contracts.check --base-ref 258c3e2
uv run --no-sync python -m unittest -v tests.integration.test_architecture
uv run --no-sync python -m mypy --no-incremental contracts/desktop_profiles_v4.py backend/src/devflow/__main__.py backend/src/devflow/api/profiles.py backend/src/devflow/bootstrap.py backend/src/devflow/runtime/desktop_agent.py backend/src/devflow/runtime/desktop_profile_preset.py backend/src/devflow/runtime/desktop_profiles.py
```

The scoped recheck used `mypy.main.process_options` on that exact argument list,
set `options.per_module_options[name] = {"ignore_missing_imports": True}` for
the two modules above, and called `mypy.build.build(sources=sources,
options=options)`. It returned an empty errors list and exit0; normal import
following and strict settings remained in effect elsewhere.

## Evidence Boundary And Next Steps

The actual source tests include pre-existing concurrent bootstrap/catalog
connection-reuse and model cleanup edits. Those changes remain outside A120.
Shared tested SHA256 values:

- `bootstrap.py`: `557848a41500bee2a6bff3706870ea344312d5e3b8aa3d346609bbb3f91b2273`.
- `runtime/desktop_agent.py`: `d47528c04af8e15151d88b3dda9cb092bda58fc28efa0de402a2579e6c071f25`.
- `infrastructure/sqlite/database.py`: `4a865abab0b7936ae125718a00b1f1189e5ac3b364f97dedc3c203d22d8bf06c`.
- `runtime/models.py`: `9e44ee441cee024563fc9c3381b51ed2f530ca80e325799b960acd30d0a69bfb`.
- `runtime/model_dispatch.py`: `289fdb4254a237b57fbef5b905ead2ab30b1aa2fa91f2c670d64d4bd5f8e00ed`.

This is not clean-build, installed Electron or universal startup/HTTP-latency
acceptance. A-BUG-012 retains the first startup failure; A-BUG-016 records the
confirm response timeout. Neither product startup nor HTTP bounds were raised.
Complex repairs remain in `bug-list-a1-a2.md`, not sent to a bugfix chat.

C can explicitly consume the new mode, capability and profile projection after
this commit; existing desktop modes need no implicit upgrade. It must retain
the original unknown request/receipt and exact credential mapping. No Electron
mode, renderer, installer or shared distribution is changed here. Summary
capacity/final nonaccepted-summary fallback, installed compaction and full B6
acceptance remain open. No paid request, real credential, new worktree, dependency,
database migration or push. User-deleted Langfuse was not restored or exercised.

All command sessions, owned fixture resources and subagent tests have ended.
