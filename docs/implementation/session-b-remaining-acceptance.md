# B Remaining Acceptance

> 2026-12-09：当前执行队列以[产品交付重规划](delivery-reset-plan.md)为准。本文是待办与历史证据索引，不再授权持续完成整个 B 目标；state13/压缩回退新增分支暂停。优先复用 B167 证据处理普通问答的实际性能阻塞，按具体工作包恢复。

2026-12-09, updated after A122 `f817ebf` and B172 candidate ports/codec. This is an open-work index,
not a certification of every historical test or of overall B completion.
The user's later logical-loop-only, Send-to-start and LangChain requirements
take precedence over older budget/confirmation descriptions in the base plan.

## Current Evidence And Next Gates

| Package | Existing evidence to retain | Remaining evidence required |
| --- | --- | --- |
| B0/B2 Provider protocols | Progress rounds1/2, original live DeepSeek reports, LangChain integration and explicit attempt-envelope tests | Live OpenAI remains explicitly deferred. New paid calls remain held. Offline MockTransport results cannot satisfy the real-provider G3 requirement. |
| B1 Graph/saver | Original adapter, actual SQLite/lease/drain tests, B61 preflight, absence/backup handoffs | Integrated recovery and installed/upgrade acceptance must preserve original identity, writers and compatibility; a fresh adapter or stopped inspection is not old-owner takeover authority. |
| B3 Context | Versioned builders/meters, whole replay validation, formal metadata and compaction candidate consumers | Production B6 replacement/fallback must use original input/manifest/source bindings and the same Provider measurement. Pending context or history is not current authorization. |
| B4a/B4b Graph/control | Original retained approval/question paths, controlled/logical compilers and actual Owner consumers; A114 preparation, A115 fallback execution, B162/B165 commit windows, A117 retained pump, B168 publication/pause; A118 reports profiled state12 execution under the original Owner | Normal CLI/desktop publication and installed acceptance remain open for state12. A118 uses real active Run creation with seeded historical formal results and offline responses; existing graph versions remain distinct. |
| B5 Recovery/loop | B157 original replan receipt consumption; B159 original continuation cancellation; B160 preparation death; B167 full-role notification measurement with original successful finalization | B-BUG-004 remains open: original evaluator/reporter result loading and completion staging block the loop for measured multi-second intervals even after the preparation repair. Confirmed graph-only death evidence must not be labeled production reconciliation, safe takeover or successful task recovery. |
| B6 Compaction | A103 ready, A108 adoption, A109 successor execution, A110 pump, A111/A112 fallback records, A113 active route, A114 preparation, A115 fallback execution, A116 state12 successor, A117 pump and A118 frozen v3/original Owner/automatic selection; B154-B160 graph evidence, B162/B165 commit windows and B168 publication/pause | CLI/desktop publication, installed acceptance and original-owner recovery remain open. Automatic selection currently requires a buildable ordinary context. Summary-context capacity failure and final nonretryable/nonaccepted summary outcomes still refuse; accepted-candidate rejection is a different case. Complete rejection/failure and repeated automatic suppression must retain original receipts/counts. B169 is a static review, not a rerun of A118's matrix or B6 approval. |
| B7 Index consumption | B147 parser reopen, B148 replay, B149 stale semantic hits, B158 real local indexing through Owner success; B163 fixed16-query localization measurement (Hit@5=68.75%, Chinese Hit@1=12.5%); B164 actual ranked-result file/scope invalidation; B166 reproduces all top5 rankings and locates every original miss at rank6-30 in the actual index | Small-corpus scores do not establish production retrieval quality. T's engine-quality experiment should address ranking/context representation with a held-out set, retaining the original baseline. Broader fault/recovery coverage and installed management/UI acceptance remain open. Existing engine work must be reused, not duplicated. |
| G3 integrated acceptance | Component/shared-adapter and actual Owner tests, separately scoped live protocol evidence | `evals/g3/` is absent in this checkout. No current frozen manifest or complete same-build E01-E10 two-provider repeated result set was found. A owns this integration artifact; B supplies provider/graph/context evidence after its dependencies and real-call authorization are available. |

Relevant indexes: [B progress](session-b-progress.md),
[LangChain evidence](session-b-langchain-models.md),
[compaction fallback](session-b-compaction-fallback.md),
[index consumption](session-b-index-consumption.md),
[responsiveness](session-b-responsiveness.md),
[bug intake](bug-list-b-c.md), and
[base requirements](three-session-plan.md).

