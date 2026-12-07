# Session C implementation progress

Updated: 2026-12-08 (Asia/Shanghai). Scope and ownership remain defined by
`three-session-plan.md`. Component verification does not establish G1-G5 release.

## Round 98: published logical Run request codec

Consumes stable A85 6773cf7/contract2.10.0 with a separate readonly request type,
generated schema/semantic hashes and strict codec. Exact loop count, required
configuration, original source order and128KiB bytes are preserved; legacy budget,
deadline, secrets and caller-selected profile/tool fields refuse. The normal
build checks this ninth contract bundle. Existing generation wire is unchanged.

Isolated full desktop build and23 tests6.804s/no skip passed, including more
than90 Python/TypeScript request variants with exact canonical bytes and existing
accounting/generation regressions. Evidence:desktop/docs/session-c-logical-run-codec.md.
No guessed route/capability/IPC or production Send activation, no paid call,
credential read, package rebuild or cross-chat message. C96 maxLoops remains a
local preference until actual public creation/observation is published. C97 is
ab191e1; installer scope still awaits the pending choice. Full C/G3/G4/G5 active.

## Round 97: complete package inventory and read-only startup

Installer preparation found a real startup defect: the isolated Python identity
probe ignored its environment's bytecode setting and created21 unlisted .pyc
files in the C95 application. A clean-interpreter reproduction failed10.593s.
The probe now explicitly uses -I -B. A reusable complete package verifier checks
all actual files, relative paths, links, original provenance and payload hashes;
the package builder applies it before publishing. Ordinary empty directories
remain compatible with the original files-only manifest.

All21 distinct verifier/launcher cases passed across final groups; two attempts
had one missing isolated .venv fixture, whose corrected single case passed1.015s.
Build passed, actual new directory package passed340.797s, and strengthened
packaged Electron startup/relocation/single-instance/exit/restart passed127.142s.
After both original process exits, all7057 files and exact inventory still match:
no bytecode or other new installation files. Evidence/failures and artifact:
desktop/docs/session-c-package-integrity.md. Old C95 retains its failure evidence.

The isolated artifact uses C95's exact verified backend files and the fixed C97
desktop; it is not a later A/B wheel or shared distribution replacement. No paid
call, credential access, capability or repository dependency change. Installer
scope (per-user or all-users) remains the pending user choice; no installer,
registry edit, signing or upgrade was performed. C/G3/G4/G5 remains active.

## Round 96: configurable logical loop preference

The new-task composer now has a local maxLoops editor with strict nullable
positive safe-integer persistence. Missing legacy values remain unconfigured;
no default budget/deadline is filled. Save/clear, Cancel/Escape/Enter and session
changes preserve the intended draft boundaries. Active/uncertain-guidance tasks
do not expose the editor, and changing only maxLoops keeps the original model
configuration registered without another inspection or mutation.

Isolated full desktop build passed. The extended configuration browser passed
11.158s, existing controls18.668s and settings/provider22.675s. Desktop and390px
dark screenshots inspected. Initial controls environment failure0.883s is retained
in desktop/docs/session-c-loop-preference.md; the corrected run passed. No secret,
paid call, new wire/capability, package rebuild or cross-chat message. This is a
local preference only; actual loop-only Send waits for the stable creation and
observation interfaces. Full C/G3/G4/G5 remains active.

## Round 95: packaged offline model provisioning and download exit

Built an isolated unsigned Windows application from immutable7ee26b5, using
the existing scripts and locked dependencies. Shared runtime/distribution and
other owners' in-progress changes were not replaced. The package includes C94,
has7057 payload files, and retains metadata-only startup.

The new actual packaged-main/preload/UI consumer passed41.584s/no skip:
confirmation before download, all252139978 exact model bytes, encrypted metadata,
normal close during a partial second response, original backend exit0 before
application exit0, staging cleanup and preservation of the prior model/journal.
Two further process launches verify unverified metadata, no implicit download,
explicit revalidation and persistent Forget. Desktop/640px screenshots inspected.
Initial ASAR path and asynchronous wait mistakes were test-only and are preserved
in desktop/docs/session-c-offline-model-package.md with the final evidence.
Existing package regression also passed all7057 hashes and ASAR allowlist,
Chinese/space relocation, private Python/environment isolation, bundled images,
single instance, managed exit and same-profile restart.

No production/contract/dependency change, paid call, credential access, inference,
index build or cross-chat message. This is an unsigned application-directory
package on the development machine, not clean-machine/install/upgrade or active
Run shutdown acceptance. Full C/G3/G4/G5 and real loop-only activation remain open.

## Round 94: explicit offline model download and atomic installation

C93's Settings / Tools model section now offers an explicit confirmation before
downloading the pinned six-file model. The main-only downloader streams exact
manifest URLs through a memory-only Electron session, strips credentials/cookies,
checks redirects and response bounds, verifies every SHA-256 and publishes by
same-volume rename. Cancel, timeout, changed staging directories and failed
metadata saves join the original stream and only remove owned files. Semantic
search remains disabled and no workspace index is built.

Isolated build and34 tests2.193s/no skip passed. A real local HTTP Electron
fixture covered cancellation/retry/verified install; a production Electron probe
followed the official redirect and checked the pinned 673-byte config. A full
explicit official-source download verified and installed all252139978 bytes in
330986ms before the final transport hardening. Exact final source passed the full
local HTTP fixture12.047s and official small-file probe11.893s. Browser
confirmation/progress/cancel/retry and 1280/640/390 layouts
passed. Evidence:desktop/docs/session-c-offline-model-download.md. No credentials,
paid provider, inference, index build, package rebuild or cross-chat message.
Fake preview: http://127.0.0.1:52155/tests/ui/offline-model-settings.html.

This is provisioning only; use-time `locked_model`, A's bounded index job and
Gateway registration remain separate. Full C/G3/G4/G5 and loop-only production
creation/observation remain active.

Latest user workflow update on 2026-12-07: C fixes simple bugs directly. Complex
bugs go into bug-list-b-c.md without direct messages to the bugfix chat. The
earlier all-fixes delegation rule after Round76 is superseded. Already assigned
C-BUG-002/003 keep their current writer until handoff, avoiding concurrent edits.
This workflow update does not mark the overall C goal complete.

## Round 93: persisted local model selection and settings

C92 is connected to production main/preload and Settings / Tools through five
fixed document-bound IPC channels. Native directory/weight selection, progress,
cancel, explicit reverify and Forget use only the main-held path. A single encrypted
atomic metadata record survives restart as unverified; no startup model scan occurs.
File readiness, disabled semantic search and disconnected index remain separate.

Isolated full desktop build/eight bundles/model manifest and final24 tests0.648s
passed. New browser5.534s and existing settings/provider browsers passed, including
narrow layouts; screenshots inspected. Actual production main/preload plus real
252MB model and two-process safeStorage restart passed7.557s. Real native picker
Cancel also passed. Earlier debugger startup and hidden-owner cancellation failures
are retained in desktop/docs/session-c-offline-model-settings.md.

C-BUG-005 records Electron's non-settling native dialog after owner destruction.
Production now retains the visible parent/modal and joins actual OS Cancel; it
does not promise automatic dismissal. This platform improvement remains open.
No download/inference/index job, backend capability or installed package changed.
All test commands ended; no independent review or cross-chat messages. Preview:
http://127.0.0.1:52154/tests/ui/offline-model-settings.html (fake, no file access).
Full C/G3/G4/G5 and actual loop-only production delivery remain active.

## Round 92: main-owned local embedding model verification

Implemented T's published local-model selection prerequisite with exact six-file
manifest generation, bounded hashing and a main-owned original selection task.
Directory/weight-file input is accepted only from a trusted caller; links,
hardlinks, missing/changed files and digest/size mismatches are refused. Native
document invalidation, cancellation, timeout and close cannot publish a late
replacement. Cancel/close retain the original task until it finishes; failure
keeps the previous selection. There is no download, inference or workspace scan.

Isolated main/preload build/eight contract bundles/model manifest passed.
Final13 tests0.382s/no skip passed, including same-size mutation after hashing
and late document invalidation. The real existing252139978-byte/six-file model
passed both directory/weight inputs and the backend's actual locked_model check
in2.048s. No model data was modified, no native picker window or inference was
tested, and no network/credential/paid request occurred. Full evidence and
limitations:desktop/docs/session-c-offline-model-selection.md.

This is main infrastructure, not execution authorization. Runtime use still
requires original backend locks and profile validation. Persistence, IPC/UI,
explicit download/atomic installation and backend index-job composition remain
next. C91 is773d27f; overall C/G3/G4/G5 and loop-only production delivery remain
active. No cross-chat message or new distribution was needed.

## Round 91: consume published loop-only accounting documents

A74 cc47307 and A75 ce7b744 now have an independent desktop schema bundle,
readonly document types and pure codec. Logical steps and actual attempts stay
separate; fractional seconds, original usage/reservations and quality are
preserved. Strict counter spelling, exact event/payload Run identity, byte
limits, immutable output and local-only errors are checked. The old v2 event
reader is unchanged. No route, capability, IPC, UI or append API is invented.

Isolated main/preload compilation and eight bundle checks passed. The eight new
tests plus existing frozen/generation/profile tests passed:44 tests10.590s,
no skips. More than200 document variants were compared against the published
Python codecs. Initial generator path correction and JavaScript's stricter
lossy-number policy are recorded in desktop/docs/session-c-accounting-codec.md.
No long runtime matrix, credential access, model request, packaging or routine
cross-chat message. C90 is45ec072; its fake interactive preview remains available.

Actual loop-only creation/observation and finalization remain unpublished.
Send and normal installed activation await those interfaces; no hidden budgets
or inferred public capability. Full C/G3/G4/G5 remains active.

## Round 90: mount selected-model configuration in the conversation

C87's configuration owner now lives in Workbench and is mounted in the shared
composer's compact model panel. Streaming/DeepSeek thinking persist as strict
visible options; original main inspection/CAS and unknown receipt resolution
are reused. Session/navigation/selection/capability changes invalidate old
publication without discarding committed history. No secret, probe, prepare,
Run request, hidden budget or new confirmation modal is introduced.

Isolated full desktop build and65 tests4.832s/no skip passed. Final new browser
9.709s, existing control composition and both settings/provider browser flows
passed; final renderer types and desktop/mobile/dark inspection passed. Two
test-harness failures, the translation fix and actual backend error-code
alignment are recorded in desktop/docs/session-c-model-configuration-ui.md.

This is optional nonsecret configuration, not a new pre-Send confirmation step.
Single Send will consume the same owner when loop-only creation is published.
A74's accounting document still has no negotiated public producer; new-mode
creation/observation/finalization and installed delivery remain outstanding.
No cross-chat message or independent subagent review; full C/G3/G4/G5 active.

## Round 89: integrate provider settings and the single conversation input

Integrated the released frontend/provider work: explicit provider metadata and
encrypted references survive settings parsing/restart, twelve presets support
bounded protocol probes, and the conversation retains one input with its original
unknown-request semantics. Questions/approvals stay above it. Global chat pages,
settings navigation and diagnostic disclosure are included in the same handoff.

The isolated complete desktop build and142 tests passed (88 in2.671s;54 in3.663s,
no skips). Nine browser flows and an actual two-process Electron integration
passed, using only a local fake provider/key. Quota failure preserves the old
credential; restart restores the exact reference; deletion removes its file.
Desktop/mobile/light/dark screenshots were inspected. Test selector failures,
missing Chromium launches and a concurrent Vite timeout are retained in
desktop/docs/session-c-provider-workbench-integration.md.

Independent index/source excluded superseded native-dialog work and other chats'
backend edits. No installed rebuild or new generation capability is claimed.
Current configuration presets are not equivalent to production SDK support.
Real loop-only creation/observation and C87 model selection mounting remain next;
A73 is internal dispatch, not public Send. Full C/G3/G4/G5 remains active.

## Round 88: retained Send history and authoritative task observation

The conversation now exposes C86's exact main-held attempts in a bounded,
session-specific list. Explicit resolve uses the original handle; missing prepare
replies remain unverified without replacement actions. Original identity,
confirmation and creation receipt cannot change. Historical task selection uses
run.observe rather than displaying the queued receipt as current state, and
switching sessions clears the selection. Capability loss retains visible facts.

Isolated main build/seven bundle checks/renderer types and57 tests3.626s/no skip
passed. Actual history browser9.549s and the prior workbench-controls regression
passed. Desktop/mobile/dark screenshots and overflow checks passed. Initial
created_at unknown type diagnostics were fixed with local validation; one browser
launch omitted the Python path and passed after correction. These outcomes and
the preserved shared frontend scope are in desktop/docs/session-c-send-history.md.

No Provider request, secret read, public capability or package change occurred.
C87 is39f9604. Real loop-only creation/observation, model selection delivery and
installed acceptance remain open; current internal A71/B adapter releases do not
enable Send. Full C/G3/G4/G5 remains active. No cross-chat message was needed.

## Round 87: selected model configuration and exact current-head CAS

The renderer configuration owner maps explicit settings family/model/options and
the original vault/environment reference to main's bounded inspect-profile IPC.
Main derives a stable provider-config/model identity, validates the target and
queries the authenticated current head. Original matching mappings are reused;
changes register against that exact version. Unknown mutations keep their
original key/body across settings changes/restart and resolve without rePOST.
No Run request, hidden budget, credential access or model probe enters this path.

Isolated main build/seven bundle checks/renderer types passed. Final73 cases
passed4.112s/no skip, including nine new controller/main cases and the existing
actual profile HTTP suite. Initial Node strip-only loader error (27 other tests
passed1.559s) was corrected using an explicit error property; subsequent44 IPC
tests passed3.613s before final additions. Evidence is in
desktop/docs/session-c-model-configuration.md. No paid calls or cross-chat messages.

