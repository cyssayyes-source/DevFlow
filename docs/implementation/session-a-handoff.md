# Original Session A Handoff

handoff_status: superseded
ownership_mode: parallel_split

## User Correction: Parallel A Work

The user corrected the orchestration instruction on 2026-12-07 before this
handoff draft was committed. The whole-session replacement/release order is
withdrawn. Original A retains the main line and continues configuration API,
normal CLI/bootstrap configuration activation, generation/control and desktop
shutdown. A second A chat will receive a separate parallel scope; it does not
replace this chat. Cross-domain composition, migration numbering, dependencies
and contract publication remain serialized through original A.

A62 `ed1c0e5` remains stable. The allocation is now fixed in
`session-a-parallel-plan.md`: original A1 owns product entry, lifecycle and shared
publication; A2 owns tool Gateway/catalog/journal and machine validation. A1
does not edit those A2 files in parallel.
The next A1 increment is A63, documented in `desktop-profile-api-status.md`:
authenticated configuration API and explicit normal CLI read-only activation.
Migration0035 is reserved for A2 in `session-a1-a2-migration-allocation.md`;
A63 does not change the current read@5 profile or A2 production files.
No completed code is reverted. The release/stop statements below are the
historical draft prepared under the withdrawn instruction, not current orders
or current ownership. The technical evidence and continuation pointers remain
valid. No paused/completed goal state was set and no release commit occurred
before this correction.

## Superseded Release Draft

Released on 2026-12-07 after A62. The original A chat will not start A63 or
further implementation. Production/test/documentation implementation writes
have stopped; this release record and its documentation-only commit are the
final bookkeeping action. All A command sessions have ended. All agents used
by this A chat have completed their assignments, reported no running commands,
and have no pending write assignment. Do not resume their old tasks.

The overall A objective is incomplete and transfers to the new A continuation
chat. This release is not acceptance of G2/G3/G4/G5 or completion of all A work.

## Stable Commits And Exact Scope

- A62: `ed1c0e5d6d8641bed7c6349a76f083439b020e4f`,
  `feat(runtime): persist trusted desktop model choices and profiles`.
- Previous A61: `3bc41e8`, trusted Python desktop execution composition and
  retained original shutdown resources.
- A60: `be5027e`, generation exchange / contract 2.5.0.
- A59: `8498d40`, single-use original-Run memory credentials.
- A58: `e1fa771`, execution shutdown bridge.
- A57: `a42cba0`, explicit LangChain dispatch and same-object request metering.

A62 committed exactly these 14 files, using `git commit --only`:

```text
backend/README.md
backend/migrations/0034_desktop_profiles.sql
backend/src/devflow/infrastructure/credentials/persistent.py
backend/src/devflow/runtime/desktop_profile_preset.py
backend/src/devflow/runtime/desktop_profiles.py
backend/src/devflow/runtime/run_creation_intents.py
docs/implementation/desktop-profile-status.md
docs/implementation/session-a-progress.md
pyproject.toml
tests/runtime/test_desktop_profile_intents.py
tests/runtime/test_desktop_profile_preset.py
tests/runtime/test_desktop_profiles.py
tests/storage/test_desktop_profile_migration.py
tests/storage/test_provider_configuration_transactions.py
```

This handoff file is committed separately so it can name the exact stable A62
hash without amending that implementation commit. Nothing was pushed.

## Worktree And Agent Ownership

After A62, scoped `git status --short` was empty for A runtime/API/bootstrap,
credentials, migrations, runtime/storage/integration tests, pyproject/uv.lock,
backend README and A progress. There is no uncommitted A production fix or test
that must be salvaged before continuing.

Untracked A planning/review notes from earlier rounds remain intentionally
uncommitted. They are scratch task specifications, not additional stable
capabilities; prefer the committed status documents and actual code. They
include `desktop-profile-task.md`, `a-agent-tasks.md`, the `a7-*` task/review
notes, active-budget/failure/time task notes, backup-review/verifier tasks,
deadline-review, native-version, owner-recovery task/review notes, private-
directory, retry-consumer, run-driver task/review, unstarted-cancel-test,
validation applicability/consumer/integration notes, write-barrier-review,
and the older artifact/catalog_store/desktop_http/desktop_protocol/messages/
recovery-next/run_creation/tool_metadata_v2 status drafts. They were neither
deleted nor promoted into release evidence. The new continuation may inspect
them when useful; do not execute stale assignments from them automatically.