## Immediate Production Dependency

`runtime/compaction_fallback_steps.py::ActiveFallbackPreparation` and coordinator
`at_fallback_preparation` are now committed in A114 e685c73. A's focused cases
cover real original prepare/count/replay and typed limit. B162 additionally
consumes the actual committed business receipt when the node fails before its
graph output. No second step/count ledger was created. The ordinary fallback
send gate was subsequently delivered as the explicitly selected A115 dispatch.

The already delivered B plain port and state12 readers are:

- `CompactionFallbackRuntime.prepare_fallback_step(identity, fallback)` returns
  the original `PreparedLogicalModel` or `ModelLoopLimit`.
- `verify_fallback_preparation(identity, fallback)` proves the active original
  fallback child and its accepted-summary route before business preparation.
- `verify_fallback_step(identity, prepared, outcome=None)` proves request_once;
  its explicit original retry outcome selects retry_gate verification.

A115 now supplies FallbackModelDispatch and the final Gateway/retry/role gates,
preserving the original ordinary request/input, summary count, logical receipt
and actual active proof. B165 consumes the accepted-result/node-output failure
window: original completed response and usage remain, while the recovering Run
refuses advance and returns stale on direct requery without another send.
This does not authorize unknown-segment recovery. Next integration is the
original Owner/pump and explicit profile, not another constructed-proof ledger.
B159/B160/B162/B165 cover narrow cancellation, graph-side death and actual
business-commit/node-failure windows and need no routine repeat.

A116 afa4f9f subsequently adds the state12 successor path while keeping old
route entries and state10 sending closed. Its code/fixture and recorded producer
results were inspected, not rerun by B. See session-a-state12-successor.md for
the exact12-case scope and initial failure. RunDriver/CompactionRunBoundary,
typed-limit terminal handling were then delivered in A117 ecd808c. Its original
state12 pump handles explicit useful/fallback publications and original limit
receipts; nonaccepted compaction_result still refuses. B168 independently covers
pause after fallback publication but before graph continuation, preserving the
checkpoint, original input, receipt and logical count through continue/cancel.
The A117 pump uses SQL-created Run/source/configuration and explicit selection
fixtures. A118 5f8916c subsequently supplies FrozenRunProfile v3, real
create_profiled and original AgentExecutionOwner composition with automatic
selection. Its historical failed/cancelled formal-result rows are seeded,
responses are offline, and test selection uses a1% trigger/zero recent retention
rather than the product defaults of80%/four groups. Its three Owner cases
preceded the final additive compactor-instruction fingerprint field; final
profile tests/static checks, not another long Owner run, cover that addition.

B169 inspected the committed profile/Owner/automatic-selection/router diff and
actual tests/evidence. No definite blocker was found in that scoped static read.
It did not rerun A118 tests, supply installed evidence or approve overall B6.
Normal CLI/desktop still do not select this profile. Capacity before ordinary
context construction, final failed-summary handling, full recovery/suppression
acceptance and installed validation remain distinct future gates. The current
delivery must not be described as merely an unimplemented Owner dependency,
nor as fully enabled compaction.

A121 eeeab16 now adds read-only positive retired-fault evidence, initially only
MODEL_RESPONSE_INVALID. B171 verifies that actual state12 evidence still cannot
enter its accepted-only fallback codec/continuation or RunDriver boundary, with
unchanged original rows/checkpoints/count and no new send. The proposed state13
route is tracked in session-b-compaction-fault-route.md. A122 f817ebf subsequently
supplies the atomic durable failure decision/suppression and original-input
capacity admission. B172 fixes the state13 candidate plain signatures and strict
independent data codec; actual compiler/live readers and A active route/preparation/
send are not yet implemented by that round. Neither the evidence hash, positive
retirement nor historical decision loading replaces those active gates.

Necessary handoffs to A1 identify the stable consumer commits and their scopes.
No general status broadcast, new checkout or paid call was made.
This file does not assign or modify other chats' in-progress code.

## Completion Rule

Keep the overall B goal active. For each remaining gate, record the exact
implementation/consumer commit, actual command and result, fixture boundaries,
failed attempts and unresolved limitations. A source pass is not installed
acceptance; a cancelled/refused run is not task success; archived historical
passes are not a same-build full G3 matrix. Do not infer completion from the
number of rounds or tests. The deferred external-call requirements and current
cross-domain integration gaps must be resolved explicitly before full completion.