C86 is399d923. Shared SessionComposer still needs this owner and the actual
loop-only creation/observation wire, which remains unpublished at A70. All12
Provider presets remain intact; unsupported runtime protocols are explicitly
refused rather than inferred from brand/URL. Normal startup/distribution stay
unchanged. Full C/G3/G4/G5 remains active.

## Round 86: persistent original Send attempts and resolution-only restart

Main now persists a bounded encrypted attempt record before prepare, then the
validated original intent and exact confirmation ID before credential access.
Restart restores only original observations and secretless resolve, never a
broker or Send/revoke authority. Lost prepare replies retain a visible null-status
handle and refuse invented resolution. Known creation receipts must remain exact.
The shared file helper preserves C85's encrypted bounded atomic profile storage.

Isolated build/seven contract bundles/renderer types passed. Selected94 tests
passed4.182s/no skip, and final37 IPC cases passed3.617s after the last narrow
receipt check/write reduction. Two separate hidden Windows Electron processes
exited0, preserving exact handle/intent with one resolve and zero mutation or
credential reads. All tests were fake/offline; no failure in this round. See
desktop/docs/session-c-attempt-persistence.md for exact limits and commands.

C85 isebd9129. Model/settings delivery, published loop-only wire, more actual
Provider APIs and installed lifecycle remain pending. The persistent attempt
format currently reads the stable generation-v1 status only. Startup stays
metadata-only; shared distribution and other owners' edits remain unchanged.
Full C/G3/G4/G5 stays active; no cross-chat messages were needed.

## Round 85: durable main profile history and original restart resolution

Main now persists original non-secret profile requests, handles, exact credential
sources and receipts through bounded encrypted atomic journal writes. Pending
records commit before HTTP; result writes precede binding use. Restart keeps
original request/key/ref and uses the new outer handshake only for secretless
resolve. Unknown revocation cannot revive a prior mapping. First prepare after
restart verifies the full original record through authenticated current get.

Isolated C-only build/seven bundles/renderer types passed;86 selected tests
passed4.042s/no skip. Two separate hidden Windows Electron processes persisted
and reopened real safeStorage data, preserving the original handle with one
resolve, zero mutations and zero key reads. Initial43 tests had2 failures4.444s:
one expected-code mismatch and one real delayed-load selection race. Both were
closed; the final close-classification case passed1.748s after main compilation.
See desktop/docs/session-c-profile-persistence.md for exact evidence and limits.

C84 isba076f2. Run intent/one-shot restart history is still pending, as are real
loop-only creation/observation, settings/main integration, Provider expansion
and installed acceptance. No other owners' files or shared distribution changed;
the fake C84 preview process37076 remains live. Full C/G3/G4/G5 stays active.

## Round 84: conversation questions and approvals above the input

Original HITL forms now appear in a bounded scrolling region directly above the
conversation input. Single-choice questions show a radio option list. Drafts,
original unknown commands, full reference review and independent capabilities
retain their existing models and authority. No Windows dialog is used.

Isolated C-only main build/seven bundles/renderer types passed. Both actual Edge
workbench-controls and shared human-interaction regressions passed. New geometry
assertions cover1365x1000,375x812 and1280x600; desktop/mobile/light/dark and
reference screenshots were inspected with no overlap or horizontal overflow.
No failed test; the existing Vite bundle advisory remains. A fake interactive
preview is running on127.0.0.1:58327, process37076; no Provider/tool executes.
Evidence: desktop/docs/session-c-conversation-interactions.md.

C83 is9551c94. Active Send/model selection/persistent main mappings, real
loop-only creation/observation, Provider expansion and installed lifecycle are
still pending. This UI round does not close replacement production acceptance
or C/G3/G4/G5. Shared Provider/UI/runtime changes were preserved and excluded.

## Round 83: bind existing encrypted API keys to single Send

Main now retains an explicit credential source with each original registered
profile. The existing encrypted vault and bounded save/remove IPC are integrated;
the generation reader checks exact protocol/HTTPS target and reads only after
the original Send latch. Duplicate/unknown receipt resolution never rereads or
uploads; forged target, deletion or failed decryption never falls back to env.
Backend credential_ref stays separate from the file reference. No secret enters
generation IPC state, profile/Run metadata or error diagnostics.

Isolated staged-source build/seven contract bundles/renderer types passed. Five
selected suites passed60 cases4.419s/no skip. Actual hidden Windows Electron used
a fake key with real safeStorage, recreated-vault reading and target/deletion
refusals, then exited0 with one decryption. No window or network was opened.
The key file was removed; the private profile remains. Existing synchronous
safeStorage methods emitted deprecation warnings. Exact commands and the extra
nonexistent test argument are recorded in session-c-generation-credentials.md.

No Provider probe/UI/native-pagination candidate or A/B dirty runtime change is
included. Normal startup remains metadata-only. A67's internal readers are not
loop-only creation; UI/main persistence, new wire, additional Provider runtime
support, conversation interactions and installed acceptance remain unfinished.

## Round 82: integrate released receipt and fixture-exit repairs

C-BUG-004's exact target/revision/decision/value receipt checks and calibrated
fixtures are integrated. C-BUG-002's test-only exit handling is integrated
separately from native pagination. Isolated staged-source full main TypeScript
passed;83 control/IPC/HITL cases passed3.078s/no skip. Actual hidden Electron
failure exited1 with expected marker/no native prompt. Initial fixture Python
path omission caused2 loader failures alongside47 passing cases; corrected
environment rerun is documented, not concealed.

The two bug entries now record source integration complete; production/installed
claims remain separate. See desktop/docs/session-c-repair-integration.md.
No native UI, real credential, paid request or package rebuild. The Send feature
baseline is C81 `0b308ef`; loop-only/vault/Provider/UI/startup duties remain active.

## Round 81: fixed main Send and IPC composition

The user's new Send-to-start requirement supersedes per-Run native prompts.
Broker/Agent.start now use the original intent without a dialog, retain all
identity/readiness/expiry and one-shot upload checks, and support asynchronous
credential reads with post-read revalidation. Ten fixed IPC channels compose
the original authenticated selection and Agent; legacy confirm-run refuses,
duplicate Send keeps its original result and unknown outcomes never reupload.
Main lifecycle/preload wiring is present, but startup remains metadata-only.

Pure generation/profile DTOs moved to shared modules after the initial renderer
check exposed Node dependencies through main codecs. Existing type exports are
preserved. Final isolated staged-source build/seven bundles and renderer types
passed; 114 related tests passed14.527s/no skip. Shared preliminary 49 passed
9.089s. No paid/native UI/installed or package claim. Detailed evidence and
initial failure: desktop/docs/session-c-send-ipc.md.

The new loop-only requirement needs A's real versioned limits/wire; C will not
fill old budgets with hidden example/extreme values. Provider settings already
have12 presets/API Key storage, whereas current generation has two factories.
Vault integration, exact Provider capability selection, conversation Send and
approval layout, trusted startup and installed acceptance remain unfinished.
The B/C bug intake was reconciled with stable B commits and released C fixes;
fixed-but-uncommitted repairs are not called integrated. Full C goal stays active.

## Round 80: bind root identity from the original prepare summary

C79's authenticated Workspace/Session/root context now feeds the existing native
Agent/broker without a precomputed rootIdentity. The original prepare response
owns that identity in its immutable intent summary; same-key replay cannot
replace it. Optional independent main identity still must match. Original
selection/document/connection checks remain before and after preparation.

Final verification used a clean C79 archive plus only C80 changes, excluding the
concurrent presentation repair. Build/seven bundles/TypeScript and45 related
tests passed2.025s/no skip. The real fixed A64 source CLI consumer passed23.153s:
authenticated metadata selection, original prepare identity, one injected Cancel,
zero credential reads/uploads, unused revoke/resolve and original safe exit.
The twenty-second startup gate and outbound-network refusal stayed unchanged.
Final isolated rerun retaining original display assertions passed25.772s. Initial
archive/setup failures and the earlier24.991s run are preserved in
desktop/docs/session-c-prepare-root-binding.md.

The latest user rule is now recorded here and in bug-list-b-c.md: simple bugs
are fixed directly; complex issues are recorded in the shared list without
direct bug-chat messages. Previously assigned native presentation/fixture exit
repairs remain with their current writer. No display repair, frontend/vault,
new schema, installed acceptance, paid call or shared package enters C80.
Main entry/IPC/mapping persistence and full C/G3/G4/G5 duties remain unfinished.

## Round 79: authenticated main workspace/session selection

GenerationWorkspaceSelection resolves renderer-selected IDs through main's
original authenticated Workspace discovery and Session listing. It retains the
actual instance/document/connection, validates both domains and binds only the
observed canonical root. The immutable pre-prepare context has no root identity;
each selection has its own main-generated confirmation scope. Invalid, missing,
archived or foreign-Workspace Sessions refuse without publishing a selection.

Opaque pagination is bounded to 64 pages of 100 items and one five-second
deadline; short pages continue until null. A new selection aborts the original
read; document, connection or instance changes discard late replies. Current
context disappears when its original owner changes. The main lifecycle callback
must invalidate native prompts and the Agent together.

Eight focused cases passed in 3.300s/no skip. Build/seven bundle checks and main
TypeScript passed. Details: desktop/docs/session-c-generation-selection.md.
This component does not yet install IPC or connect C74's prepare-root binding;
that broker file remains owned by the bug chat during its native-presentation
repair. No real secret, Provider request, installed test or package rebuild.
C78 c98d735 and this selection increment remain separate commits. Full C scope
and installed generation/active lifecycle acceptance remain unfinished.

## Round 78: original Windows native confirmation window

NativeGenerationDialog parents C74's prompt to the original main window and
opaque document, permits one active prompt and aborts on main-frame navigation,
renderer/window loss, invalidation or close. Late approval cannot transfer to a
replacement document. Native errors are fixed codes and listeners are removed
after the original promise settles. Entry/IPC activation is still pending.

Build/seven bundle checks and main TypeScript passed. Thirty selected Node cases
passed in 2.007s/no skip. Actual Windows inspection showed workspace/model/seven
budgets and both buttons; Escape returned cancelled with zero credential reads
and zero uploads, then the original Electron process exited and its private
profile was removed. No authorization or Provider request occurred.

Initial top-level-await startup failure was reproduced and repaired by the bug
chat. The next inspection exceeded the 120-second test watchdog, failed its
manual-cancel assertion and exposed a zero failure-exit-code defect; the bug
chat changed the catch path, with real failing-exit verification pending. Actual
Windows also ellipsizes profile/catalog hashes in C74's normal summary. That
production presentation defect remains with the dedicated bug chat; complete
native UI acceptance is not claimed. Details: desktop/docs/session-c-native-dialog.md.

A64 48f163b is now stable, but this round adds no installed control/generation
acceptance or package. A confirmed the next selection boundary: authenticated
Workspace/Session/canonical root before prepare, root_identity only from the
same immutable prepare receipt afterwards. Renderer identity is never accepted.
C62 31b10c5 remains installed and all remaining C/G3/G4/G5 duties stay open.

## Round 77: A64 candidate main consumer review

Read-only review found no new C/main wire blocker for the six fixed A64 control
routes, original headers, full frozen receipts and retained task/passive HTTP
cancellation semantics. C76's separate recovery gate and native-generation retry
boundary remain compatible. Exact candidate hashes and scope are recorded in
desktop/docs/session-c-a64-consumer-review.md; no A candidate was published,
executed or packaged by this round.

The 16KiB HTTP ingress is smaller than C's 64KiB form limit. A source trace and
two bounded synthetic C diagnostics distinguish the actual v2 error envelope
from an initially mismatched desktop envelope: a 16,529-byte guidance receives
definite rejected/PAYLOAD_TOO_LARGE with editable retained draft. No unknown-lock
defect was reproduced. No old matrix, Provider call, credential or installed
test was run. Known A64 failures and B88 remain with the bug chat; await A's
stable hash before positive producer/installed consumption.

## Round 76: independent same-Run recovery capability

A64 confirmed that run.control covers only six same-Run operations. Main now
requires the original backend's separate run.recover declaration for recoverRun,
both before processing and after readiness immediately before dispatch. Missing
authority refuses locally without replacing original unknown key/body history.
The persistent workbench gates recheck and manual recovery independently; six
ordinary controls and the per-Run generation boundary remain unchanged.

Build/seven contract bundle checks and renderer typecheck passed. The selected
93 Node cases passed in 2.800s/no skip, including real authenticated handshake
refusal without any recovery POST. The actual Edge workbench regression passed:
run.control alone cannot submit either recovery entry, an explicit independent
declaration permits the fixture request, and withdrawal disables unknown retry
while retaining original draft/request. Desktop and narrow light/dark screenshots
were inspected. No test failures occurred this round; Vite's existing bundle
size advisory remains non-fatal. Details: desktop/docs/session-c-workbench-controls.md.

Only C's recovery hunks in the shared main/workbench files belong to this round;
concurrent Provider/vault/ModelSelector edits remain outside the commit. A64 is
not yet published, no production recovery capability was added, and B88's
candidate positive test does not close its separately reported unknown window.
No credentials, paid request, installed run or shared package rebuild occurred.

## Round 75: trusted profile and Agent main composition

Consumes A63 `05569c9` / contracts 2.6.0. Adds the thirteen-document strict
profile codec and seven-route bounded HTTP client, original lifecycle caching,
explicit main-only readonly Agent startup mode and ApplicationBackend native
composition factory. NativeDesktopAgent binds exact profile/Provider/env facts,
closes prior brokers on config mutation and preserves original secretless intent
resolution. Unknown config mutations retain their original request and require
explicit receipt resolution, never automatic resend. See
`desktop/docs/session-c-desktop-profiles.md` for APIs, limits and failures.

Build/seven bundle checks passed. Joint selection:113 tests/7.440s/no skip;
final changed composition/lifecycle:12 tests/2.803s/no skip. Actual v2/fd3 source
CLI consumer:22.310s total, original20-second startup gate, one injected cancel
dialog, zero credential reads, unused intent revoke/resolve and safe exit. No
model request or paid call. Source fixture import/resource failures and initial
TypeScript integration errors are recorded rather than omitted.

