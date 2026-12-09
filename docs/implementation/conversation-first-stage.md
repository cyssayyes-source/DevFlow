# Conversation Visibility: First Delivery

2026-12-09, Asia/Shanghai. Implements P0/P1 from the user's conversation and
execution visibility plan. P2/P3 remain separate runtime/graph work; this
delivery does not claim live compiled topology or node-instance tracing.

## Original Request

Read-only evidence is in [conversation-latency-evidence.md](conversation-latency-evidence.md).
The original request failed at `require_confirmed_inputs`, before any model
attempt, because the installed validation source subclass did not accept
`preparation_check`. Stable fix `5593688` already fixes this defect. The
request entered recovering after 15.011 seconds and was cancelled at 59.535
seconds. Accounting updates are not evidence of model progress.

The 11.371 seconds between running admission and graph start remain
unattributed. This request supplies no evidence that extra planner/evaluator
model calls caused its latency, so no direct-answer bypass was introduced.

## Conversation And Read Ownership

- `ConversationTimeline` groups authenticated session message pages by Run.
  History no longer depends on the 256-entry local send journal.
- `ConversationReadIpc` exposes only bounded `listSessionMessages` and
  `getSessionRunSnapshot` reads, validates frozen/logical contracts, checks
  session/workspace/Run ownership, and retires late results on navigation.
- Historical snapshots do not acquire or change the current Run's sole live
  observation. Only a validated protocol-mismatch error permits one legacy
  snapshot fallback; there is no retry of a model or tool operation.
- `GenerationSendModel` exposes the local original text before configuration
  preparation completes. Unknown receipts retain the original Send and do
  not infer success or silently dispatch again.
- Only the assistant message referenced by `result_message_id` with
  `usage_class=run_result` appears as the formal response. Internal and
  superseded assistant output is excluded from ordinary conversation.
- Failure and cancellation remain in their original round. Recovering means
  an unverified recovery outcome, not a provider call. Unsynchronized
  observations stop elapsed updates and never animate assumed progress.
- `ExecutionInspector` is closed initially and has Execution, Changes and
  Diagnostics groups. Approvals/questions retain their existing composer
  location. Historical detail is explicitly limited to its loaded snapshot;
  current-Run-only paging is disabled there.
- Scroll follows only a reader at the bottom; other readers retain their
  position and see a new-content control. Positions are kept per session.
- Formal text supports Markdown, tables, highlighted code and copy actions.
  React Markdown 10.1.0 and remark-gfm 4.0.1 are pinned (MIT, React 19
  compatible). Raw HTML stays escaped, remote images do not load, and link
  controls copy HTTP(S) URLs without granting navigation or file access.

## Verification

- `npm run build:desktop`: renderer/Electron types, all generated contract
  checks and production bundles passed. Existing large-chunk warning remains.
- Conversation IPC/history/send tests: 26 focused cases passed, including
  same-version event-order protection, late owner changes, protocol fallback,
  unknown Send, exact source retention and navigation invalidation.
- Browser `generation-send.browser.mjs --conversation`: immediate text,
  formal-only results, multi-round reload, failed/cancelled rounds, side panel
  visibility, desktop/mobile width, focus and scroll restoration passed.
  Markdown/highlight/copy and inert HTML/image/link cases also passed.
- The UI worker also passed the existing sources, reconnect, single-Send and
  RunFacts browser scenarios before the final Markdown/scroll additions.
- Clean backend snapshot `5639229` was built separately, excluding other
  writers' dirty runtime/telemetry files. 409 installed source/schema/migration
  files matched that clean source. Its actual installed-package validation
  preparation and offline four-request Owner consumer passed: 3 tests,
  247.454 seconds, no skip or paid provider requests.

## Installation Follow-Up

The user closed the desktop normally. Installing the clean package exposed
an additional release defect: changed `tools.py` code was still published
under the old native tool versions. The original database correctly refused
the conflicting definition. Commit `bd9a402` publishes new portable catalogs;
the clean packaging worktree contains its equivalent `7923ee2` on `5639229`.
All 316 backend source/data files compared byte-for-byte with that checkout.
The complete wheel was installed without individual source overlays:
`9256f49e2a745f9aa84f18510b905e38e8accceef2c5bf1c8354b621a50fa0bb`.

Existing-data startup then correctly refused `DESKTOP_PROFILE_PRESET_CHANGED`.
One current inactive configuration differed only in `actor_tools` and
`tool_catalog`. Under the original data-directory lease, a bounded maintenance
script used `DesktopProfileRegistry.register` with expected version 1 to
register version 2. Model choice, endpoint, credential reference, instructions,
graph, capabilities and budgets were checked unchanged. It verified the old
profile bytes and all Run rows unchanged, no active Run or retained claim,
and a valid new registry snapshot. No SQL profile rewrite, credential lookup,
Run replay or model request occurred. Automatic future catalog/profile upgrade
remains an open release-protocol issue in `bug-list-a1-a2.md`.

The actual `ApplicationBackend` diagnostic subsequently reported `ready` /
`healthy` and completed the normal shutdown with `safeExit: true`. The normal
desktop launcher was then restarted against the same existing user data;
its log confirms `DevFlow desktop window is ready.` and
`DevFlow backend: ready healthy null`. No production startup timeout was
changed. Earlier failed diagnostics and their stacks remain in `.local`;
the original mixed bundle remains in `desktop/.backend-backup-before-5639229`.
The current renderer/Electron build also contains C's separately owned dialog
changes, which are not included in this conversation commit.

## Remaining Scope

P2 needs a separately versioned activity projection with real phase timestamps,
instances, replay cursors and explicit gaps. P3 must obtain the Run's exact
compiled LangGraph topology and observed lifecycle facts before React Flow/ELK
can render it. Current UI deliberately shows graph unavailable, does not map
roles to fake nodes, and does not expose raw checkpoint/debug state. Complete
tool parameters/output and historical detail paging need corresponding bounded
read contracts. Session history currently retains at most 1000 messages in
this view and reports that limit explicitly.

## Question Submission Repair

The user's pending question required only `objective`; `additional_context`
was optional. The renderer compiled its dynamic response schema with Ajv,
which requires `new Function` and is forbidden by the installed renderer CSP.
The existing browser fixture omitted that CSP, hiding the failure. Adding the
production policy reproduced a click that produced neither validation errors
nor a request. The renderer now checks only the six closed QuestionField
variants already validated by main, without code generation or coercion.
Backend validation, original question versions and idempotent dispatch remain
unchanged. The security policy is unchanged.

Sixteen model tests passed, including differential checks against Ajv. The
browser suite passed under the production CSP, including the user's two-text
field layout with only the required Chinese objective filled, exactly one
submission, unknown-outcome retries and desktop/mobile layouts. Full desktop
build and generated contract checks passed. No actual user answer or provider
call was submitted. The already-open window still needs to load the new
renderer; it was not restarted while its original Run awaited human input.
