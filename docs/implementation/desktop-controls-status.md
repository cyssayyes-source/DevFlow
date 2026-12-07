# A64 Same-Run Desktop Controls

Status: implementation and targeted verification complete; A64 feature release.
This is source/CLI evidence, not installed desktop acceptance.

## Scope

`DesktopControls(owner, shutdown)` uses the original native-confirmed execution
family. Its asynchronous `execute(operation_id, resource_id, body,
idempotency_key=...)` returns the original HTTP status and frozen v2 response.
The HTTP adapter and server preserve the existing authentication/framing limits
and the two mandatory headers `Idempotency-Key` and `X-DevFlow-HITL-Version: 1`.

The six fixed POST operations are pauseRun, continueRun, submitGuidance,
answerQuestion, cancelRun and decideApproval. Explicit desktop execution
composition declares `run.control`; metadata startup does not. `run.recover`
is separate and absent, as are new-Run retry and creation through this API.
C76 `962cab2` independently restricts recovery in main/UI.

| Operation | Path | Success |
| --- | --- | --- |
| pauseRun | `/api/v2/runs/{id}/pause` | 200 or 202 |
| continueRun | `/api/v2/runs/{id}/continue` | 200 or 202 |
| submitGuidance | `/api/v2/runs/{id}/inputs` | 201 |
| answerQuestion | `/api/v2/questions/{id}/answer` | 202 |
| cancelRun | `/api/v2/runs/{id}/cancel` | 200 or 202 |
| decideApproval | `/api/v2/approvals/{id}/decision` | 202 |

Request capacity is 16,384 UTF-8 JSON bytes, including escaping; response
capacity is 4 MiB. Oversized valid form data receives the frozen v2 413
PAYLOAD_TOO_LARGE envelope. C's existing 64 KiB form limit does not enlarge
the server limit. GET inputs retains the original observation route. Errors
use fixed codes without exception text. A timeout or missing reply cannot
establish whether the original command committed; reuse the original key/body.

Pause/cancel stage the full public response in the original command transaction.
An internal command's existing key without its matching public receipt cannot
be reused to invent a public response from today's Run projection.
Input/answer/decision reuse their existing full receipts and fresh admission
callbacks inside their original transactions. Commands never call graph advance
or resume. Native ownership and original retained handles are required for new
writes; historical receipt replay precedes current version/status checks.
The historical Run in a receipt is not the latest observation and must not
supply a version for a different command. Continue changes the pause control;
it cannot override an unresolved human wait, pending input or recovery state.
Cancellation requests original stop, retains claims through real cleanup and
does not equate a 202 response with retirement. A never-started queued Run can
cancel without creating a driver. Shutdown/capture retain original control tasks.

## Validation

- API adapter, scheduler and human ledgers: 28 tests, 25.586s, no skips.
- Real original owner/question: one offline SDK response produces a question;
  pause, answer acceptance and receipt replay leave the original graph stopped;
  original cancellation completes once. 1 test, 88.351s, no skips.
- Normal Node fd3/Python CLI metadata/read-only startup and reopen: 3 tests,
  56.352s, no skips; actual `run.control` only in explicit execution mode,
  `run.recover` absent in both.
- Actual bootstrap/socket/native confirmed owner: pause, continue and cancel
  during the original offline SDK request retain the claim and leases until
  delayed transport close. Terminal replay returns the original command
  responses without new facts. 1 test, 53.570s, no skips.
- Existing HTTP framing/authentication and architecture: 15 tests, 12.949s,
  no skips.
- Existing input/answer and native authorization ledgers: 25 tests, 55.000s,
  no skips, covering the optional in-transaction callbacks and unchanged
  default authorization semantics.
- C77 `c84c812` reports no new wire compatibility blocker after static review
  and two bounded synthetic error-envelope probes. This is not an installed
  control test. See `desktop/docs/session-c-a64-consumer-review.md` for the
  exact reviewed source hashes and request-size boundary.
- Nine changed production modules strict mypy passed. A concurrent B candidate
  initially had TypedDict multiple-inheritance errors, corrected by B before
  the successful recheck; not an A64 dependency change.
- Core owner/socket suite first run: 6 tests, 60.684s, three passed, two errors,
  one assertion failure. The queued guidance path constructed epoch-zero
  GraphIdentity; the SDK claim assertion queried the fixture's old Run by
  default. These and dynamic answer error classification were handed to the
  dedicated bug chat, per the user's new ownership instruction.
- Additional partial-start/source-failure lifecycle suite initially ran two
  cases in 22.806s. The first reached cancelled with the original claim gone
  and no graph start, then failed an unverified message usage-class assumption.
  The second verified transaction rollback, shared storage fault, blocked
  credentials and original handle retention, then incorrectly assumed local
  drain must succeed under that fault; cleanup also exposed the fixture's
  failureException descriptor handling. The suite and exact output were handed
  to the bug chat for scoped diagnosis. After its test correction both cases
  passed in 33.644s with no skips. The source-fault case preserves false drain,
  the original claim and nonterminal Run; no graph or SDK task was started.
- Bug-chat targeted queued replay, version/native-owner refusal and corrupt
  internal guidance receipt checks passed: 3 tests, 34.440s. Its post-repair
  original question test passed in 82.567s. No changed API schema or model
  transport is involved in those repairs.
- The internal pause-key collision case passed in 10.036s. The actual question
  test now first submits an invalid dynamic answer, verifies healthy/open
  original owners, then accepts/replays the valid answer and cancels once;
  this final form passed in 64.326s. The nine changed production modules passed
  final strict mypy after the runtime receipt repairs.
- Final delayed-close SDK cancellation passed in 42.104s with no skips: the
  native Run's actual claim and event rows are read explicitly, the claim
  remains until original close, one terminal result is committed and the
  original cancellation receipt replays without new facts. The immediately
  preceding run timed out before first HTTP entry (115.427s total, original
  90s entry limit); no cause was established. The successful rerun changed
  neither code, timeout nor assertions. Both outcomes remain recorded.

All eight core control cases passed in the targeted groups above and the
unchanged public-receipt rollback/malformed/socket cases from the earlier run.
No final all-cases command is claimed. The API adapter adds ten cases; the
partial-start lifecycle adds two, the actual question adds one and the
bootstrap control chain adds one. Unaffected long model matrices were not rerun.

The dedicated bug chat implemented the queued-identity, source/caller
classification, internal-key collision and test corrections under the user's
bug-fix ownership instruction. A1 integrated the feature and verification.
The final runtime file SHA256 is
`71fb1588385f71e6ce9e95b8d98d5248e51236f0e74bab6c8c0644f29c2a2ffd`.
Scoped diff checks passed; all A64 test/strict commands ended before commit.

## Boundaries

B88's observation/pause unknown-segment defect remains assigned to the bug
chat and is not fixed or reclassified by this feature.
During the first repair, B reproduced a malformed internal guidance receipt
with duplicate JSON members escaping as caller ContractError/422 while health
remained healthy (11.408s). The dedicated bug chat's source-versus-caller
decoding correction and permanent regression close that A64 window. Dynamic
answer schema errors remain caller errors and keep shared health healthy.
Approval wire support reuses the existing decision ledger; the production
read-only preset does not grant writes or start approval-requiring tools.
Its public route is covered by the adapter contract and existing Human ledger
tests, not a new end-to-end patch approval. C must consume the stable capability
in its actual main/native workflow before claiming installed controls.

No real credential, paid request, graph migration, A2 catalog upgrade, public
recovery or shared desktop distribution is included.
