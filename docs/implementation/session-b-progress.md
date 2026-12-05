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

## Remaining Work

| Package | Current state / next acceptance |
| --- | --- |
| B0/B1 | Durable graph foundations exist; candidate graph-document codec and additional wait checks are in progress |
| B2 | Round 1 component/live DeepSeek protocol evidence complete; generic exposure contract and A ModelGateway integration remain |
| B3 | Deterministic builder and fixed-profile request meter verified; context schema, calibrated capacity and A persistence/admission remain |
| B4a | Persistent human graph and nested receipt inspection in progress; A's wait ledger/confirmation ports are required for integration |
| B4b/B5 | Bounded model/tool orchestration and recovery checks in progress; production Agent Loop and A/C integration still required |
| B6 | Disabled; requires summary contract, first closed loop, A's conditional publication transactions and replay evidence |
| B7 | Disabled; requires explicit index job ports, fixed grammar/profile and retrieval baseline evaluation |
| G3/T23 | Not accepted; no production Gateway/desktop task matrix has run; live OpenAI is deferred by user |

The overall B goal is active and is not marked complete by component tests.
