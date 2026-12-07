# C79 Main Workspace Selection

GenerationWorkspaceSelection resolves only Workspace/Session IDs through main's
original authenticated WorkbenchConnection. Renderer-provided records, roots,
root identities, tokens and endpoints are not inputs. The owner callback binds
the current handshake instance, original connection object and opaque main
document object. Selection starts by invalidating prior confirmation work.

Workspace discovery and frozen Session listing each follow their actual opaque
cursors, including short non-final pages. Each traversal is bounded to 64 pages
of 100 items and a shared five-second deadline. Repeated cursors refuse. Every
response is validated with the existing domain codec. An archived Session or a
Session outside the observed Workspace refuses. The resulting cloned records
and context are immutable, with a new main-generated confirmation scope.

Selection is metadata evidence, not a cross-page database snapshot or a Run
grant. The context contains only workspaceId, sessionId, canonicalRoot and
confirmationScope. It contains no rootIdentity before prepare. The backend
must still verify the original root/configuration/source facts when preparing
and confirming an intent. The authenticated prepare response will supply the
root_identity bound to that immutable intent; the main selection path does not
format a Python WindowsIdentity or accept an identity from renderer.

A new selection aborts the old read. Document/connection/instance changes reject
late responses and make any published context unavailable. Navigation and root
exit must call invalidate through the existing main lifecycle; close additionally
refuses future reads. Main composition should invalidate the retained native
Agent and NativeGenerationDialog in the supplied invalidated callback.

## Verification

Build/seven generated bundle checks and main TypeScript passed. Eight selected
tests passed in 3.300s without skips, covering authenticated source ownership,
immutable root-only context, short-page cursors, archived/foreign/missing
Sessions, malformed records, replacement races, aborts, closed state and work
bounds. These tests use an injected connection. Actual CLI and prepare-root
integration are pending.

No IPC, main entry activation, Provider trust/persistence, credential read,
network Provider request or installed acceptance is delivered by this selection
component alone. C78's separate native full-presentation defect remains owned
by the dedicated bug chat.

## C80 Composition Follow-Up

C80 connects this metadata-only context to the existing NativeDesktopAgent and
NativeGenerationBroker. The original immutable prepare summary now supplies the
root identity without modifying the selected metadata. Actual fixed A64 CLI
selection/prepare/cancel/revoke/resolve/exit passed with zero credential reads.
See session-c-prepare-root-binding.md for the exact scope, failures and final
isolated-build verification. Entry/IPC and installed acceptance remain pending.