Other dirty files are not this A round: B's human-control/boundary reader work,
L's telemetry implementation/tests, frontend Provider/settings/vault/UI work,
shared design/planning changes and `.local` artifacts. Preserve them. In
particular the active frontend design chat owns its in-progress
`desktop/src/main/index.ts`, Provider connection/credentials, preload and
renderer settings/selection files. C74 is a separate stable main client/broker,
not ownership of those dirty files. No other chat's work was staged by A62.

The final A delegation results were:

- `generation_contract`: pure preset and four intent consumer cases completed;
  both files included in A62; no running commands or pending assignment.
- `b80_review`: transaction helpers, migration and storage cases completed;
  included in A62; no running commands or pending assignment.
- `run_authorization_review`: earlier review completed, no current write task.
- Older A review/implementation agents are not active work in this handoff.

Root's last strict command exited successfully. A process inventory after the
tests found only the other chat's `tests.agent.test_question...` processes;
those were not terminated. No A test/dev server is retained.

## Verification And Defects

All 31 new A62 cases passed in focused groups without skips, SDK calls or paid
requests. The exact scope and initial failures are in
[desktop-profile-status.md](desktop-profile-status.md).

Executed checks and results:

- `uv run --no-sync python -m unittest tests.runtime.test_desktop_profile_preset -q`:
  six cases, 19.600 seconds.
- `uv run --no-sync python -m unittest tests.runtime.test_desktop_profiles -q`:
  final 11 cases, 48.004 seconds.
- `tests.runtime.test_desktop_profile_intents`: four actual registry/intent/
  dual-SQLite/Windows-owner cases reported by the delegated worker, 29.781
  seconds. Root then ran the added
  `DesktopProfileIntentTests.test_queued_original_run_blocks_replacement_and_revocation`:
  one case, 6.390 seconds.
- `tests.storage.test_provider_configuration_transactions`,
  `tests.storage.test_desktop_profile_migration` and existing
  `tests.storage.test_provider_configurations`: 16 cases, 4.057 seconds,
  reported by the storage worker. Nine are new; upgrade 33 to 34 preserves
  every old table row and does not infer desktop profiles.
- `uv run --no-sync python -m unittest tests.runtime.test_run_profiles tests.runtime.test_profiled_runs tests.runtime.test_run_creation_intents tests.integration.test_architecture -q`:
  37 existing cases, 69.408 seconds.
- `uv run --no-sync mypy --no-incremental backend/src/devflow/runtime/desktop_profiles.py backend/src/devflow/runtime/desktop_profile_preset.py backend/src/devflow/runtime/run_creation_intents.py backend/src/devflow/infrastructure/credentials/persistent.py`:
  final normal-import strict pass for all four modules.
- Scoped working-tree/index `git diff --check`: passed.

B independently reproduced one P2: SQL filtered out non-null revoked timestamps
before validating them. `revoked_at='not-a-time'` yielded an empty healthy
snapshot. Reproduction: 3.625 seconds. The fixed `_current_heads` validates
all managed heads before excluding valid revoked ones; both registration
capacity and snapshot selection use it. Root's permanent real SQL test checks
registration zero writes and shared storage fault, then snapshot fault. B's
exact independent rerun passed in 3.644 seconds with no remaining concrete
defect reported in that narrow scope.

Test-only failures retained in evidence: an incorrect artifact publication
method, an intent helper shadowing `RuntimeFixture.service`, a corruption
injection blocked by the retained-head trigger, and the final strict check
requiring an explicit `list[FrozenRunProfile]` annotation after refactoring.
No production guard was relaxed to accommodate those tests.

No known unresolved concrete A62 defect remains. This does not certify the
entire A codebase. B84 had requested a new narrow review of its independent
question-return proof; original A did not perform it after the release order
and told B not to wait on original A as a submission gate. B79 remains a
candidate until A implements its durable retry-resolution business decision.

## First Continuation Step

Implement the nonsecret authenticated configuration exchange and the explicit
installed launch selection, then connect C74's native generation chain. Keep
them on the existing runtime and original resource lifecycle.

1. Consume `DesktopProfileRegistry` and `DesktopProfileProposal` in
   `runtime/desktop_profiles.py`. One config ID denotes one model choice;
   updates create immutable versions. Register/revoke/receipt resolution,
   bounded current/history discovery and verified `snapshot()` are already
   implemented. Do not create a second provider registry.