Electron entry point/IPC/Provider UI and vault are not changed this round.
Main mapping persistence, actual Windows confirmation UI, installed generation
and active shutdown remain unfinished. No shared distribution rebuild; C62
`31b10c5` remains installed. A64 recovery needs its independent run.recover
gate; B85/B86/B87 candidates do not change the A63 production graph.

## Round 74: main consumer of stable native generation

Consumes A60 `be5027e` / contracts 2.5.0 through a generated strict codec,
dedicated lifecycle-bound HTTP client and trusted-main native confirmation
broker. The client requires the exact independent capability and retains a
non-evicting confirm-attempt latch. The broker binds original summary/context,
shows root/model/profile/catalog/sources and seven budgets, then reads only the
trusted exact environment mapping after native approval. Unknown outcomes are
secretless resolve only. Consumed revoke uses the actual current RunSnapshot,
preserves unknown key/body and permits fresh observation only after a definite
version refusal. See `desktop/docs/session-c-native-generation.md` for API,
limits, native composition obligations and initial failure records.

Build and schema checks passed. Final 65 new/related Node tests passed in 6.858s
without skips, including 135 Python/TypeScript codec cases and actual loopback
transport. Native dialog/credential callbacks are injected test doubles, not
Windows layout or installed acceptance. Independent review has no blocking
finding after the version-refusal fix. No renderer IPC, bootstrap capability,
Provider request, real credential, paid call or package rebuild was added.
Other owners' concurrent Provider/vault/UI work remains outside this commit.
A61 active bootstrap and trusted Provider registration remain pending; C62 is
still the installed baseline, and C/G3/G4/G5 delivery is not complete.

## Round 1: native tool facts

The frozen six-tool operations now have native building blocks:

| Operation | Entry point | Required runtime integration |
| --- | --- | --- |
| list_files/read_file/search_text | `tools.readonly.ReadOnlyTools` | Per-invocation path guard and cancellation checkpoint; persist raw facts, publish authorized projections and commit result |
| apply_patch | `tools.patch.PatchPreflight.prepare` plus `WorkspacePort.write_file` | Persist all before-images/plans; commit each journal intent before write and outcome before next file |
| execute_process | `tools.process.ForegroundProcessTool.prepare/execute` | Commit the exact spec reservation, inject control, publish raw output and identity/stop artifacts |
| git_observe | `tools.process.GitObserveTool`, `SupervisedGitRunner` | Commit reservations for the fixed-profile observer commands, preserve output and index fingerprints |

`NativeObservation` is an internal facts type, not a replacement for frozen wire
results. In particular, process facts contain native identity/stop fields; A must
publish the identity and evidence artifacts before constructing the wire result.
Generic ToolRef/catalog/epoch binding remains the responsibility of the existing
executor and the A-owned invocation/reservation mapping. No component fabricates
an authorization, journal, artifact reference, or Run success.

Patch preflight accepts plain single-file unified diffs with exact header paths
and exact hunk positions/content. It rejects ignored parser input, metadata,
binary text, overlapping hunks, mixed line endings and changed before-images.
UTF-8 and BOM-marked UTF-16 preserve their original BOM/encoding/newline style;
new files use UTF-8/LF. It produces immutable before/after bytes and write plans,
does not mutate files, and imposes per-image and aggregate limits. Runtime must
retain these exact plans through approval and journaled writes. Missing parser
support raises `EXECUTION_CAPABILITY_UNAVAILABLE` before mutation.

**Dependency handoff to A:** add pinned `unidiff==0.7.5` to the backend dependency
declaration/lock. This version was installed and exercised in `.venv-contracts`;
shared dependency files are A-owned and were not changed by C. The parser is
loaded lazily so installations without it explicitly reject patch preflight.

Read-only directory traversal is bounded and never follows reparse points.
Listing cursors are signed, instance-bound and tied to the observed inventory;
new instances must restart pagination. Read and list grants are independent.
Text uses strict decoding and raw byte hashes. Directory-wide search currently
fails closed on unreadable or undecodable ordinary files; it cannot silently
claim complete coverage after such failures.

Process results retain the exact spec digest, observed identity, raw bounded
stdout/stderr, exit code and tree/reader drain evidence. Async cancellation drains
the owned worker; unknown evidence stays unknown. Direct executable mode is
available. Shell remains explicitly unavailable on the current Windows backend;
the dormant trusted profile type alone does not enable it. Background, isolated
Linux and remote execution remain unavailable.

Verified round 1: 64 tool tests (40 new), 18 Windows execution tests, 23 workspace
tests and 3 shared execution-contract cases passed without skips. Frozen contract
validation passed all 125 tests, 11 schemas, OpenAPI and two release baselines.
Commands are the same scoped unittest/`contracts.check` entry points documented
in `session-c-g0.md`. Tests used temporary Windows workspaces and supervised
processes; no paid provider requests or real credentials were used.

## Round 2: bounded authenticated desktop transport

`desktop/src/main/backend/httpTransport.ts` now implements the 19 frozen v2
routes with a private trusted loopback binding, bounded HTTP/SSE, cancellation,
explicit error handling and no automatic mutation retry. It requires a complete
contract codec and is not wired to UI/IPC before startup authentication is ready.
See `desktop/docs/session-c-transport.md` for construction, limits and remaining
integration gates. Desktop build passed; 24 new transport cases and 42 existing
transport/probe cases passed (66 total, no skips), including real loopback HTTP.

## Round 3: supervisor crash evidence

Added a real Windows fault-injection test using an explicit descendant readiness
event and retained process kernel handles. Abrupt supervisor exit (no Python
cleanup) closes the Job and stops the launch process, any venv interpreter child
and the descendant. The full execution suite passes 19 cases without skips.
This proves the local Job lifetime property, not A's persisted restart reconcile
or desktop safe-exit transaction. See `tests/execution/README.md`.

## Rounds 4-5: formal domain contracts and desktop codec

C tool/execution schemas now live only in `contracts/schemas/tools-v2/`, with
independent codecs, positive/negative fixtures and cross-object binding checks.
The old embedded harness schema was removed. Runtime schema validation explicitly
uses the formal tool resource. All 12 execution/workspace fact types round-trip,
preserving bytes and uint64 platform identities without JavaScript rounding.
Provider exposure resolution verifies every immutable schema artifact and profile,
then requires B's trusted lossless projection verifier. It does not enable generic
tools in frozen model v2. Tool tests: 79 passed; execution tests: 28 passed, no skips.
Shared release publication remains A-owned and pending.

Desktop `FrozenV2BackendContractCodec` validates all 19 frozen HTTP operations and
27 event variants with offline AJV, strict JSON and Python-equivalent semantic
checks. Generated schemas are checked for freshness on build. Full desktop build
and 86 tests passed, including 406 cross-language cases and 39 semantic
counterexamples. See `desktop/docs/session-c-codec.md`. UI/IPC wiring remains gated
on startup authentication, resource ownership and snapshot/subscription control.

## Remaining delivery gates

- C0-C3: real Windows adapters and actual ProcessJournal/Gateway/HumanWait
  substitution are verified. Fixed-build G3/T24 repetitions, integrated recovery,
  remaining six-tool production assembly and trusted shell remain open.
  Validation evidence now traverses A's stable approved-process ledger in both
  execution factories; current applicability and machine acceptance remain open.
- C4: installed observation, bounded content/paging, restricted IPC and persistent
  workspace/session discovery/creation are verified. Trusted provider management
  and production Run creation/control await published backend capabilities.
- C5: question/approval/control/recovery components are verified on formal
  contracts; actual command workflows, detailed Diff/log/validation body bindings
  and server evidence validation still require their production interfaces.
- C6a: installed idle/queued managed shutdown and original-child crash handling
  are verified. Active/paused/waiting Run drainage remains a joint runtime gate.
- C6b/C7: unpacked Windows distribution and relocated launch checks are verified.
  Internal backup export now preserves actual validation evidence across both
  execution factories. Clean installation, restore/upgrade/failure recovery,
  integrated Electron workflows and fixed-build G3/T14/T20/T24 remain open.
- C8/C9: new versioned native definitions and independent enhancement gates;
  background resources require A ledger/B graph, indexing requires B7, Linux
  isolation requires its environment, signing requires release identity.

Every completed round records its checks and is committed using explicit C-owned
paths only; concurrent A/B files and staging are preserved.

## Round 6: single-Run observation owner

`desktop/src/main/backend/runStore.ts` owns one consistent bounded snapshot and
one HTTP/SSE loop per fixed Run/Session/Workspace selection. Multiple observers
share the loop; final unsubscribe, close and selection replacement abort it.
Late snapshots and obsolete stream callbacks cannot overwrite a new mount.
Snapshot ownership is checked after complete frozen codec validation.

Text deltas require matching source facts, Run/message versions and Unicode
offsets. All 26 other events refresh the authoritative atomic snapshot because
event payloads do not include every related projection field. Sequence gaps and
410 also refresh; an observed event establishes the minimum acceptable snapshot
sequence/version. Unknown protocol events refresh once then block for capability
review. EOF/network loss retain the last confirmed Run facts and independently
mark the view stale; retry is bounded and never replays a command.

`npm run build:desktop` passed. The five desktop Node suites passed 113 tests,
including 27 new store/stream-open cases, real loopback HTTP/SSE integration,
ownership, source mismatch, cursor expiry, reconnect exhaustion and teardown.
No product backend, IPC, window lifecycle or end-to-end acceptance is claimed.
See `desktop/docs/session-c-store.md` for construction and remaining integration.

## Round 7: restricted observation IPC

`RunObservationBroker` shares a store for the current renderer's fixed selection.
The main/preload bridge exposes only `observeRun` and its disposer; there is no
URL/header/token/path proxy or command dispatch. Main checks the current window,
main frame and renderer origin on registration, acknowledgements and delivery.
Navigation, renderer loss and window close dispose all observations.

At most eight observers share one stream. Each has one unacknowledged IPC update
and one coalesced latest state. Wrong/late acknowledgements cannot release a new
delivery. A 15-second timeout sends one failure then releases the observation.
No verified K7 binding exists in main yet, so the actual app explicitly reports
BACKEND_UNAVAILABLE; local drafts remain local and business cancellation is not
implied by closing a subscription.

Desktop build and 126 Node tests passed (13 new IPC/broker/preload cases).
`tests/run-observation.electron.mjs` also passed on actual Electron 45.6.1 with
Playwright 1.66.0-alpha-2026-11-18: sandbox preload loads, Node integration stays
off, missing binding is explicit, an auxiliary same-origin window is rejected,
and reload preserves the boundary. The test runs with a temporary user profile,
closes all owned processes and captures `output/playwright/run-observation-electron.png`.
Initial automation failures (Windows trailing path, auxiliary preload path and
incorrect test selector) were corrected; they were not counted as passes.

Separately, `fc9840d` preserves ArtifactRef typing through its defensive copy,
unblocking A's mypy integration. Focused mypy and all 79 tool tests passed.

## Round 8: desktop lifecycle and projection consumer

The main-only lifecycle codec/handshake/client consume A's independent
`desktop-v1` resource. Generated contract freshness is now checked on desktop
build. The bounded startup pipe uses a fresh secret, original-child verification,
one frame plus EOF and domain-separated HMAC. Listening/compatibility is separate
from actual readiness. Readiness is bound to the instance and health revision;
shutdown retains its request ID across unknown outcomes and requires every drain
fact and matching evidence before reporting safe exit.

K6 reads accept only a fixed Run/artifact/hash/page request and validate immutable
identity and Unicode offsets. No raw artifact, URL or local path route is added.
Lifecycle HTTP is bounded, authenticated, nonredirecting and deadline-controlled.

Electron compilation and 18 lifecycle tests passed, including Python/TypeScript
parity, Python HMAC production, a real owned Python child with private standard
pipes, and loopback HTTP. A confirmed `python -m devflow --desktop --data-dir
<trusted-app-dir>` with stdin/stdout single-frame/EOF and stderr-only logs; the
actual server entry and HTTP error mapping remain in implementation. These
components do not establish product readiness, managed exit or packaged launch.

## Round 9: bounded control command owner

`controlBroker.ts` and shared individual command signatures cover pause, continue,
guidance, answer, cancel, approval, recovery and retry. Full frozen validation,
selected-resource checks and original conflict versions precede dispatch.
Protocol compatibility is checked for ordinary controls; execution admission
does not replace the server's control decision. Cancellation can reach the known
authenticated runtime during storage/reconcile faults, even with a stale snapshot.
Identical pending submissions share a request; explicit retry after an
unknown outcome retains the exact key/body. Four concurrent requests and 64
retained command outcomes bound memory and outstanding work.

Receipts, rejection, not-sent and unknown results are separate from authoritative
Run state. The component requests snapshot refresh after each dispatch and never
rewrites lifecycle or silently sends a new intent. Input and reply ownership,
selection/version changes during readiness, bounded history and preservation of
earlier uncertainty all have counterexamples. Electron compilation and 21 scoped
tests passed initially. The admission correction adds two counterexamples;
TypeScript compilation and all 23 control tests now pass. Real IPC controls and UI remain pending K7 main ownership; see
`desktop/docs/session-c-controls.md`.

## Round 10: execution numeric parity

Commit `5ebf86c` closes A's consumer finding: ExecutionSpec and nested execution /
workspace facts reject bool and float values in integer fields before hashing or
dispatch. Fractional timeout_seconds remains valid. All 30 execution contract and
real Windows regression tests passed, including execution of a decoded spec.

## Round 11: desktop protocol error and numeric parity

The lifecycle consumer now uses A's final candidate HTTP success/media/error
status mapping and Error schema. Only a validated status/code pair is exposed;
unknown statuses, mismatches and diagnostic fields fail closed. Bounded reads,
no-store and cancellation apply equally to success and error bodies.

