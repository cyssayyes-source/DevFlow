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

## Remaining Work

| Package | Current state / next acceptance |
| --- | --- |
| B0/B1 | Durable graph foundations exist; candidate graph-document codec and additional wait checks are in progress |
| B2 | Round 1 component/live DeepSeek protocol evidence complete; generic exposure contract and A ModelGateway integration remain |
| B3 | Deterministic builder exists; production request meter and candidate context schema remain in progress |
| B4a | Persistent human graph and nested receipt inspection in progress; A's wait ledger/confirmation ports are required for integration |
| B4b/B5 | Bounded model/tool orchestration and recovery checks in progress; production Agent Loop and A/C integration still required |
| B6 | Disabled; requires summary contract, first closed loop, A's conditional publication transactions and replay evidence |
| B7 | Disabled; requires explicit index job ports, fixed grammar/profile and retrieval baseline evaluation |
| G3/T23 | Not accepted; no production Gateway/desktop task matrix has run; live OpenAI is deferred by user |

The overall B goal is active and is not marked complete by component tests.