2. Define the independent profile wire/capability and fixed API routes through
   the existing authenticated DesktopSession/server. The current frozen
   generation schema does not expose profile registration. Keep original
   instance/candidate correlation, expected-version CAS, canonical full
   ProviderBinding/model/profile identity and original-key resolution after a
   lost response. Distinguish persisted registration from activation in the
   current instance. Do not silently overwrite/create a new ID on timeout.
3. A61 `DesktopExecutionOptions(profiles, bindings, projection_policy)` and
   `compose_desktop_execution` validate existing trusted data. Ordinary
   `python -m devflow` still selects metadata-only execution. Add only an
   explicit trusted installed selection, preserving `run_desktop`'s original
   resources and A58 safe-exit evidence. Saving settings must not restart an
   active/unknown owner. The fixed read catalog still requires explicit trusted
   installation/availability; registry registration does not enable it.
4. `RunCreationIntentService(..., profile_loader=registry.snapshot)` is ready
   for fresh preparation. Original key replay precedes loader access; confirm
   rechecks the exact original intent profile rather than selecting today's
   version. Do not replace old Run configuration or migrate old graph epochs.
5. C74's stable code is `desktop/src/main/backend/generationClient.ts`,
   `generationCodec.ts`, `generationBroker.ts`, and
   `DesktopLifecycleClient.createGenerationClient()`. Handoff:
   [session-c-native-generation.md](../../desktop/docs/session-c-native-generation.md).
   Main must register/hold an explicit OpenAI or DeepSeek runtime choice and
   exact ProviderBinding-to-safe-environment-source mapping. Current renderer
   brand/URL inference, GET/POST probes and vault probe references are not that
   mapping. Other provider brands are not implicitly OpenAI/DeepSeek profiles.
6. Native confirmation fixes Workspace/Session/root/source, exact config/
   endpoint/model/profile and all seven budgets. C74 keeps a main attempt latch;
   a lost secret-bearing confirmation can only resolve, never silently reread
   the environment or resend the secret. Current Run version for consumed
   revoke comes from `getRun`, not the historical queued creation receipt.
   A60's secret slot/worker remains retained across HTTP disconnect and A61's
   shutdown. Close the broker on config replacement/revoke while preserving
   attempted intent identities for secretless resolution.
7. Give C an exact stable wire/API/bootstrap fixture and commit before installed
   main/UI validation. C74's dialog callback has fixture evidence, not actual
   Windows native-dialog layout acceptance. The currently installed/default
   backend does not advertise generation merely because internal A61 works.

## Accepted Decisions And Dependencies

- User explicitly chose native confirmation **for every Run**, showing model,
  workspace and budgets. Do not reopen the earlier supplier-choice question;
  use explicit registered choices and the same confirmation boundary.
- Use ChatOpenAI/ChatDeepSeek through the existing explicit
  `langchain_models_v1` profile. A57 locked `langchain-openai==1.8.7`,
  `langchain-deepseek==1.2.1` with existing core 1.9.1, OpenAI SDK 2.54.0 and
  httpx 0.29.0. Keep original metering/raw evidence/cleanup and old SDK profiles.
- Latest B stable dependencies seen: B81 `ac88568`, B82 `2f7056c`, B83
  `b938db3`. B79 `14df302` is an explicit new graph candidate, not an enabled
  migration. Do not re-run the long five-request matrix merely for handoff.
- C74 stable: `3e5d3a5`. C owns platform/desktop; the independent frontend design
  chat owns its current Provider/settings/vault changes. Do not edit those
  paths without coordinating ownership.
- T owns tool registry/discovery/handlers, C owns Windows platform adapters,
  L owns telemetry. A still owns Gateway transactions, authorization,
  bootstrap, API, dependency publication and cross-domain composition.
- Direct A/B/C coordination was authorized for the goal. This session has no
  new authorization to message T, L, frontend or unrelated chats. The
  orchestrator will read this file; no reply to it was sent.
- No real secrets, paid requests, shared distribution rebuild/replacement or
  push occurred in A62. Preserve the optional/explicit capability gates.

After the first integration above, remaining A responsibilities still include
public control composition, validation applicability/machine acceptance,
executed old-owner recovery, restore/upgrade, T Gateway integration, L's
post-commit business telemetry connection and full milestone acceptance. Use
the current three-session plan plus committed A/B/C/T/L progress to select the
next dependency; internal component checks alone do not close those gates.