Desktop JSON rejects decimal/exponent spellings for integer fields before JS
numeric coercion can erase the distinction, matching A's exact-int codec. The
frozen-v2 decoder keeps its existing numeric semantics. Build:electron and all
20 lifecycle tests passed, with 28 Python/JS lexical cases and every published
HTTP error mapping. Actual A CLI integration remains pending.

## Round 12: bounded nullable tool schemas

A's real read-only Gateway found that list_files continuation cursors are strings
while final-page cursors are null. SchemaCatalog now accepts exactly one base
type plus null, preserving string/array limits and closed-object constraints.
Multi-type unions, oneOf, references and unbounded nullable branches still fail.
No tools-v2 public schema or digest change is needed: SchemaRef already references
the immutable JSON Schema artifact. Failed outputs still require their declared
schema; this change does not invent an error variant.

All 82 tools tests pass, including both real Windows pages through SchemaCatalog;
focused validation mypy and B's four projection tests pass. An initial named-module
exposure invocation failed on its test-only import layout; the standard discovery
run above includes all exposure cases successfully.

## Round 13: production composition strict types

A's real bootstrap and read-only Gateway exposed 69 strict mypy errors in C's
Win32 execution/workspace and ToolExecutor imports. Four C modules now declare
OS handle, binary stream, context-manager and typed result boundaries without
ignore directives or weakening mypy configuration. Win32 pipe handle values are
checked before conversion into owning file descriptors.

Both the four-module check and the complete bootstrap mypy entry pass. The
execution (30), workspace (23), tools (79 at the agent checkpoint) and shared
ExecutionBackend (3) suites pass without skips; the later nullable tools run
passes all 82. B separately corrected its checkpoint imports.

## Round 14: restricted control IPC

Eight concrete main/preload control methods now delegate to the bounded command
owner with current window/frame/origin validation. Renderer replacement aborts
only the old transport and keeps immutable command history for explicit retries;
it does not infer Run cancellation. The shared observation owner supplies the
same immutable snapshot and refresh operation. Main remains unbound until the
actual backend advertises implemented control capabilities.

Desktop build, 15 control IPC, 15 observation/preload and 23 command tests pass.
Actual Electron verifies all eight methods, unbound/foreign-window rejection,
reload and sandbox/context isolation; the temporary profile/process are cleaned.
See desktop/docs/session-c-control-ipc.md. Workbench Run controls still await the
real service routes.

## Round 15: owned backend process launch

The main-only OwnedBackend fixes Python/packaged command arguments and retains
the original child and pipes. A bounded isolated identity probe rejects Python
venv redirectors before generating a startup token. Launch/cleanup deadlines,
bounded stderr counters, removable observers and root-exit evidence are explicit.
No established-backend kill method is exposed. A root exit retires the lifecycle
client while allowing in-flight evidence to drain within its original deadline;
root exit itself remains unverified runtime safety.

Electron build, 14 real-Python launcher tests and 21 lifecycle tests pass. The
launcher tests use a controlled temporary module; actual A entry consumption,
managed application close and packaged installation remain separate gates.

## Round 16: actual packaged backend consumer

The C launch/HTTP client now has an executable integration check against A's real
CLI, migrations, dual stores and lifecycle server. A temporary installed project
wheel plus hash-locked agent dependencies supplies the real fixed-command target,
without a module/path shim. The check passes handshake/EOF, actual readiness,
missing-projection authorization, duplicate-instance refusal, safe shutdown,
restart and unsupported run.control negotiation. All owned children and temporary
files were cleaned. The first offline attempt lacked cached binary wheels; an
explicit download run fetched hash-locked dependencies and passed.

See desktop/docs/session-c-bootstrap-consumer.md for wheel/lock hashes and the
working-snapshot limitation. This establishes the current lifecycle consumer,
not business API availability or full active-execution drain/desktop acceptance.

## Round 17: fixed runtime layout and owner-loss evidence

stage-backend assembles the real CPython/runtime wheel into a fixed ignored
layout; ApplicationBackend validates installation, coalesces readiness and holds
one stable shutdown intent through bounded waits and explicit retries. Actual
SQLite write-lock injection blocks safe exit; releasing the lock then explicitly
retrying yields complete evidence and normal child exit. The relocated interpreter
works with user-site and bytecode writes disabled. Desktop build, 35 lifecycle/
launcher tests, 20 codec tests and the actual installed-backend check pass.

The separate owner-watch prototype proves Node's fourth pipe maps to Windows CRT
fd3 and emits EOF on parent-end close. Forced Node/Electron parent exit instead
terminates the child before its EOF handler in this environment, consistent with
libuv's kill-on-close Job. A retained creation-time-checked process HANDLE proves
that exit; it is not safe-exit evidence. libuv can tolerate Job assignment failure,
so C/A agreed to add an independent verified owner pipe in desktop-v2. A owns the
new schema/CLI/EOF stop path; C will consume it before enabling default main launch.
Frozen v1 remains unchanged. See desktop/docs/session-c-install-layout.md and
desktop/docs/session-c-owner-watch.md for exact builds and remaining gates.

## Round 18: typed question and approval UI

C5 now has a bounded workspace-owned draft/request model and React question and
approval views consuming frozen v2/question-v1 facts. Required values are never
defaulted; all supported field types and the UTF-8 answer bound are checked.
Questions, explicit skip and approval bind their original identity/revision/version.
Unknown outcomes preserve the exact key/body through explicit retry and panel
remount; new interaction versions do not retarget old requests. Accepted receipts
do not mutate Run facts or continue a paused task. Recovery/stale/unavailable
states block new submissions, and reference-mode arguments cannot be approved
before complete verified content is available.

The desktop build and 70 focused codec/model/IPC tests pass. Actual Edge validates
the complete form flow and approval gates, escaped values, English/Chinese,
desktop/mobile and dark theme; screenshots were inspected. The first browser
attempt lacked bundled Chromium, so the installed Edge channel was used. A
concurrent type-only contracts/api.py change was reviewed and its generated
fingerprint updated; Python/TypeScript parity remains passing. Main's production
Run binding, authenticated approval content and real HITL workflow remain open.
See desktop/docs/session-c-human-interaction.md.

## Round 19: owner-watch v2 consumer

C now consumes A's independent desktop-v2 handshake with the fixed inherited
fourth pipe, owner capability/evidence and v2 HMAC domain. All desktop-v1 HTTP
contracts remain unchanged. ApplicationBackend requires v2; explicit legacy
launcher negotiation stays for compatibility checks without automatic fallback.
The launcher retains the original owner pipe throughout backend lifetime and
retires new requests if it is lost, while allowing bounded in-flight evidence.

Five new protocol tests and 35 legacy tests pass. The rebuilt actual installed
runtime passes v2 readiness, SQLite failure/same-intent shutdown retry, owner EOF
and forbidden payload, durable stop attempts and same-data restarts. Real Node
and Electron parent crashes signal an independently retained identity-checked
backend process HANDLE. Root exit remains unverified runtime safety. This is
idle owner-loss evidence; active graph/tool termination and full desktop close
remain separate gates. See desktop/docs/session-c-owner-v2.md for commands,
exact build hashes and the working-tree build limitation.

## Round 20: main startup and managed application close

The actual Electron main launches the trusted installed owner-v2 backend and
provides restricted read-only lifecycle IPC. Native close/quit requests coalesce;
incomplete drainage requires explicit retry with the original intent. Only a
safe DTO plus normal original-child exit permits normal closure. Separately
verified original-root crash requires explicit acknowledgement, preserves its
unverified safety fact and does not settle business claims.

Build and 25 focused tests pass. Actual Electron validates startup/status,
return-before-cancellation, SQLite-lock blocked quit, bounded waiting, successful
retry after releasing the lock, restart and crash acknowledgement. Narrow and
desktop screenshots are inspected. See desktop/docs/session-c-main-lifecycle.md.
Run observation/control, active execution drainage and installer/upgrade gates
remain open; no unavailable capability is inferred from lifecycle readiness.

## Round 21: restricted projection IPC and bounded text pages

Main/preload now consume K6 projection.read through the verified backend owner.
The sole fixed request accepts Run/artifact/hash/offset/limit; bounded concurrency,
schema/binding checks, renderer lifetime cancellation and sanitized failures
protect delivery. The React view retains one Unicode code-point page and exposes
previous/next/reload. Reference approvals display plain text but keep approval
disabled pending A's complete trusted display producer.

Build and 59 focused tests pass. Actual Electron reads real installed registered
content and rejects raw/foreign/hash/path requests, including a page-boundary
astral character. Actual Edge checks paging, escaped content and narrow/desktop
layouts. See desktop/docs/session-c-projection-content.md. C execution codec return
types were separately narrowed in d7724ed (10 tests and strict mypy). The unidiff
stub consumer now rejects missing/invalid positions before writes; 24 combined
patch/codec tests and strict mypy pass without skips or ignores.

## Round 22: real Windows application directory

Pinned Electron Packager now builds a production-dependency-only ASAR plus the
private backend runtime. The builder checks lock/interpreter/archive hashes,
rejects linked runtime inputs, retains earlier packages and emits a complete
payload manifest. Actual packaged Electron passed relocated Chinese/space paths,
fresh profile, environment isolation, renderer assets, single instance, managed
exit and same-profile restart. All 6,796 payload files were rehashed by the test.

See desktop/docs/session-c-windows-package.md for artifact hashes, commands and
limits. The output is unsigned and unpacked; installer/upgrade/clean-machine and
active Run termination gates remain open. A published run.observe in b8337a7
after this runtime was staged; consuming that capability is the next C round.

## Round 23: installed Run observation

Main now binds the read-only observation broker only after owned-backend readiness
and negotiated run.observe. The real installed Electron consumer found A's HTTP
prefix mismatch; A corrected routing to frozen /api/v2. Actual snapshots/SSE,
Unicode durable-message refresh, foreign Workspace rejection, renderer reload,
queued lifecycle cancellation and terminal result after restart now pass. Missing
Runs retain frozen 404 and all control commands remain unavailable.

The desktop build, 61 store/IPC/SSE cases, installed lifecycle and real Electron
boundary checks pass. See desktop/docs/session-c-observation.md for exact runtime
hashes and test-only fixture scope. Product Run discovery/creation/control and
full active execution drainage remain open. The older distributed package was
not silently replaced by this installed test runtime.

## Round 24: read-only Run facts view

The typed Run projection and RunFactsPanel now display budget consumed/reserved
counters and measurement quality, original message provenance, explicit formal
result identity, tool status, change summaries and independent validation facts.
Stale snapshots, unloaded references and additional pages stay visibly incomplete.
The component preserves existing themes/i18n and supports keyboard tabs, wrapped
identifiers and bounded message bodies.

Build and 59 codec/store/HITL regressions pass; actual Edge validates frozen
fixtures at desktop/mobile sizes and in English/Chinese/dark theme. Inspected
screenshots contain no overflow or overlap. See desktop/docs/session-c-run-facts.md.
Product discovery, complete pagination, detailed Diff and command workflow remain
separate open items; this view is not connected to fabricated business data.

## Round 25: bounded collection pages

Main/preload now provide a fixed readRunPage capability for the currently observed
Run's messages/tools/changes/validation. Main owns cursor advancement, validates
original Run/Session/Workspace/version/event sequence and rejects stale/duplicate
page intents. Session messages are filtered to the selected Run and followed by
an authoritative revision check. Navigation aborts old reads; two-operation and
one-per-collection bounds preserve transport capacity. React retains one page and
resets it on snapshot/tab changes.

Build and 54 focused regressions pass. Real installed Electron covers >50 messages,
cursor-injection/replay rejection and the formal result on a later page after
restart. Electron foreign-window and Edge next/first/theme/narrow checks pass.
See desktop/docs/session-c-run-pages.md. Product discovery and actual command/HITL
flows remain unpublished; reference approval awaits A's complete display producer.

## Round 26: complete trusted approval review

C now consumes A's committed approval-display-v1 schema/semantic codec and
trusted producer (19c3482, release 2.2.0). Main derives the reference from the
fresh selected approval, reads every bounded K6 page, checks byte length/SHA-256,
validates the complete tree and binds original arguments hash/policy identity.
Navigation and approval changes invalidate the proof. New reference approve
commands require the exact main-owned proof at dispatch; unknown original-command
retries retain their immutable idempotency key/body.

The React view preserves empty containers, numeric array order, every value and
whole-value redaction markers, with 100-item pages and escaped paths/text. Build
and 96 focused tests pass, including actual A producer/SQLite/artifact/K6 pages
consumed by C. Real Edge validates failure/reload, remount, unavailable-control
gates and desktop/mobile/dark layouts; real Electron validates preload isolation,
foreign-window rejection and reload. See desktop/docs/session-c-approval-review.md.
Main still leaves control unbound because run.control is unpublished. Workbench
discovery/creation, production approval policy assembly, Diff, active shutdown
and installer/upgrade gates remain open; earlier packages are unchanged.

## Round 27: input history and exact ledger paging

The read-only facts view now includes guidance and submitted/skipped answers,
received/applied/not_applied outcomes, original source metadata and backend
not-applied reasons. Main owns input sequence advancement and checks exact next
sequence, original Run/counters and an authoritative snapshot revision before
publishing each page. Renderer-provided cursors and duplicate advancement are
rejected; initial task text stays in message history.

Build and 57 focused tests pass. Actual Edge verifies escaped content, false/zero/
empty values, source details and inspected desktop/mobile layouts. Real installed
Electron reads 55 persisted inputs over two pages, reloads, and verifies all input
identities/text/hashes plus backend not-applied reasons after managed close and
same-profile restart. Test fixture writes do not prove public input reception or
graph application. See desktop/docs/session-c-input-history.md. The installed
runtime/distribution are unchanged and run.control remains unpublished.

