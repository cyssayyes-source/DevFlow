# B Remaining Acceptance

2026-12-09, updated after A114 `e685c73` and B162-B164 consumption. This is an open-work index,
not a certification of every historical test or of overall B completion.
The user's later logical-loop-only, Send-to-start and LangChain requirements
take precedence over older budget/confirmation descriptions in the base plan.

## Current Evidence And Next Gates

| Package | Existing evidence to retain | Remaining evidence required |
| --- | --- | --- |
| B0/B2 Provider protocols | Progress rounds1/2, original live DeepSeek reports, LangChain integration and explicit attempt-envelope tests | Live OpenAI remains explicitly deferred. New paid calls remain held. Offline MockTransport results cannot satisfy the real-provider G3 requirement. |
| B1 Graph/saver | Original adapter, actual SQLite/lease/drain tests, B61 preflight, absence/backup handoffs | Integrated recovery and installed/upgrade acceptance must preserve original identity, writers and compatibility; a fresh adapter or stopped inspection is not old-owner takeover authority. |
| B3 Context | Versioned builders/meters, whole replay validation, formal metadata and compaction candidate consumers | Production B6 replacement/fallback must use original input/manifest/source bindings and the same Provider measurement. Pending context or history is not current authorization. |
| B4a/B4b Graph/control | Original retained approval/question paths, controlled/logical compilers and actual Owner consumers; A114 actual fallback preparation and B162 commit-window consumption | State12 final fallback send/retry and Owner composition remain unestablished. Existing graph versions remain distinct. |
| B5 Recovery/loop | B157 original replan receipt consumption; B159 original continuation cancellation; B160 preparation death | B-BUG-004 responsiveness remains open. Confirmed graph-only death evidence must not be labeled production reconciliation, safe takeover or successful task recovery. |
| B6 Compaction | A103 ready, A108 adoption, A109 successor execution, A110 pump, A111/A112 fallback records, A113 active route and A114 prepare/count/typed-limit; B154-B160 graph evidence and B162 actual commit-window consumer | Final fallback send/retry/role adoption, original pump/Owner integration and explicit profile activation still need stable production evidence. Complete rejection/failure and suppression behavior must retain original receipts and counts. |
| B7 Index consumption | B147 parser reopen, B148 replay, B149 stale semantic hits, B158 real local indexing through Owner success; B163 fixed16-query localization measurement (Hit@5=68.75%, Chinese Hit@1=12.5%); B164 actual ranked-result file/scope invalidation | Small-corpus scores do not establish production retrieval quality. Broader quality evaluation/improvement, fault/recovery coverage and installed management/UI acceptance remain open. Existing engine work must be reused, not duplicated. |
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
send gate remains explicitly closed.

The already delivered B plain port and state12 readers are:

- `CompactionFallbackRuntime.prepare_fallback_step(identity, fallback)` returns
  the original `PreparedLogicalModel` or `ModelLoopLimit`.
- `verify_fallback_preparation(identity, fallback)` proves the active original
  fallback child and its accepted-summary route before business preparation.
- `verify_fallback_step(identity, prepared, outcome=None)` proves request_once;
  its explicit original retry outcome selects retry_gate verification.

Next consumption requires the separately delivered final fallback send/retry
fences, preserving the exact original ordinary request/input, summary count,
logical receipt and actual active proof. Do not replace that work with another
constructed-proof test or label existing graph fixture receipts as the
production ledger. B159/B160/B162 cover their narrow cancellation, graph-side
death and actual business-commit/node-failure windows and need no routine repeat.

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
