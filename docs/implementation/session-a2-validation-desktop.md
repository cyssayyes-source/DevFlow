# Workspace Validation Desktop Integration

Candidate: `codex/a2-product-integration`. This increment is uncommitted and
must be integrated with the root A2 candidate; it does not publish another
backend schema or take ownership of runtime validation execution.

The normal workbench header opens workspace-specific validation settings when
the original ready backend advertises `workspace-validation.v1`. The settings
use the current selected workspace ID, not the selected Run's historical policy.
Each saved policy applies to subsequent Run freezing in the existing Owner.

`WorkspaceValidationClient` is retained and retired by the original
`DesktopLifecycleClient`; `ApplicationBackend` exposes it only while ready,
before shutdown, with the exact negotiated capability. The original host/port,
token and instance remain in main. Only two fixed authenticated POST paths are
used; no renderer URL, request argv, approval or execution action is accepted.
The generated schema bundle includes the exact Python codec source digest.
Responses enforce bounded UTF-8/JSON, integer counters, exact workspace and
instance, immutable canonical policy SHA-256, scope order and IDs. Configure
evidence must match the original explicit scopes and expected next version.

`WorkspaceValidationIpc` validates the original sender/document, bounds pending
requests, serializes saves, and aborts on renderer reset. Stale completion is not
delivered as a successful save. Main never retries a POST automatically. An
uncertain UI save retains its complete request and idempotency key, disables
editing, and only the explicit retry resubmits those exact bytes. Version and
request conflicts require refresh. Backend idempotency is the authority.

The editor supports up to 16 scopes, Python interpreter path, unittest discovery
directory/pattern/top-level, selected file roots, required/excluded files,
distribution and environment names, report directory, timeout and output bound.
Existing unexposed configuration and evidence collection limits are retained.
New scope defaults exclude `.git`, `.venv`, `node_modules` and report directory
from the workspace manifest. Empty scopes explicitly remove required scopes for
subsequent Runs; settings never display a machine-passed result.

UI timeout is capped at 60 seconds and output at 1 MiB to match the current
process catalog rather than advertise invocations the original Gateway refuses.
Root must align backend policy admission bounds, or document an explicit newer
process definition before offering larger settings. No execution authorization
is implied by choosing an interpreter or saving a policy.

## Owned Changes

- New `desktop/src/shared/workspaceValidation.ts`.
- New `workspaceValidationClient.ts`, `workspaceValidationCodec.ts`,
  `workspaceValidationContracts.generated.ts`, `workspaceValidationIpc.ts`.
- New `WorkspaceValidationSettings.tsx` and CSS.
- New contract generator, two focused test files, two UI fixture files.
- Narrow additive hunks in lifecycleClient/applicationBackend, main index,
  preload, renderer desktop types, PersistentWorkbench, English locale.
- package scripts append both local-index and workspace-validation generators.

No backend, schema, runtime, telemetry or lock files were edited by this subtask.
The all-contract generator was run; unrelated generated-file Git stat changes
have no textual diff and only reflect checkout LF/CRLF normalization.

## Verification

- Full contracts generation/check and Electron TypeScript passed.
- Renderer TypeScript and Vite production build passed (existing >500kB chunk
  warning remains; no application compile errors).
- Seven focused Node tests passed in 0.473s: real loopback routes/auth/CAS,
  immutable record validation, lifecycle retirement, sender and execution-shape
  refusal, explicit uncertain original-request retry, reset cancellation.
- Playwright CLI exercised the real React editor with a fake IPC bridge. First
  save returned uncertain; the retry supplied identical full request and ID.
  The form disabled edits until that result was resolved. 1280/640/390 layouts
  showed no page overflow and screenshots were saved under `output/playwright/`
  as `workspace-validation-<width>.png`. The 390px image was inspected; the form
  scrolls inside the existing modal and input text remains bounded.
- Browser console had only the fixture's missing favicon 404; no React exception.
- The dev server and browser were closed after verification. No test processes
  remain and no files were staged or committed.

This is settings/UI acceptance, not an actual approved unittest Run. Root owns
the real Gateway validation execution and truthful environment/applicability
result. Do not treat these seven tests as machine-passed product validation.