## Round 28: referenced message bodies

Message references now open a bounded plain-text reader on demand through the
existing K6 capability. The model binds the original Run/artifact/digest and
complete character count, adopting authenticated byte size only when the Message
DTO omits it. Cross-page size/total/rule changes fail and clear displayed text.
Approval references retain their required byte-size checks and independent
complete-verification gate.

Build and 41 focused regressions pass. Actual Edge verifies two Unicode pages,
lazy mount, escaped markup, failure/reload and inspected desktop/mobile layouts.
Actual installed Electron observes a real registered referenced Message, reads
both pages through preload/K6, verifies original digest/length, rejects raw/
foreign/hash/path substitution and reloads. See desktop/docs/session-c-message-content.md.
No new business mutation, capability or distribution rebuild is introduced.

## Round 29: foreground process consumer types

A's real foreground-process assembly exposed five strict type errors in C's
Git and process helpers. Git command arguments now explicitly use a variable
length string tuple. The process result branch explicitly excludes an absent
observation before inspecting stop/exit facts; unverified facts still return
unknown. No type ignore or change to execution admission was added.

`python -m mypy backend/src/devflow/runtime/processes.py` passes. The repository
unittest command for tests.tools.test_process and tests.workspace.test_git_observer
passes all 23 actual Windows tests without skips, including cancellation, unknown
stop, forged identities, both Diff modes and preservation of dirty files/index.
An initial pytest command could not run because pytest is not installed; the
existing unittest runner is the verified command. This round does not publish
run.control or imply completion of A's foreground-process assembly.

## Round 30: ordinary controls and guidance view

RunActionsPanel/RunActionsModel implement pause, continue, cancel, retry-as-new-Run,
recovery recheck and guidance using the frozen control bridge. Unknown requests
retain original keys/bodies across remounts and block replacement; accepted
requests await a fresh receipt revision before clearing drafts. Guidance has
Unicode and UTF-8-envelope bounds. Cancellation preserves the stale/blocked
emergency path and does not use execution admission as its client gate.

Build, 54 focused model/control/IPC tests and real Edge checks pass. The browser
validates frozen bodies/receipts and inspected desktop/mobile/dark layouts.
See desktop/docs/session-c-run-actions.md. No production run.control binding or
local-to-server Run substitution is added. Recovery adjudication, product
discovery/creation, detailed Diff, active shutdown and installer/upgrade remain
open. Round 29's foreground-process type fix was committed as b30c4e0.

## Round 31: recovery assessment and termination intent

RunRecoveryPanel now supports frozen resolve_call and finish_failed requests.
Recheck/assessment/termination share one retained recovery entry, preventing
replacement of an uncertain request. Started/unknown calls can be selected from
the original snapshot or later bound tools pages; revision changes require
explicit reselection. Human judgments and manual evidence IDs never become
machine verification or local status transitions.

Build, 79 focused tests and real Edge checks pass without skips. Inspected
desktop/mobile/dark screenshots have no overflow. See
desktop/docs/session-c-run-recovery.md for bounds, parity and exact verification.
A confirmed no public evidence discovery, detailed Diff/body or upgrade endpoint
exists yet. Production run.control remains unpublished/unbound, and actual
server evidence disposition/active shutdown remains an integration gate.
Round 30 was committed as dc61d37.

## Round 32: runtime execution-backend substitution

The common adapter suite now executes the same four production ProcessJournal/
Gateway/HumanWait/dual-store assertions with controlled-test and actual Windows
execution factories. It verifies exact consumed approvals/reservations, binding
and identity refusal, stopped/drained/disposed facts, durable result reuse,
unknown reservation/claim retention without replay, and unsupported capabilities.
The test-only factory now explicitly validates its allowlisted profile identity;
the common component test checks unknown-profile refusal for both factories.

A's process prerequisite is committed as 8988396. After that commit the shared
`devflow.check --suite adapter_contracts` runner passes all 23 tests in 46.479s
without skips, and strict mypy passes all six execution/helper/runtime modules.
The earlier actual Windows process Gateway run passes all 12 tests in 73.064s.
See docs/implementation/session-c-execution-runtime.md for exact commands,
original failed test assumptions and evidence limits. The graph is a fixed test
root, not the public production Agent; fixed-build G3 repetitions and the other
joint gates remain open. No production capability or distribution changed.

## Round 33: actual formal-result read-only consumption

The consumer now verifies A's stable real graph/finalizer/dual-store result over
ObservationApi and K6, with offline SDK responses. A completion candidate and a
failed terminal transaction remain running without a result. Only the committed
authoritative snapshot supplies the unique formal result; validation remains
not_run. Repeated finalization and fresh queries preserve message/event/attempt/
artifact counts and identity. Raw, foreign-Run and wrong-hash body reads fail.

Build, 40 focused Node tests and actual Edge checks pass. C's transport/store
consume actual persisted SSE frames through a controlled authenticated HTTP
relay, then refresh the authoritative snapshot. React verifies result/message
tabs, redacted content, remount/reopen and desktop/mobile/dark/i18n layouts; all
three screenshots were inspected. The evidence records initial absent-vs-null,
Vite cold-start and StrictMode test-assumption failures and their corrections.
See desktop/docs/session-c-run-finalization.md. This is component consumption,
not installed Agent/control or fixed-build G3 evidence; no package was rebuilt
with A's in-progress 0023/0024/0025 work. A has confirmed the validation producer
interface is still pending, so C does not add a public schema or infer passed.

## Round 34: lossless numeric question answers

The question model no longer silently rounds numeric text or underflows it to
zero. It uses the already pinned lossless-json safe-number validator before
conversion, preserving invalid drafts and refusing dispatch. Equivalent decimal/
exponent spellings remain accepted and still pass the original bounded schema.
Build, 55 focused model/control/IPC tests and the complete Edge HITL regression
pass without skips. The browser checks invalid-field feedback, zero calls before
correction, original-request retry, approval proofs and inspected desktop/mobile
layouts. See desktop/docs/session-c-human-interaction.md. Round 33 was committed
as 06f54ab. A's production node facade is stable as b324a73 but is not activated
in bootstrap; no distribution, public control or machine-validation claim changes.

## Round 35: shared execution retirement

The C-owned common runtime assertions consume A's original-owner stop/drain/
retirement boundary 4d2918a with both controlled and actual Windows factories.
They verify stopped-gate admission, original ownership versus durable reuse,
unknown refusal, retained collection across timeout/cancelled drain waiters, and
unstarted-environment cleanup failure plus concurrent/repeated retry. Late
collection preserves physical success while refusing adoption. Neither local
retirement nor a not_started call changes the Run terminal state or claim.

All 12 shared runtime tests pass in 74.406s without skips; git diff --check
passes. See docs/implementation/session-c-execution-runtime.md. Round 34 is
committed as 7d4fc30. A's internal cancellation service is now stable as 43bbe37,
but bootstrap/public run.control remains unbound. No distribution was rebuilt;
G3, actual desktop active shutdown, validation producer and A7 remain open.

## Round 36: actual cancelled-result projection

A's stable internal cancellation service now supplies the existing C read-only
formal-result consumer through real ObservationApi/K6 facts. Intent acceptance
and terminal transaction rollback remain cancelling without a formal result;
committed cancellation supplies the unique result and unapplied-guidance fact,
preserving validation=not_run. Replaying the original request/settlement and
opening fresh queries preserves all authoritative identities and counts.

Success/cancellation share the same codec, authenticated HTTP/SSE relay, store,
body and browser assertions. Build and all six Node tests pass in 53.688s without
skips. Actual Edge cancellation checks and three inspected desktop/mobile/dark
screenshots pass. See desktop/docs/session-c-run-finalization.md for commands
and limits. Round 35 is d83d2c1. Production run.control, installed active shutdown,
recovery evidence, validation and upgrade remain integration gates.
The original success browser scenario also passed and its three screenshots
were inspected again. All browser/server processes exited; no production files
or installed distribution were changed in this round.

## Round 37: stable rollback fault injection

The success/cancellation consumer producers now inject terminal transaction
failure at the real formal Message write, verifying the staged terminal status
and Message before failure, then the absent Message and unchanged snapshot after
rollback. This prevents A's shared terminal-writer extraction from silently
moving the fault outside the consumer's old private _event hook.

All six Node consumer cases pass in 63.262s without skips; diff checks pass.
No production or browser code changed. Round 36 is 7888492. Actual failed-result
consumption awaits A's stable RunFailureService; public controls, validation,
active desktop shutdown and the remaining integration gates are unchanged.

## Round 38: actual capacity-failure projection

The common formal-result consumer now includes A's stable 682018e internal
failure service. The actual capacity-bound root refuses before credential/model/
tool I/O. Recovering and terminal rollback remain nonterminal; only the committed
failed snapshot carries the formal result. A fault after the actual 0026 proof
write verifies atomic rollback with Message/status/input disposition, while the
original unknown graph segment remains unchanged. Replays preserve all original
facts and checkpoint writes; validation remains not_run with no cancel timestamp.

Nine shared success/cancellation/failure Node cases pass in 62.632s without
skips. Actual Edge failure consumption passes result/message/input views,
K6/refusal, remount/fresh queries and desktop/mobile/dark/i18n; three screenshots
were inspected. See desktop/docs/session-c-run-finalization.md. Round 37 is
f1ede97. No production capability, schema, renderer behavior or distribution
changed, and public controls/lifecycle/G3/validation/upgrade remain separate gates.

## Round 39: trusted backend-root process observation

A's next zero-dispatch takeover increment now has a separate internal plain
BackendProcessIdentity/Probe and read-only Windows implementation. Capture is
current-process only; A supplies previously registered identities for inspection.
Same-HANDLE signaling, exact missing-PID error 87 and real PID reuse are separate
root-exit bases. Permission/scope/other OS failures stay unknown. Bounded retained
handles support original identity across exit; close cannot stop a process.

All 44 execution component tests pass in 4.640s without skips; both production
modules pass strict mypy. The bounded diagnostic observed actual capture-based
absence and PID reuse after 36 CPython roots in 5.234s, with the replacement root
still alive. See docs/implementation/session-c-backend-process.md for official
guarantees, adapter deductions, actual evidence and A's remaining registration/
zero-dispatch/CAS obligations. Round 38 is 3548826. No public schema/capability or
distribution changed; root exit is not tool-tree, pipe or graph retirement.

## Round 40: bounded validation observations

C now provides internal immutable input/environment facts, an explicit stdlib
unittest machine-report runner/parser and a single-call collector bound to the
original authorized process. Recursive/exact input selection includes untracked
files and explicit exclusions; observed changes/unknowns survive restored hashes.
Environment facts hash actual selected installation files and preserve flags/
path/site/venv/configuration, with separate actual child captures. Two canonical
report frames bind a fresh nonce/path, call, exact original argv, runner and
interpreter bytes, process identity and before/after environment. Unknown process
stop prevents report reads; invalid bounded report bytes remain restricted facts.

Independent review found and fixed metadata changes between reads and incomplete
initial-manifest validation. Exact stdlib boolean flags and cross-capture A-B-A
history are covered. The collector cannot emit passed or register business facts.
A remains responsible for trusted producer registration, required scopes, source/
policy, rerun relations and applicability. No dependencies, public schemas,
capabilities or distribution changed. Evidence and signatures are in
docs/implementation/session-c-validation-facts.md. Round 39 is 74ca5dd.

Final combined verification passed all 43 tests in 46.412s without skips,
including nine actual Windows Job cases. Strict mypy passed all seven new
production modules; focused staged whitespace checks passed. Test-owned children
and command sessions exited. A's trusted ledger/producer integration remains
pending; these observations do not establish machine passed or complete G3.

## Round 41: active budget through both execution factories

C's shared runtime execution assertions now consume A's f5e078f unified activity
owner with actual persisted approval and the same controlled monotonic boundary
for both factories. Exactly reaching the limit after reservation refuses physical
claim, disposes the prepared environment once and retains the original reservation
without process facts. Completion followed by exhaustion preserves original
success, identity, raw bytes and stopped/drained facts, while refusing adoption.
Replay changes no result/artifact/event/interval/budget facts, and both paths
retain the claim and nonterminal Run.

The four new assertions passed in 27.478s; all twelve prior assertions passed in
75.593s, without skips or initial failures. Focused diff checks passed and all
test-owned processes exited. See docs/implementation/session-c-execution-runtime.md.
Only C test/evidence paths changed; periodic budget supervision, formal failure,
public control, active desktop shutdown and G3 remain separate integration work.
Round 40 is committed as dbc08c7 and handed to A/B for trusted validation-ledger
consumption. No public schema/capability or distribution changed.

## Round 42: supervised exhaustion and unknown process retirement

The common controlled/Windows runtime assertions now consume A's stable bc6b24b
RunSupervisor. Original collection held after physical completion prevents claim
release or a formal result, while automatic exhaustion and passive-wait cancellation
leave cleanup owned. The same clock charges the tail from 60 to 64 seconds. Only
original collection/drain permits one failed/not_run result; physical success is
retained with adoption refused, and receipt/tool replay creates no new facts.

Unknown disposal in both factories blocks automatic settlement and explicit drain;
later backend.close cannot rewrite unknown into verified runtime retirement.
Both unknown cases passed initially. Two delayed-collection assertions were fixed
to decode versioned wire facts before comparing with the original dataclass, then
passed in 16.644s. All four new cases pass without skips; diff checks pass and all
owned tasks/processes exited. See docs/implementation/session-c-execution-runtime.md.
Round 41 is f255ab8. No production/schema/distribution change or public capability;
installed active shutdown, validation ledger and fixed-build G3 remain open.

## Round 43: approved validation through both execution factories

The shared runtime validation suite consumes A's stable d52ca0a ProcessJournal/
ValidationJournal integration with the existing real approval fixture. Both
factories assert the exact authorized argv/nonce and persisted precapture before
physical start, registered restricted document closure, unchanged nonterminal
Run/claim facts and durable replay without any repeated execution or collection.
Only Windows generates a real report; simulated exit zero preserves REPORT_MISSING
and no counts. Both records remain inconclusive and the Run remains not_run.

