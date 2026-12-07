# C77 A64 Main Consumer Review

Date: 2026-12-07 (Asia/Shanghai). Read-only review of an unpublished A64
candidate against C76 962cab2. No new C/main wire compatibility blocker was
found in the reviewed six-operation boundary. This is not runtime acceptance
or approval to package the candidate.

## Reviewed Snapshot

These SHA256 values identify the exact working-tree files read, not immutable
published A commits. Subsequent candidate changes require a fresh comparison.

| Source | SHA256 |
| --- | --- |
| backend/src/devflow/api/controls.py | 71653516694a1e0d1f33b2fbdd1dcdcbad5f320b889ad0a9a943ecd708b7be34 |
| backend/src/devflow/runtime/desktop_controls.py | 36c212933729a96f1f47f7fc3ff669411115b316e047cc2b2a0f41bf6bbadbf4 |
| backend/src/devflow/api/server.py | 3263cd62fa423e60ca24f87a56f934b54514e3d1500f8130eaf0b1cfe3464495 |
| backend/src/devflow/bootstrap.py | e092a260ac7b7b69c5ff9f9a5cf00e697901c9748c7b5fc304527dedc06fd52d |

## Main Compatibility

All paths below include the existing /api/v2 prefix. A's route table matches
BackendHttpTransport's fixed paths, POST methods and frozen v2 body schemas.

| Operation | Path | Success status | Receipt |
| --- | --- | --- | --- |
| pauseRun | /runs/{id}/pause | 200 or 202 | run and blocking_reasons |
| continueRun | /runs/{id}/continue | 200 or 202 | run and blocking_reasons |
| submitGuidance | /runs/{id}/inputs | 201 | original full guidance receipt |
| answerQuestion | /questions/{id}/answer | 202 | original full answer receipt |
| cancelRun | /runs/{id}/cancel | 200 or 202 | Run |
| decideApproval | /approvals/{id}/decision | 202 | original full decision receipt |

C supplies the exact mandatory Idempotency-Key and X-DevFlow-HITL-Version: 1
headers plus the original Bearer binding. Run IDs, targeted question/approval
IDs, pause generation and version fields retain the frozen schemas. No new
header, command body or C codec is needed for these six routes.

A validates each full successful response before encoding. C validates both
the frozen response and its original Run/Workspace/Session binding; acceptance
does not replace the selected snapshot or imply cleanup, resume or completion.
The candidate's retained control task and asyncio.shield correspond to C's
passive HTTP cancellation: lost replies preserve an unknown outcome and original
key/body. C does not allocate a replacement command or automatically continue.

The candidate binds run.control only with explicit execution assembly. The
default metadata path remains without controls. C's original ApplicationBackend
handshake gate, main approval-reference proof and selection/availability checks
remain applicable. C76 requires separate run.recover authority; A does not
declare it. retryRun still requires per-Run native generation authorization.
Read-only policy does not gain write-tool authorization from control wiring.

## Capacity And Error Behavior

A's existing HTTP ingress and control adapter cap each request at 16,384 bytes;
C's guidance/answer forms permit up to 65,536 JSON bytes, and generic main
transport has a larger cap. A valid form can therefore receive a definite 413
PAYLOAD_TOO_LARGE. This is a consumption limit to communicate, not evidence
that any valid 64KiB form is accepted. Response capacity is aligned at 4MiB.

Pre-read /api/v2 failures are classified by is_observation_path, which covers
the entire /api/v2 prefix. They use the existing frozen v2 error envelope;
controls_error also uses that envelope. C validates it and treats a 4xx as a
definite rejection, preserving the draft for editing. Source/storage failures
and malformed/lost replies remain unknown, preserving the original request.

Two bounded, network-free diagnostic probes used the real C form/model,
compiled broker, transport and codec with an injected HTTP response. An initial
probe incorrectly supplied the desktop-v1 envelope and observed unknown with
BACKEND_INVALID_RESPONSE. That envelope does not represent this candidate's
/api/v2 pre-read path. After tracing the actual source classification, the
matching v2 response yielded rejected/PAYLOAD_TOO_LARGE for a 16,529-byte JSON
body (5,500 Unicode characters), retained the full draft and allowed editing.
No unknown-lock defect was reproduced. These probes do not exercise an actual
A HTTP server or prove command persistence.

## Limits And Handoff

No backend/main/renderer implementation changed. No old test matrix, source CLI,
installed app, native dialog, Provider request, real credential or package build
was run. Only source inspection, frozen OpenAPI extraction and the two bounded
synthetic diagnostics were performed. Candidate imports were not executed.

A's reported queued-guidance/epoch-zero issue, old fixture Run selection and
dynamic-answer error classification remain assigned to the dedicated bug chat
01a25046-06f5-7410-9ea1-7eec45260b20. C neither repaired them nor treats this
review as closing them. B88's separate observation/pause defect is unchanged.

Wait for A64's stable commit and exact fixture before actual producer or
installed positive control consumption. A63 05569c9 remains the stable source
profile/generation baseline and C62 31b10c5 remains the installed baseline.
