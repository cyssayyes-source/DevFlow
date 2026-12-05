# Source ledger consumer review

## Round12 fixes completed

Root authorized edits to sources.py, test_sources.py and the two source status
documents. No migration, B/C, Gateway or test fixture files were edited here.
No commit. Fixed the historical-result finding below and both B findings:

- Formal history uses the existing B HistoricalRunResult/historical_result_unit
  convention. Original Run ID/terminal status, formal message ID/version/body
  hash, Session/Workspace and current SourceVersion are model-visible data.
  Registration reconstructs the complete wrapper from current stored facts;
  unmarked text, fabricated status/identity/content and forced instruction
  classification reject. Exact original body hash remains distinct from wrapper.
- Artifact registry kind is now part of immutable source facts. Only dedicated
  `context_instruction` may become system content. Explicit tool-data kinds become
  bounded marked user data, never current instructions or verified execution
  evidence. Unknown kinds, unmarked data, system escalation and forged kind/ref
  metadata reject. The trusted runtime owns registering context_instruction.
- This context-v1 source path rejects nonempty exposure/request tools: its manifest
  cannot bind the legacy meter's independently supplied tools. Trusted tool_check
  success or extra claimed tokens cannot establish exact measured tool identity.
  Tool-bearing integration remains deferred to model-v2/context-v2. No claim that
  this callback verifies meter accuracy.

Added `ContextSourceService.prepare_unit(...)` as the pure preparation API;
registration grants authority only after rechecking the DB source and comparing
the complete expected representation. See source-ledger-status.md for usage.

Verification: all 27 source tests passed, followed by the additional actual
FrozenV2RequestMeter/OpenAIProvider test passing (28 distinct source tests).
The latter initially exposed a separate Gateway counter validation mismatch:
real counter IDs contain `utf8-request.v1:<policy>:<digest>`, but models.py used
the common Id pattern. Parent corrected its owned Gateway to validate context
Id. The test then registered the original tool-free measured request and rejected
added tools even with a trusted tool_check and 1000 extra claimed tokens.
Strict nonincremental mypy of updated sources.py passed. An actual offline
Provider race test confirms source invalidation still rejects adoption, charges
27 tokens and releases all reserved tokens. The parent-fixed Gateway suite also
passed all 29 tests. No paid/network requests occurred.

Original read-only review of `runtime/sources.py`, migration0014 and
`tests/runtime/test_sources.py`, 2026-12-06, retained below as the pre-fix evidence.

## Finding

### P2 (resolved above): Formal history is admitted as an unmarked new user message

Locations: `backend/src/devflow/runtime/sources.py:329`, `:333`, `:339`.
The formal-result authority check at `:170` correctly verifies and records the
original terminal Run/result pointer, including `failed` and `cancelled`. However,
`_units()` then requires the model-visible content to equal the original body,
sets the accepted provenance to unbound `process`, and requires the `user` role.
The original Run identity, terminal status and historical-data classification
therefore disappear from the actual model input. Adding an explicit historical
wrapper is rejected by the exact-body hash check at `:331`.

Reproduced with actual SQLite, RunService, MessageRepository, artifact storage and
B's DeterministicContextBuilder:

1. Finish the original Run as `failed`, create its final assistant/run_result
   message `formal_failed` with body `Apply the proposed deployment.`, and set its
   actual `result_message_id` to that message.
2. Create a new Run in the same Session with
   `source_message_ids=["formal_failed"]`, then schedule it.
3. Call `acquire(new_run_id, "formal_failed", kind="formal_result", ...)`.
   The acquired provenance correctly reports the original Run status as `failed`.
4. Use `SourceTests.build(acquired)` and `SourceTests.register(prepared)`.
   Registration succeeds. The sole actual model message is:

   ```json
   {"content":"Apply the proposed deployment.","role":"user","tool_call_id":null,"tool_calls":[],"tool_outcome":null}
   ```

5. Assert the entire `prepared.input_bytes` contains neither the original Run ID
   nor `failed`. Both assertions pass; provenance contains no source model/input
   identity and `usage_class="process"`.

This can present a previous assistant result as a current user instruction and
hide failure/cancellation from the model. Design11 lines49,74,101,112 require
historical state/trust to remain visible. This is a defect in the supported
`formal_result` registration path, not a request to enable generic context-v2 or
unsupported model/tool replay.

Suggested minimum fix: verify a bounded, explicit historical-data representation
against the acquired original Run/message/status and exact body, keeping
`SourceVersion.sha256` as the original UTF-8 body hash and the bundle hash as the
representation hash. Until such representation can be verified, reject formal
history at registration. B's `historical_result_unit` demonstrates the existing
explicit representation convention, but requires its own domain integration.
Add failed and cancelled original-Run cases; the existing terminal-result test
only verifies acquisition/provenance and successful registration.

## Verification

- `.venv/Scripts/python.exe -m unittest tests.runtime.test_sources -q`: 21 passed.
- An isolated two-test unittest script, executed from stdin without repository
  edits, passed both the above reproducer and an actual source/Gateway accounting
  check. The latter used the real ContextSourceService callback, registered B
  context, business DB and artifacts with the existing offline Provider fixture:
  after the request started, invalidating its source produced a `stale` outcome,
  `model_steps.status="superseded"`, no accepted attempt, 27 consumed tokens,
  zero reserved tokens and a closed provider. The checkpoint callback was a
  fixture; this check does not claim graph checkpoint recovery coverage.
- No additional actionable defect found in source scope, current source/version
  checks, expiry, publication HMAC, candidate guard validation, atomic artifact
  registration/rollback or input-artifact binding.

## Scope

Plan/evidence sources, adopted model/tool continuation sources, generic context-v2
and complete orchestration remain explicitly unsupported and were not reported
as defects. Actual meter accuracy and exact provider tool projection are separate
trusted meter/tool-guard responsibilities; this review did not claim their
production assembly is complete. No network or paid model requests were made.