Unknown disposal prevents report reads despite separately retained physical
success and stopped-tree/writer facts. Later backend.close does not upgrade the
ledger. A fault after actual validation and process row inserts rolls back both;
a new owner cannot settle. The original owner retries its exact retained evidence,
even after test bytes change, with process start, collector finish, manifest and
environment sampling all forbidden. Replay preserves the full durable snapshot.

All six tests passed in 62.634 seconds without skips. The initial run reached the
new assertions but failed because the test treated a projection-only validation
status as a database column; it now reads RunService.get. No production change
was needed. Round 42 is 03355df. Evidence and command are in
session-c-execution-runtime.md. Public validation/control, installed lifecycle,
fixed-build G3 and upgrade remain separate gates; all command sessions exited.

## Round 44: exact execution facts at the foreground boundary

A direct reproduction found boolean exit_code/active_processes accepted as zero,
producing succeeded from invalid adapter facts. ForegroundProcessTool now uses
the released execution codec before adopting capabilities, identity, observation
or output. The backend identity is fixed at construction; invalid start identity
cleanup uses only the original reservation. Invalid/foreign stop facts cannot
replace a valid observation, and bounded output is checked before encoding.

Five controlled boundary cases cover type/binding/output counterexamples. An
additional actual Windows test verifies original-reservation cleanup after a
bad start identity, including stopped Job tree and drained writers. All 20 tool/
Git tests passed in 5.792s, and all 26 shared runtime execution/validation tests
passed in 210.086s, without skips. Nonincremental strict mypy and focused diff
checks passed; all command sessions and test-owned processes exited.

Evidence: session-c-process-boundary.md. Round 43 is c762dc0. No schema or capability
changed. Preserve A's in-progress lifecycle-gate changes; production desktop
control/lifecycle, validation applicability, fixed-build G3 and upgrade remain open.

## Round 45: retained parent handles for file access and scans

Two native counterexamples against the pre-fix implementation confirmed that
held directory handles plus full-path child opens could redirect a creation or
read. WindowsWorkspace now opens children relative to the original parent,
verifies actual names, and enumerates bounded native directory pages. Metadata
comes from the original handle through os.fstat; closed scan views reject reuse.
All read/search, manifest/environment sampling and Git metadata scans consume the
new operations, retaining access guards, limits and sticky uncertainty.

66 component cases passed in 9.753s; 29 validation-collector/patch integration
cases passed in a command that also exposed one mistyped test module. The correct
read-only Gateway suite then passed seven cases in 36.534s. Two final approved
validation/rollback cases passed in 17.953s. No skips; all six production modules
passed strict mypy, diff checks passed and all test-owned sessions exited.

See session-c-workspace-handles.md for reproduction, commands and catalog handoff.
Round 44 is 89e3268. A must publish new immutable native catalog versions before
upgrading existing definitions whose implementation sources changed. No current
catalog/schema, public capability or distribution was changed. Preserve A's
concurrent lifecycle gate work; the full C delivery gates remain open.

## Round 46: native catalog upgrade impact and historical reads

At A's request, C reviewed the exact native version/register boundaries without
editing production files. Round 45 changes native.list_files/read_file/search_text
version 4 and native.apply_patch version 2 implementation digests; round 44 changes
native.execute_process version 1. Git observation has no persisted native catalog
yet. The process handler key is hardcoded v1, and its declared source list does not
cover workspace or validation collectors; these are explicit publication handoffs.

Real temporary catalog installations used Git resource bytes from b1dcade,
89e3268 and 8b67ed5. All three same-version reinstall attempts were rejected;
all five old ToolRefs still resolved through fresh registries. Definitions,
reference links, availability and audit rows remained identical, while three
catalog artifacts had already been committed before the conflicts. Old query/
durable-result read paths do not require installation, but new execution must
match the original exact binding. This does not establish old-owner recovery.

All 28 existing catalog/metadata regressions, including the approved Windows patch
integration, passed in 50.826s without skips. Exact hashes, code references and
experiment limits are in session-c-catalog-upgrade.md. A received the findings and
owns new immutable versions; no schema/public capability/distribution was changed.
All command sessions exited. A7 capture/upgrade, public creation/control, installed
active shutdown, validation applicability and the fixed-build G3 gates remain open.

## Round 47: original validation workers across maintenance holds

The shared controlled/Windows validation suite now consumes 5ff792a lifecycle
ingress with the original activity/supervisor and actual approved graph owners.
After physical completion and disposal, a live postprocess collector still blocks
tool quiescence and supervisor suspension. Cancelling a passive waiter retains
the worker and owner. Only original completion permits ordered ingress/watcher/
three-store holds; full business, checkpoint and artifact contents stay static,
then actual watcher resume accounts elapsed time before returning. Unknown
disposal refuses both before and after backend.close, without rewriting facts.

All four new cases passed in 40.025s on their first run, without skips. Scoped
diff checks passed; all owned tasks/processes/command sessions exited. The same
assertions run against both factories; only Windows provides a real test report.
No production implementation, public capability, catalog or distribution changed.
Evidence: session-c-execution-runtime.md, Round 47. This is internal T16/T24
composition evidence; full capture/export, installed active shutdown, current
validation applicability, upgrade and fixed-build G3 remain separate gates.

## Round 48: exact facts at the Git observation boundary

A direct temporary-runner reproduction returned a successful status observation
with a boolean exit code and truthy nonboolean stop flags. GitObserver now checks
the declared result type, exact verified stop flags, bounded integer exit code,
immutable byte output and exact truncated flag before accepting runner facts.
Malformed results refuse immediately using existing errors, before another
command can run. This does not replace original runner admission/Job ownership.

All 26 Git/Windows process tests passed in 11.772s without skips. New regressions
cover 45 malformed-fact subcases across version/HEAD/status, plus a dictionary
result. The production module passed nonincremental strict mypy; scoped diff
checks passed and all command sessions exited. Evidence and exact commands:
session-c-git-boundary.md. Round 47 is 79076a0.

No public capability, schema, catalog or distribution changed. Git still needs
its first persisted native catalog/admission binding; this source is not part
of A's pending read @5 / patch @3 / process @2 publication. Preserve A's capture
and catalog work. Public control, installed lifecycle, validation applicability,
full backup/upgrade and fixed-build G3 remain separate unfinished C gates.

## Round 49: actual capture over both validation execution factories

The existing four lifecycle cases now call A's stable e7e8864 RuntimeCapture,
with B's 1aba49c original saver binding and A's 34c801f process @2 catalog. An
original postprocess worker blocks entry; after collection the actual capture
holds full business/checkpoint/artifact contents across passive-wait cancellation.
Writes and ingress remain blocked until the retained callback completes its real
checkpoint copy. The copy matches original rows and passes quick_check; watcher
resume accounts elapsed time. Unknown disposal refuses even after backend.close.

All four common controlled/Windows cases passed in 37.617s without skips. Initial
test-only errors were an unclosed sqlite3 copy connection and expecting the local
busy code for persistent unknown history. Both are corrected, temporary leftovers
were removed, and all command sessions exited. Scoped diff checks passed. No
production code changed. Evidence: session-c-execution-runtime.md, Round 49.
Round 48 is 2bad61e. A continues actual export/manifest/private stage/publication;
public control, installed lifecycle, applicability, full backup/upgrade and fixed
build G3/G4 remain open. No capability or distribution was enabled by this round.

## Round 50: historical Run read compatibility after catalog publication

New desktop consumer tests run the actual b1dcade read @4 sources in a separate
temporary interpreter, generating real read/list/search calls, artifacts and
events. After that owner exits, the current runtime installs 34c801f read @5.
Original Run/configuration/call/observation/event/budget/claim/artifact rows and
all original artifact hashes remain identical. Old durable results resolve with
native execution forbidden; new bindings refuse old ToolRefs, while new tools
remain disabled and old definitions retain their availability.

Current ObservationApi/desktop codec/HTTP/SSE/RunStore consume the unchanged old
snapshot with its original tool versions and cursor. Two tests passed in 13.815s
without skips; Electron compilation/contract freshness checks passed. An initial
test-only dict/object configuration access was corrected. All temporary sources,
data, interpreters and server/subscription handles were cleaned. Scoped diff
checks passed; no production file or public capability changed. Evidence:
session-c-catalog-upgrade.md, Round 50. Round 49 is 6ac3d04.

This closes a historical read-only consumption evidence gap, not installed
upgrade/recovery or the full remaining C scope. A's exporter/private stage and
the public/installed/validation/fixed-build gates remain unfinished dependencies.

## Round 51: original validation evidence through actual backup export

The shared controlled/Windows validation suite now consumes A's stable cb20b7f
BackupExporter with B's be1179c bounded checkpoint backup. Destination failure on
the registered validation-result blob preserves original health/owners/facts.
Retry with process start and collector finish forbidden publishes one package;
independent verification checks every validation document's bytes/hash/size,
restricted classification/Run owner, copied business facts and all checkpoint
rows. Failed pending stages remain, original replay is unchanged, and validation
stays inconclusive with Run running/not_run. Actual collector-busy and unknown
disposal windows refuse export before any copied database/manifest/publication.

Six shared cases passed together in 61.747s without skips. A's final handoff then
added owner-cancellation joining and copied/live registry comparison. C reviewed
those changes, checked committed source hashes, and reran the two export cases
plus A's owner-cancellation regression: three passed in 28.647s without skips.
The other four refusal cases never reach the changed materialization path.
The first native rename error 5 and subsequent fixes/results are retained in
session-c-backup-export.md. All test-owned resources and command sessions exited;
scoped diff checks passed. Round 50 is 42984d3.

Only C's consumer test and evidence changed. No public capability, schema or
distribution was enabled. Restore/upgrade, installed active shutdown, actual
desktop discovery/create/control, validation applicability, detailed views and
fixed-build G3/G4 remain separate unfinished gates under the original C scope.

## Round 52: native directory selection retained in main

The desktop now retains the actual native directory selection in main with an
opaque ID, five-minute monotonic expiry, bigint directory identity and single-use
consumption. Navigation/renderer loss/close and modal cancellation revoke it;
late native results cannot authorize another document. A successful replacement
revokes the old selection, while cancelled pickers retain its original deadline.
Preload exposes only fixed selection/cancellation methods. The local UI and its
stored history remain unchanged; actual registration awaits A's stable API.

Desktop build/contracts and the final renderer type check passed. All 29 focused
Node tests passed in 4.205s without skips. Actual Electron directory-boundary and
existing observation/control regression checks passed; the screenshot was
inspected without overlap. An initial test-only missing async was corrected
before app launch. All test-owned resources and commands exited; diff checks
passed. See desktop/docs/session-c-workspace-directory.md for trust limitations,
commands and A's non-idempotent POST consumption rules. Round 51 is edf18e2.

This provides C4's native selection prerequisite. A's candidate workbench-v1 was
reviewed read-only; no unpublished capability or creation route is bound. The
full remaining desktop/runtime/install/G3/G4 and gated extension scope persists.

## Round 53: persistent workspace and session desktop consumption

The desktop consumes A48 e7a497d workbench-v1 through its original authenticated
main transport. Four fixed, bounded IPC methods discover/create workspace and
session metadata; main alone consumes the opaque directory selection and checks
returned identity. Process-local request fingerprints suppress duplicate POSTs,
including after renderer replacement, without asserting server idempotency.
Unknown receipts remain explicit and never trigger retry or same-title adoption.

The persistent workbench is the capability-selected default. Old local history
and settings remain independently accessible; new session drafts have a separate
bounded store. One-page explicit navigation handles cursor expiry/stale replies.
An existing current_run selects the original observation/facts surface; new
sessions have no invented Run and task creation remains disabled.

Desktop build, TypeScript and contract freshness checks passed. All 84 scoped
Node cases passed together in 4.843s/no skip. Browser interaction checks passed
with inspected desktop/375px screenshots. The final actual Electron consumer
uses an immutable 998764d git archive, relocated interpreter and installed wheel:
native selection to HTTP registration, duplicate/forged/foreign-window refusal,
distinct same-title sessions, pagination, shutdown/restart, original IDs, expired
cursors, saved drafts and unchanged local history all passed. ApplicationBackend
contention/shutdown retry checks passed against the same isolated installation.
The first cold startup timeout and test fixture/identity corrections are retained
in desktop/docs/session-c-workbench.md with exact hashes and commands. All test
resources/commands exited and scoped whitespace checks passed. Round 52: d7e1f38.

No shared runtime or Windows distribution was rebuilt. No provider generation
authorization or Run creation/control was enabled. Installed active shutdown,
remaining detailed views, validation applicability, restore/upgrade and fixed-
distribution G3/G4 remain open under the full original C scope.

## Round 54: persistent workbench consumes existing Run history

The selected Workspace/Session/Run now gates the facts-panel state in render,
preventing a previous selection from appearing before the observation cleanup.
A new installed Electron consumer uses the actual workbench UI and the original
main/preload/HTTP/SSE/page/projection owners. Test-only internal RunService setup
creates two queued Runs, an empty Session and a later Run in the first Session.
Registered Unicode projection content and 55 additional messages exercise real
paging without model requests, graph dispatch or public creation/control.

The immutable 998764d runtime passes all nine checks across three launches:
current_run discovery, selection switching, a delayed original HTTP page after
switching, code-point projection paging, escaped text, empty-session drafts,
queued-owner shutdown/terminal rediscovery, formal result beyond page one and
new-current-Run isolation from old history. The initial debug-context dynamic
import failure and its test-only correction are retained in
desktop/docs/session-c-workbench.md with the exact final wheel digest.

