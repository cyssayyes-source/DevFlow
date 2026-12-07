# C78 Native Generation Dialog

Status: adapter and actual Windows cancellation verified; complete native
presentation acceptance remains open. Source baseline: A64 48f163b, C74/C75
retained main brokers.

## Main Adapter

NativeGenerationDialog accepts a main-owned current window/document callback
and Electron's original dialog service. Its showMessageBox callback fits
ApplicationBackend.createNativeAgent. The document is an opaque object held by
main, never a renderer field. A single adapter bounds prompts across all config
brokers and always attaches the dialog to the original BrowserWindow. There is
no parentless fallback.

Main-frame navigation, renderer disappearance, WebContents destruction, window
close and explicit invalidate/close abort the native dialog using Electron's
AbortSignal support. A late native response cannot transfer approval to another
document or window. Listener cleanup occurs after the original native promise
settles; errors expose fixed codes. C74 still performs the original selection,
expiry, profile and readiness checks before reading the one trusted environment
name. A dialog result is not a generation grant by itself.

Main must keep one adapter for the original window family, rotate its opaque
document on replacement and call invalidate on selection changes, then close on
shutdown/root exit. The broker must also be invalidated so preparation/other
active calls share the same document lifetime. Entry/IPC integration is pending;
this class does not adopt concurrent renderer/vault settings.

## Verification

Build/seven generated bundle checks and main TypeScript passed. The 30 selected
native-dialog, generation-broker and native-agent tests passed in 2.007s without
skips. The five new tests cover original parent/default Cancel, duplicate prompt
refusal, navigation/process/window invalidation, document replacement, subframe
navigation, fixed native errors and full listener cleanup. Original broker
integration proves zero credential reads/uploads after a late approval from a
navigated window. The dialog and owner are injected in these Node tests.

The first real Electron fixture did not create a window or reach the prompt:
its top-level await app.whenReady() blocks ESM initialization before ready.
C identified its exact original process by PID, full command line and private
profile, terminated that test process and verified no Electron child remained.
The wrapper's nonzero-exit assertion failed as expected and removed its private
profile. Per user instruction, the dedicated bug chat received this single test
entry-point repair; C did not change it after reproducing the defect. The bug
chat moved the body into async main and removed top-level await.

The next actual attempt opened the original Windows modal. Inspection exceeded
the fixture's 120-second watchdog; its automatic abort returned not_sent rather
than the expected manual cancelled, so the assertion failed. That failure also
exposed a separate test defect: Electron quit before process.exitCode took
effect, and the wrapper incorrectly exited 0. The dedicated bug chat owns this
exit-status repair and changed catch to set process.exitCode before app.exit(1).
Its Node syntax check passed; a real failing-exit rerun is still pending. The
failed assertion is not counted as a passing case.

A fresh actual attempt was inspected and cancelled with Escape through the
Computer Use skill. The fixture emitted native_cancel_verified with exactly
{outcome: cancelled}, credentialReads=0 and providerUploads=0, then exited 0.
The original parent and Confirm Run modal were visible; all seven budget labels,
workspace, model, Cancel and Authorize Run were visible. No authorization action
was taken. Private test profiles were removed and the Electron process inventory
was empty after exit.

The actual Windows control ellipsized the profile/catalog SHA256 strings even
for this normal small fixture. This contradicts C74's complete-display claim;
the adapter's cancellation evidence does not close that presentation defect.
The bug chat received the exact generationConfirmationOptions boundary, fixture
and observed truncation. Production activation/full UI acceptance must wait for
its fix and C verification. No C production repair was made locally.

## Root Identity Handoff

A confirmed generation.prepare projects canonical_root/root_identity from the
original validated intent.configuration. A frozen Workspace exposes the root
path, not root_identity. The next main selection integration therefore must
fix the authenticated Workspace/Session and canonical path before prepare,
then bind root_identity only from that same immutable authenticated prepare
summary. Main must verify original selection/document/connection and reject
late replies before publishing a confirmable handle. Renderer cannot supply
rootIdentity, main does not reproduce Python WindowsIdentity formatting, and A
rechecks the original root when confirming. No new read schema is necessary.

The current C74/C75 direct broker still expects its caller to hold root identity
before prepare. Changing that production composition is a subsequent feature
round, not delivered by this dialog adapter. The existing source CLI fixture's
test-owned identity observation is not the proposed production selection path.

No actual Provider request, real secret, installed active controls, new schema,
tool policy, shared package or production entry activation is claimed here.
