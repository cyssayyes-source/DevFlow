# C80 Prepare-Owned Root Identity

Consumes C79 b8f52a1 and A64 48f163b without a new wire schema. Main first selects
the authenticated Workspace/Session and canonical_root through the original
GenerationWorkspaceSelection. NativeGenerationContext now accepts that exact
four-field metadata context without requiring a separately observed rootIdentity.
An explicitly supplied independent main rootIdentity remains supported and must
match; an empty/undefined own property or unknown field still refuses.

The original authenticated prepare response supplies root_identity. Existing
codec, instance/session/workspace/path/request/key/scope, exact Provider/profile
and source checks run before the broker retains its immutable summary. The
identity remains on that intent summary, never on the global selected context.
Same-key prepare must retain every immutable summary field including that
identity. A new intent may have its own backend-verified identity. Main does not
reproduce Python WindowsIdentity formatting or accept renderer identity fields.

The original selection/document/connection remains required before and after
prepare. A late reply after navigation, connection or instance replacement, or
reselection cannot publish a new handle or replace the selection. Replaced
selections cannot confirm old handles; original secretless receipt reads remain
available. Confirmation still uses only the retained intent/sha/scope, and the
backend owns the current filesystem identity check. No credential or grant
lifecycle was changed.

## Verification

Seven new composition cases cover metadata-only context through native Cancel,
same-key identity substitution, distinct intent identities, metadata mismatch,
four late-reply races, retained receipt reads and optional independent identity
mismatch. The first 29-case related run passed in 2.021s/no skip.

Because the bug chat is concurrently changing the presentation section of
generationBroker.ts, final verification used an isolated C79 archive plus only
the C80 context patch and tests. Build/seven bundle checks and TypeScript passed.
All 45 related root/selection/broker/Agent/dialog cases passed in 2.025s/no skip.
The existing display string tests do not establish Windows readability and do
not close C-BUG-003.

The source CLI consumer now extracts exact A64
48f163b6e2e638204865e51008c9026fd53ace74 with its contracts/migrations, keeping the
original twenty-second startup gate and outbound-network audit hook. It reads
Workspace/Session through actual HTTP, prepares without a precomputed identity,
checks the original summary identity, invokes an injected Cancel callback,
revokes the unused intent, resolves its original receipt and verifies safe exit.
The shared-build attempt passed24.991s; isolated C80 passed23.153s. The final
isolated rerun with original root/env display assertions retained passed25.772s.
Each used one injected dialog, zero credential reads, no confirmation upload,
no Run creation and no Provider request. Original child/profile cleanup passed.

Initial setup failures are retained: the backend archive omitted migrations,
causing ModuleNotFoundError/INCOMPLETE_HANDSHAKE before readiness; the isolated
build archive lacked backend credential semantics required by the generated
profile check; and git archive used a nested working directory for its pathspec.
These fixture omissions were corrected directly under the user's latest simple-
bug rule. No production check, timeout or assertion was relaxed.

## Remaining Scope

This round connects the main composition and real source CLI consumer. It does
not activate the Electron entry point, expose renderer IPC, adopt the concurrent
Provider/vault settings, persist trusted mappings, or establish installed active
generation/shutdown. C-BUG-002/003 remain with their original repair owner;
native presentation changes are excluded from this commit. C62 31b10c5 remains
the installed baseline. A65 in-progress controlled graph/retry work is unused.