All 37 focused Node cases pass in 1.535s without skips. Build, TypeScript and
contract freshness checks pass; the actual desktop screenshot was inspected.
Test-owned resources and command sessions exited, and scoped diff checks pass.
Round 53 is 71322ee. The shared installation/distribution remains unchanged.
A49 437b180 profiles and A50 de06033 checkpoint preflight are stable, with B63
e5974e4 stopped-boundary facts available to A's pending production driver.
These internal interfaces do not grant model generation or open desktop Run
creation/control. Active installed shutdown, detailed views, validation,
restore/upgrade and fixed-distribution G3/G4 remain unfinished C dependencies.

## Round 55: installed checkpoint rejection preserves original stores

The existing immutable install harness now accepts --checkpoint-preflight.
Actual Electron startup consumes A50 de06033 and B61 through the installed wheel.
Three actual SQLite fixtures cover foreign closed WAL, surviving committed WAL
and a hot rollback journal. All refuse before readiness with original child exit
1, no capabilities, no business/artifact initialization and unavailable workbench
IPC. Main/sidecar bytes, identity and modification times stay unchanged before,
during and after the attempt. Both actual leases are available after child exit.

An installed-saver schema existing only in committed WAL then passes startup,
normal shutdown and restart, preserving exact schema and empty counts. Nine
recorded checks across five actual desktop launches pass. The first attempt's
async wait predicate read initial state prematurely; an explicit bounded status
poll corrected this test-only defect. The 20s production startup gate is unchanged.
Contract freshness, Node syntax and scoped whitespace checks pass; the screenshot
was inspected and all test resources/commands exited. Evidence and precise hashes:
desktop/docs/session-c-checkpoint-preflight.md. Round 54 is b0a3d74.

Only C tests/evidence changed. No shared installation, production API or model
authorization was enabled. This proves installed refusal and compatible empty
startup, not active recovery, restore/upgrade or G3/G4. The screenshot exposed
the old default sample-history fallback on fresh failed startup; C will inspect
that initialization separately while A's retained production driver progresses.

## Round 56: honest empty local history and original-storage preservation

Fresh local profiles no longer load example workspaces/chats or unconditional
splash artifacts. Settings can persist with zero workspaces; the first chat
requires the existing native selection flow. Account/footer/composer tolerate
the absent workspace, and actual valid legacy records remain unchanged. The
local view explicitly remains local history rather than backend Run evidence.

Malformed or unreadable initial storage blocks all writes to its original key
for the mounted session, including debounce, pagehide and unmount. The warning
is retained in local history, persistent workbench and settings; memory-only
settings saves say so. No destructive recovery, migration or public API changed.

Build, TypeScript and contract freshness passed, as did the new empty-history
and existing persistent-workbench production-build browser consumers. All three
updated legacy browser scripts passed with zero page errors across desktop and
narrow viewports. Immutable de06033 checkpoint preflight passed all nine checks
across five launches, now also checking absence of invented history at failure.
Actual installed ApplicationBackend and workbench consumers passed all nine and
13 checks, including explicit first local directory/draft creation and backend
registration/session discovery/restart. Screenshots were inspected and all test
resources/commands exited. Scope, exact wheel/build digests and initial test or
runner failures are retained in desktop/docs/session-c-local-history.md.

Round 55 is 9e690c0. No shared runtime/distribution replacement or paid request
occurred. A51's retained original RunDriver remains in progress; B64 82f9b78 and
B65 3a848e3 add stable tests/evidence only. Remaining native registration, public
Run/trusted provider integration, detailed views, installed active shutdown,
validation applicability, restore/upgrade and fixed-build G3/G4 remain open.

## Round 57: bounded artifact metadata and projection consumer

The existing frozen v2 ArtifactPage and desktop projection reader now have a
desktop consumer. A confirmed artifacts.read as an independent capability;
current bootstrap does not publish it. Main requires the actual capability and
original ready/alive observation transport. The existing page IPC owns cursors,
requests/accepts at most 50 entries, rechecks original Run ownership/revision and
observation instance, shares concurrency/deadline limits and rejects raw/foreign/
duplicate/malformed metadata. Navigation and revoked capability drop late pages.

The task-records tab retains one page and lazily opens one bounded escaped text
preview. Its hash/size/projection-rule binding comes from the validated metadata.
Sources remain IDs; ToolSummary/ValidationRecord result_ref never grants a read.
No new schema, backend producer, generic IPC or actual public capability appears.

Build/TypeScript/contracts pass; final 51 focused Node tests pass in 4.325s without
skips, including actual authenticated loopback HTTP. New artifact and existing
Run-facts browser consumers pass desktop/mobile/translated/stale/delayed-response
checks. Immutable de06033 installed ApplicationBackend/Electron workbench tests
pass with explicit absence/refusal of artifacts.read, plus existing discovery,
creation, paging and restart behavior. Screenshots were inspected and all test
resources exited. Exact hashes, test cleanup/Vite failures and evidence boundaries
are in desktop/docs/session-c-artifacts.md. Round 56 is cdfeacb.

Positive artifact publication awaits A's actual producer. Current validation uses
the separately reserved validation.read for a later consumer; detailed Diff,
original Run-driver assembly, installed active shutdown, restore/upgrade and all
remaining C/G3/G4/G5 scope stay open. B66 2918cb3 is internal continuation proof.

## Round 58: current applicability remains independent of historical validation

The unchanged frozen CurrentValidation contract now has a desktop consumer under
the independent validation.read capability. Main retains the original cursor,
requests/accepts at most 50 records, validates the frozen DTO and rechecks the
original Run identity/revision/observer before returning one response page.
Capability, navigation, source errors and concurrent read limits retain the
existing ownership boundaries. Current bootstrap still does not publish it.

The new tab displays historical Run validation separately from the current
response's status, as_of, fingerprints, reasons and records. A confirmed that
cross-page observation times are not guaranteed equal. Each page fully replaces
the last; loading/failure/stale/revocation removes the prior current conclusion.
No result_ref becomes a display grant, and historical run.validation_status is
never overwritten. No public schema or producer was added.

Build/TypeScript/contracts pass. All 49 selected Node cases pass in 3.273s without
skips, including nine new validation cases and actual authenticated HTTP. New
current-validation plus existing Run-facts and artifact browser consumers pass;
desktop/375px/light/dark screenshots were inspected. Immutable de06033 installed
ApplicationBackend and Electron workbench pass, now verifying validation.read
absence and IPC refusal alongside creation, paging and shutdown/restart. Test
resources exited. Exact hashes, corrected test assertions and remaining scope
are recorded in desktop/docs/session-c-current-validation.md. Round 57 is f3da45a.

Positive producer/handshake integration remains pending for both artifacts and
current validation. A51's retained driver is still in progress. No shared runtime
or distribution was replaced and no paid request occurred. Full C/G3/G4/G5 scope
remains active.

## Round 59: original Run controls in the persistent workbench

The persistent workbench composes the existing frozen human-interaction,
Run-action and recovery components. Root-lived models preserve drafts and
original pending/unknown request bodies and keys across session/workspace/local
history navigation. Observation errors mark retained state stale; reconcile
retains the original known observation for emergency cancellation.

Main binds controls once only from the actual trusted run.control handshake,
original backend/transport and selected Run. Availability is rechecked before
dispatch and replacing even an identical Run observer invalidates a pending
intent. Real lifecycle readiness binds the original instance; reference approval
requires exact ApprovalReviewIpc.verified proof. No public capability/schema or
generation/profile/credential/createRun authority was added.

Build, TypeScript and contract freshness pass; 97 selected Node cases pass in
7.201s without skips. Three new real HMAC/HTTP/IPC binding cases replace only
process launch and verify capability refusal, original reference proof,
readiness identity, storage/reconcile cancel, unknown same-request retry and
root exit. The complete workbench browser consumer passes desktop/mobile/dark,
navigation, delayed response, recovery, stale/revoked and escaped-content checks.

Immutable de06033 installed ApplicationBackend and ordinary workbench pass nine
and thirteen recorded checks; the history consumer passes nine across three
launches. The actual handshake still lacks run.control: transport/readiness/IPC
refuse and selected-Run UI contains no control or approval region. Existing
registration, paging, projections, queued shutdown and restart reads remain valid.
Screenshots were inspected and all test resources/commands exited. Exact digests,
initial fixture/assertion failures and limitations are recorded in
desktop/docs/session-c-workbench-controls.md. Round 58 is 60a5aef.

A51 remains in progress, so positive installed control and active-shutdown
integration await the stable original owner/publication. Artifact/validation
producers, detailed Diff, trusted generation, Run creation, restore/upgrade and
remaining C/G3/G4/G5 scope remain open. No shared distribution was replaced and
no paid request occurred.

## Round 60: renderer reload cannot replace an unknown original command

A concrete probe reproduced two identical guidance HTTP requests with different
keys after rebuilding only the renderer model while retaining main. Main now
binds unresolved commands to Workspace/Session/Run/operation and exact question/
approval target revisions. It refuses a replacement key, returns the original
bounded command through existing IPC, and never automatically sends it. In-flight
commands also reject replacement keys; unrelated cancel remains independent.

Models retain the original key/body, preserve the new unsent draft and show an
explicit original-request notice/retry. Opposite approval decisions and numeric
answers retain their exact original semantics. Known accepted receipts whose
renderer delivery was interrupted remain protected from replacement/eviction;
explicit original confirmation returns the cached receipt without HTTP replay.
Retained content is withheld from stale renderer owners. No public route,
capability, automatic retry or durable command storage was added.

Build/TypeScript/contracts pass. Final 112 combined cases pass in 35.517s/no skip,
including real authenticated HTTP, IPC reset, new renderer models, all eight
operation scopes, original bodies, independent cancellation, draft preservation
and late receipt boundaries. The complete Workbench browser consumer uses a
retained real broker across actual page reload and verifies zero replacement
dispatch, the exact explicit original retry, preserved new text and mobile/dark
layout. Screenshot inspected; all commands/test resources exited. Evidence,
initial fixture/navigation failures and digests: desktop/docs/session-c-command-reload.md.

Round 59 is 8e6d7e9. Its actual immutable installed checks are reused; no equivalent
history chain, shared installation or distribution was rebuilt. A51/public
producer remains pending; B68 dcdd294 is stable internal proof. Retention is
within the surviving main owner, not across full application restart. Remaining
trusted generation, detailed Diff/logs, producer publication, installed active
shutdown, restore/upgrade and C/G3/G4/G5 gates stay open. No paid request occurred.

## Round 61: workbench receipts retain their original delivery owner

A concrete probe reproduced a late accepted Session delivered after renderer
reset and a cached accepted receipt returned after write capability loss. Both
creation routes now retain the original connection and check current authority
for cached lookups. Every waiter independently checks renderer/sender/connection/
closure after completion. Lost delivery returns unknown without entity metadata;
main retains the actual result for an authorized exact original-request lookup,
without sending another POST. Both list routes also recheck their original
connection and read capability before delivering a late page.

New cases first failed against the unchanged C60 build: four top-level tests,
18 reported failures including subtests, 1.415s/no skip. After the minimal IPC
change, all 57 selected tests pass in 2.067s/no skip, including actual authenticated
HTTP with delayed decoded response delivery, old/current renderer waiters,
native directory selection and original creation/paging behavior. Electron
TypeScript and all contract freshness checks pass. Evidence and compiled digest:
desktop/docs/session-c-workbench-delivery.md. All test resources/commands exited.

Round 60 is ddbadc2. No public protocol, capability, UI or shared distribution
changed. Existing installed evidence is reused; no equivalent history matrix
was added. A51 remains pending and A's next planned Artifact producer awaits a
stable fixture/hash before installed positive consumption. All remaining
C/G3/G4/G5 scope stays active; no paid request occurred.

## Round 62: installed registered-artifact consumption

A52 6b10e9b now supplies the actual frozen ArtifactPage producer and bootstrap
artifacts.read. The existing C57 production consumer required no changes. A new
isolated --artifacts installation consumer archives that exact commit and uses
the original RunService, LocalArtifactStore/Registry, HTTP, main/preload and UI.
Its test-only seed registers 51 projections plus raw, unregistered and foreign-
Run negative fixtures; no graph/model request or SQL artifact mutation occurs.

The first full run passed all ten recorded checks across two real Electron
launches: capability, exact metadata, 50+1 pagination, source/list isolation,
hash/size/rule-bound escaped Unicode content, raw/unregistered/foreign/wrong-hash
read refusal, selected-Run isolation, original projection reads after managed
shutdown/restart, and desktop/narrow layout. Build/TypeScript/contracts, script
syntax/Python compilation and scoped diff checks pass. Both screenshots were
inspected and all commands/processes/temporary resources exited or were removed.

Evidence and exact source/wheel/desktop digests are recorded in
desktop/docs/session-c-artifacts.md, Round 62. Round 61 is c9d38b8. Existing
history/late-page matrices were reused, and no shared runtime/distribution was
replaced. A51 6d1d2c0 and B69 3745f51 are stable internal work, not public Run
assembly. validation.read/run.control/generation and detailed Diff/log bindings,
active installed shutdown, restore/upgrade and C/G3/G4/G5 completion remain open.

## Round 63: trusted generation boundary review

At A53's request, C inspected the current main probe/directory/workbench owners,
frozen createRun contract, original RunService receipt/commit path, immutable
profiles, config/resolver and ModelGateway fences. The stable review is
desktop/docs/session-c-generation-boundary.md. It recommends one native-confirmed
immutable creation intent consumed into an exact Run grant with original
config/version/endpoint, source/workspace identity and all seven budget limits.

Important handoff gaps are explicit: main currently has no trusted new-Run
selection or generation grant; configuration_ref alone carries no config version;
budget limits provide no monetary cap; retry into a new Run needs new authority.
The existing createRun receipt can be reused before current profile selection,
but an expired/revoked grant cannot create a missing Run. Full main-restart
reconciliation still needs a durable exact operation association/read contract.
In-flight remote usage and original owner drainage remain separate from revoking
future dispatch. Navigation cannot silently recreate budgets or renew a grant.

