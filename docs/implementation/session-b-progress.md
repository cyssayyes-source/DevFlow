# Session B Implementation Progress

Started: 2026-12-05. Goal: complete B's responsibilities in
`three-session-plan.md`, with one scoped commit per verified round.
This log supersedes the current-status portions of the initial B handoffs.
Component evidence, live protocol evidence and integrated acceptance remain
separate. Shared A/C files and in-progress changes belong to their owners.

## Round 1: Provider Streaming And Runtime Bridges

Implemented and verified:

- Both profiles support explicit bounded streaming, terminal evidence, partial
  results, usage-only chunks and raw continuation replay verification.
- HTTP error bodies remain bounded in streaming mode. Repeated cancellation
  joins stream/client cleanup before local completion evidence is returned.
- Artifact publication/registration/read-back and trusted credential binding
  use A's narrow capabilities. Cancellation joins actual ongoing work.
- A shared pure request projection matches SDK request bytes for both providers
  and both transport modes. Context measurement can consume it without I/O.
- The opt-in live protocol probe reopens disk evidence and creates a fresh
  adapter before the second request. Its registry/tool are explicit fixtures;
  it does not claim production Gateway, budget or approval integration.

Verification: 44 model/shared-provider tests passed; frozen public contract
checks passed 125 tests, 11 schemas and both existing release baselines.

### Live DeepSeek Evidence

Date: 2026-12-05, 23:23-23:24 Asia/Shanghai. Model: `deepseek-flash`.
Endpoint: official `https://api.deepseek.com`; profile:
`deepseek.chat-completions.v1`. Transport: streaming. SDK retries: disabled.

| Mode | Requests | Input tokens | Output tokens | Outcome |
| --- | ---: | ---: | ---: | --- |
| thinking disabled | 2 | 804 | 105 | tool call, exact file read, persisted continuation, correct final marker |
| thinking enabled | 2 | 847 | 101 | same assertions, private reasoning continuation preserved |

Total: 4 actual generation requests, 1,857 native input/output tokens. Cached
input is already included in input totals. Monetary cost remains unknown;
no price estimate is presented as a bill.

Raw evidence remains outside the repository in app-local temporary directories:

- `devflow-b-provider-probe-t341g8v2/report.json`
- `devflow-b-provider-probe-auocco_v/report.json`

The user-provided root `APIKEY.txt` is excluded through `.git/info/exclude`.
No secret is copied into source, reports or Git. Official OpenAI model discovery
returned HTTP 401; the user then explicitly deferred live OpenAI testing.
OpenAI offline protocol coverage remains enabled.

## Round 2: Exact Request Bytes And Conservative Capacity Estimates

`FrozenV2RequestMeter` consumes preloaded authorized artifacts and the same
Provider request projection used by dispatch. It measures the exact serialized
HTTP JSON body including tool schemas, raw continuation and stream options.
Its token estimate uses an explicit profile-bound byte/framing policy, is always
marked estimated, and is not presented as an exact tokenizer or vendor guarantee.
No source reads, credential resolution or network I/O occur during measurement.

Non-actor tools, changed profiles, missing/corrupt continuation and incompatible
generic exposure are rejected. Optional whole units are dropped deterministically;
mandatory overflow stops before request dispatch. A must fix the same schema
resolver, profile and parameters between measurement and request reservation.

Verification: all 34 context tests passed, including exact SDK body parity for
both profiles and transport modes. Meter strict type checks and compilation
passed. Real-model estimate calibration and model capacity configuration remain
required before a production limit guarantee.

## Round 3: Durable Agent Composition And Wait Evidence

`compile_run_graph` composes Plan-and-Execute/ReAct, one-attempt model calls,
serial tool groups, persistent approval/question waits, acceptance verification,
input confirmation and a resumable completion gate. Stable action identities
deduplicate persisted loop counters; unknown tool outcomes stop progression.
Machine acceptance requires independent, current, passed evidence. The root
does not submit Run success or erase counters on continuation.

Candidate B-owned capability DTOs/Protocols now live in
`runtime/ports/agent.py`. They import no graph framework or provider SDK. A's
consumer feedback in `session-a-interface-review.md` is reflected in explicit
`GraphPosition` arguments for wait entry/reinspection. Those values come from
the driver's verified original advance/resume cursor. A real entered interrupt
cannot be reclassified as unentered; withdrawal still consumes the original
intent. The coordinator must confirm consumption after its durable child receipt
and perform final writer drain before releasing an unentered wait.

`agent/graph_documents.py` adds a bounded offline graph document schema/codec,
round trips typed positions, input batches and drain/wait evidence, and rejects
mixed versions, extra fields, integral floats, stale execution identity and
contradictory evidence. It is a candidate contract, not a newly frozen public
release or independent proof of authorization.

Verification: all 131 B component tests passed (61 agent, 34 context, 32 model,
4 checkpoint), without skips. The 12 shared Provider cases passed in round 1.
Seven new agent/port modules pass isolated strict mypy with imports skipped and
missing third-party stub diagnostics disabled; this is not a full-backend type
coverage claim. The two repository architecture checks also passed.

The graph tests use actual LangGraph/SQLite and a durable test ledger. They
cover restart, original cursor/epoch, cancellation/drain, one-attempt retry,
known-result reuse, actual human interrupt/consumption, source invalidation,
plan dependencies, input confirmation, loop limits and completion continuation.
The test ledger is not A's production Gateway. G2/G3 remain unaccepted.

Coordination uses A `01a246b4-09f9-79d3-a4e5-11a45c91e53c` and current C
`01a246c6-161b-75d0-95b2-9d6607bfff4e`, as corrected by the user. The user
approved keeping B6/B7 disabled until the first loop and their required
contracts/transactional ports are verified.

## Remaining Work

| Package | Current state / next acceptance |
| --- | --- |
| B0/B1 | Durable driver, candidate graph codec and wait checks verified; domain publication, compatibility/lifecycle integration remain |
| B2 | Round 1 component/live DeepSeek protocol evidence complete; generic exposure contract and A ModelGateway integration remain |
| B3 | Deterministic builder and fixed-profile request meter verified; context schema, calibrated capacity and A persistence/admission remain |
| B4a | Persistent human graph, exact entry origin and child consumption verified; A's real wait ledger/confirmation integration remains |
| B4b/B5 | Bounded RunGraph/ModelCall/ToolCycle and component recovery verified; role-output publication, A/C Gateway integration and fault matrix remain |
| B6 | Disabled; requires summary contract, first closed loop, A's conditional publication transactions and replay evidence |
| B7 | Disabled; requires explicit index job ports, fixed grammar/profile and retrieval baseline evaluation |
| G3/T23 | Not accepted; no production Gateway/desktop task matrix has run; live OpenAI is deferred by user |

The overall B goal is active and is not marked complete by component tests.