This is source/contract review only, with no new implementation, schema, UI,
capability, tests, secret lookup or paid request. A owns the next business grant
and startup/API contract; C will consume its stable publication. Round 62 is
31b10c5. All remaining production and C/G3/G4/G5 requirements stay active.

## Round 64: complete budget-limit display

C5's existing Run overview omitted three frozen limits: attempts per step,
output tokens per attempt and original deadline seconds. It now displays them
from the authoritative budget projection alongside the four cumulative counters
and absolute deadline, with English/Chinese labels. No input, authorization,
accounting, capability or protocol behavior changed.

Full desktop build/TypeScript/contracts and the extended actual Edge task-facts
browser consumer passed on the first run. Exact field values, unknown/reserved
accounting and existing interaction checks passed; desktop English and 375px
Chinese dark screenshots were inspected without overflow or overlap. Evidence
and renderer digest: desktop/docs/session-c-run-facts.md, Round 64. The browser
test and its server exited normally; shared distribution remains unchanged.

A confirmed the user's per-Run native-confirmation default after C63 e4c668d;
its business authorization/API is still pending. B70 0b6c221 provides offline
retained-driver pause/cancel evidence, not public execution. C62 31b10c5 remains
the latest installed end-to-end verification. Remaining C/G3/G4/G5 scope stays
active; this round closes only the visible budget-limit omission.

## Round 65: trace queue snapshot integrity

C0b/T22's optional trace queue had a reproduced check/copy race: mutation after
byte validation could enqueue a restricted_raw projection reference or an event
larger than its configured limit. A real producer thread and deterministic
barriers reproduced both failures. The queue now parses its bounded canonical
bytes, validates the owned snapshot and inserts that same value.

All 27 harness tests passed in 5.341s without skips; strict nonincremental mypy
and scoped diff checks passed. The first type-check attempt used an environment
without mypy; the existing root environment passed without dependency changes.
Full failure/fix evidence: session-c-trace-queue.md. Test workers joined normally.

No frozen schema, native implementation digest source, ToolRef, capability,
business ledger, UI or distribution changed. The queue is a prerequisite for
C9a, not a Langfuse exporter: A6o DTO/committed-event/config/lifecycle publication
is still pending. C64 is d19fcd4, and C62 31b10c5 remains the latest installed
verification. Full C/G3/G4/G5 requirements remain active.

## Round 66: tool telemetry handoff after ownership migration

The updated main/L plans transfer former A6o/B5o/C9a implementation to L; C
continues to own existing ToolTrace/queue/tool files and their semantic review.
session-c-telemetry-handoff.md supplies precise current interfaces, queue limits,
commit-owner boundaries, missing outcome/model/revision fields and egress limits.

An offline actual-queue probe confirms that a valid ToolTrace can contain a
restricted_raw tool.definition_ref while its top-level projection is redacted.
The local validator is therefore not a wholesale remote-payload allowlist. The
same probe confirms an extra model_step_id is rejected with one drop; L needs
its independent DTO adapter without weakening the frozen tool schema. Gateway
source confirms result facts commit before after-hooks, which are not a complete
cross-domain event publisher. No SDK, secret, network, production or schema
change was made. Source/link/diff checks are the relevant verification scope.

C65 b3e4e92 remains the latest tool implementation; C64 d19fcd4 the latest UI
implementation, and C62 31b10c5 the installed baseline. B71 429c018 now supplies
stable internal withdrawal-chain evidence. A's AgentExecutionOwner is still in
progress; public generation/control,
validation/detailed bindings, active installed shutdown and remaining G3/G4/G5
require their actual stable interfaces. The scope transfer does not mark any
telemetry or C completion gate passed.

## Round 67: ordinary controls cannot create a retry Run

The C59 run.control composition still exposed frozen retryRun, which creates
another Run and bypassed the subsequently confirmed per-Run native-confirmation
requirement. A confirmed the correction. A real HMAC/HTTP/ApplicationBackend/IPC
regression reproduced readiness plus retry POST without generation authority.
Main now returns GENERATION_CONFIRMATION_REQUIRED before readiness or dispatch;
the action model disables new-Run retry, allocates no key and cannot replay it.
Unknown commands for the same Run retain their exact original key/body.

Build/TypeScript/generated contracts and 104 selected tests passed in 6.835s,
no skips. After validating the terminal fixture, the five HTTP binding tests
passed again in 5.330s. Complete actions and persistent-workbench Edge consumers
passed, including actual reload, zero retry creation and desktop/narrow/dark
checks. Initial fixture-codec failure, actual pre-fix reproduction, dev-browser
loading failures and an additional preview capture timeout remain documented in
desktop/docs/session-c-generation-boundary.md. The action fixture now uses the
existing build/preview pattern; its complete final Edge run passed in 4.110s.
No timeouts were increased.

No frozen API/schema, trusted grant or capability is introduced. A53 3efa45d is
stable internal owner assembly; A54 persistent intents remain in progress.
Actual generated Run creation/control, active installed shutdown, remaining
validation/Diff bindings and C/G3/G4/G5 requirements remain open. C62 31b10c5 is
still the installed baseline; shared distribution and A/B/L paths are untouched.

## Round 68: platform handoff after tool ownership migration

The user-created T session now owns Registry/schema/Executor, tools/tests,
ToolTrace/Hook/queue and tool-side MCP under tool-session-plan.md. C retains
Windows workspace/execution, fixed Git profiles, their ports/platform tests,
desktop and shared execution consumers. session-c-platform-handoff.md records
the current constructors, exact binding/identity limits, guarded writes, stop
evidence, existing test entry points and immutable catalog publication boundary.

A private real Windows path-consumer probe confirmed that a Path yielded while
directory handles are retained can still follow an attribute-only reparse
redirection; the adapter's original parent-relative inspect rejects it with
PATH_LINK_UNSUPPORTED. Original contents/identity scope were restored and the
fixture cleaned up. This changes the next grep_search integration step: the
requested supervised rg profile needs an agreed bounded byte-input or trusted
snapshot boundary, not only validated path strings. Current ExecutionSpec has
no input-pipe capability. No new execution or tool contract was invented.

Actual backend construction confirmed foreground process_tree/timeout/output/
environment support and explicit refusal of shell/background/isolation/CPU/
memory capabilities. This is capability evidence, not another process suite.
Historical acceptance remains linked rather than rerun. Documentation/API/link
checks passed; no production changes, paid requests, secret reads or packaging.
T-owned files and handoff were read only; no cross-chat message was sent to T.
Full remaining C/platform/desktop/G3/G4/G5 work stays open.

## Round 69: distinguish locked rg inputs and unknown cleanup

T's candidate grep_search added per-file locked_file scopes, which differ from
C68's empty held-directory Path. Two permanent Windows platform tests now prove
the distinction: directory-only redirection remains possible, while a held child
blocks the tested junction mutation (145), writes/deletion and file/ancestor
rename until release. All 20 parent-handle/workspace cases passed in 0.864s,
no skips. These tests refine the handoff without adding a platform API.

An actual pinned rg 15.2.0 process under WindowsExecutionBackend matched the
original BOM/Chinese/CRLF file with fixed candidate flags and an exact test-owned
reservation. Original Job tree/output stop was verified before lock release;
binary digest and fixture cleanup were checked. This is platform evidence only,
not production Gateway/tool publication or a new installed dependency.

A separate actual candidate _run probe with injected unknown ProcessFacts showed
that its ExitStack releases all input locks on EXECUTION_STOP_UNVERIFIED. No child
ran in that fault probe. The shared platform handoff records the exact candidate
digest and requirement for T/A's original owner to retain guards through unknown
and late collection. It also corrects C68's overly broad input-transfer wording:
the old directory-only result does not rule out a fully retained-file design.
No T file was edited and no message was sent to T.

A54 61ad1fa and B72 7d0e4dc are now stable internal increments. A54 has exact
creation-intent/receipt semantics but no public generation/native lifecycle/send
grant, so C does not wire renderer or rebuild distribution from it. Remaining
generation/control/validation, active installed shutdown, rg lifecycle and full
C/G3/G4/G5 responsibilities remain open. Evidence: session-c-platform-handoff.md.

## Round 70: independent PowerShell platform prototype

A explicitly scoped this increment to a standalone C experiment while production
generation authorization remains in progress. The opt-in experiment requires
exact executable/version/SHA256, retains binary and ancestor handles, then uses
the original WindowsExecutionBackend Job lifecycle with a test-only exact-command
admission override. The actual process root is PowerShell. Default production
refusal is tested and no existing source/digest/catalog/schema/capability changed.

Windows PowerShell 5.1.26100.9818 passed the initial 9 cases in 3.139s and final
10 cases in 2.718s/no skip (3.031s with version probe). Tests cover exact/replayed
reservations, wrong digest, pre-resume revocation, failed supervision, quoting/
Unicode, noninteractive refusal, fake environment exclusion, bounded output,
timeout, parent-exited/live-child cancellation and unknown observation refusal.
Original child HANDLE/time and Job/output evidence are retained through cleanup.

The packaged PowerShell 7.7.0 attempt failed before launch because opening the
WindowsApps ancestor directory with required rights/sharing was refused. That
failure and the read-only diagnostic are preserved, with no guard relaxation.
Both observed system binaries have two hard links, so the independent binary
guard explicitly records them while denying all writes/deletes through the held
handle; repository hard-link policy is unchanged. All test resources exited.

Exact commands, hashes, trust limits and pending production/version/approval/
packaging work: session-c-powershell-prototype.md. The prototype's local test
ledger is not A's durable Gateway. T receives only the shared report. Existing
native.execute_process stays direct-only; full C and G3/G4/G5 remain unfinished.

## Round 71: PowerShell native status and encoding prerequisites

T's exact handoff required script/native-child exit semantics beyond C70. Actual
Windows PowerShell probes found that the current minimal environment lacks
PATHEXT: absolute native invocation supplied neither expected stdout nor
LASTEXITCODE while the interpreter returned 0. Fixed PATHEXT=.EXE restores original
native output/status. The independent experiment now tests a separately named,
digest-bound powershell_exe_probe.v1 profile; production minimal.v1/allowlist and
all native catalog sources remain unchanged.

Two added cases also prove terminating/nonterminating errors and a failing native
child followed by successful output: interpreter 0 does not imply all commands
succeeded. Explicit exit LASTEXITCODE is a separate approved test script, never an
injected wrapper. The default encoding probe observed CP936 raw Chinese bytes;
C70's explicit UTF-8 script is not evidence of default UTF-8. Raw facts and machine
validation must remain separate. These findings refine the production handoff.

Final 12-case original-Job experiment passed in 5.359s/no skip, including prior
refusal/supervision/cancellation cases. A preliminary standalone environment
comparison hit temporary-directory cleanup WinError32; subsequent process/empty-
directory checks and cleanup completed. Later probes and final cases used original
Job cleanup and left no test resources. Details are in the PowerShell report.
No production capability, contract, distribution or A/T-owned file changed.
Full C/G3/G4/G5 remains open; stable runtime/tool publication is still required.

## Round 72: consume stable telemetry with shipped CPython

L eb4e6fa is stable. C's new private module-entry consumer extracts its exact
four modules and package initializer from Git, uses the current staged CPython
and actual trusted launch-plan resolver, then verifies default-off and explicit
SDK-absent spawn/close behavior. It replaces only the temporary __main__ with a
guarded probe; it does not claim production bootstrap or installed positive export.

The first complete command passed in 5.202s: CPython 3.12.14 was not frozen,
default configuration created no worker/imported no SDK adapter, explicit enabling
without langfuse/httpx produced one failure and no stderr/network, and the original
worker HANDLE signaled after close(0.5), which took 0.016s. Child inventory was
empty; interpreter/build manifest hashes were unchanged and private files removed.
Source hashes match L's local-evidence report. Node/Python syntax and scoped diff
checks also pass. No optional dependency installed or shared package rebuilt.

Current distribution is normal Python with -m devflow, so the guarded module
layout works for spawn. A future frozen executable, enabled dependency/profile
publication and actual bootstrap/installed telemetry shutdown remain separate
gates. T now owns tool tracing semantics; C's platform handoff and old ownership
wording are clarified in session-c-telemetry-handoff.md Round72. No L/A source was
edited and no message was sent to L. All C/G3/G4/G5 requirements remain active.

## Round 73: stable Grep owner with a live Windows Job

T's stable 2bb5e3c removes the prior consumption blocker. Two new C platform
consumers run its exact rg command under the original Windows backend and hold
original output readers at a test barrier. The first loses process observation;
the second loses the start receipt after actual launch. Both initially fail to
stop, return unknown, and prove the original process HANDLE/Job still alive while
original input locks, disposal and retirement barriers remain enforced.

Late cleanup uses the original identity or original reservation, never another
execution. It stops the real Job and drains its original readers. A collection
barrier proves inputs remain locked even after verified native stop, until the
original bounded output is collected. Repeated cleanup is idempotent; retirement,
backend process disposal and temporary directory removal all complete. Original
unknown facts are unchanged. No production source or distribution was edited.

The initial two-case run failed in 1.397s on a test-only assumption of exactly one
active Job process; the observed count was two. The corrected live assertion
requires the original unsignaled HANDLE/FILETIME and a nonempty Job. Final zero,
drainage and lock assertions are unchanged. Both cases passed in 1.331s/no skip;
syntax and scoped whitespace checks pass. Evidence and exact baseline are in
session-c-platform-handoff.md Round73. T's existing semantic matrix is reused.

A57 a42cba0 remains internal profile-selected LangChain assembly, with no public
native/main grant route or bootstrap active execution. No redundant internal
matrix or rebuild was run. A/T still own actual Grep Gateway/capture/drain and
immutable publication; C's portable dependency, Git scope, production shell,
installed lifecycle and remaining C/G3/G4/G5 requirements are unfinished.
