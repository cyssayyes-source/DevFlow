# A112 Final Failure Evidence Review

Read-only analysis of stable `7182f6d`, 2026-12-09. No production or test
changes, tests, SDK calls, network calls, credentials, or commits were made.
The proposed policy below is not implemented or dynamically verified.

## Actual Outcome Meaning

The current runtime does not emit a trustworthy terminal nonretryable
`unavailable` result. `models.py:615` uses it for an unsettled attempt;
`:853` and `:885` use it for unsuccessful or pending original cleanup.
`:995` can also return `MODEL_ALREADY_RETIRED`, which is only an inability to
derive another result. These branches must not authorize fallback, including
when late cleanup subsequently records retirement.

The settled current non-adopted result is `fault`, with the exact original
attempt ID and error code (`models.py:1069`). Replaying an already failed
step instead returns `fault/MODEL_STEP_FAILED` without an attempt ID
(`models.py:611`). That generic replay result cannot independently identify
which original physical result is being used for a new decision.

The original stopped reader already proves the completed compactor child,
request/preparation, exact return transition, and optional retry lineage
(`agent/compaction_boundary.py:251`, `:288`). It explicitly excludes a
`retry_wait` as a completed result. This graph evidence does not establish
the business attempt/retirement or source-current facts.

## Smallest Defensible Initial Allowlist

A future implementation can consider only all of the following together:

1. Original stopped `compaction_result` proof, `PreparedLogicalModel`,
   `outcome.kind == "fault"`, and a non-null exact original attempt ID.
   Ordinary task request/input remain the original A97 material.
2. `require_compaction_preparation` matches the full preparation, summary
   registration, manifest, schema, request hash and basis. The step is
   `failed`, with no current or accepted attempt and no accepted response.
   The named attempt is the latest attempt for that step, from the same
   Run/epoch/worker, and was actually started.
3. Both attempt and original result have status `failed`; error code agrees
   with the stopped outcome; the terminal attempt has no `retry_ref` and no
   `retry_at`; response is incomplete with no continuation. If this is
   attempt 1, no retry receipt is expected. If it follows an earlier retry,
   require the stopped proof's `retry_resolution.disposition == "ready"` and
   verify the complete original retry chain with
   `ModelRetryService._facts/_prior/_history`; a missing later retry
   resolution is not a terminal-failure proof. No generic unknown,
   cancellation, send-fence or omitted-error substitution qualifies.
4. The original `local_retirement_ref` resolves to the same attempt/epoch/
   worker with `request_task_done=1` and `provider_closed=1`, and the attempt
   has `local_finished_at`. Actual original owner quiescence must also hold.
5. Decode the full request/result through the explicit attempt protocol,
   compare all durable projections and the full original step request, and
   verify original result references and loaded bytes. Require a non-null
   registered restricted-raw response for the initial allowlist.
6. Initially allow only response-rejection codes whose original provider
   response can be positively revalidated: `MODEL_TOOL_CALL_LIMIT`,
   `MODEL_TOOL_CALL_INVALID`, `MODEL_TOOL_ARGUMENTS_INVALID`, and
   `MODEL_RESPONSE_INVALID`. A code alone is insufficient: the known original
   evidence envelope and its streaming raw reference, when present, must be
   read and bound. A malformed *model payload* may be the expected failure;
   damaged artifact bytes, registration, envelope binding, or source data are
   storage faults, not eligible rejection evidence.
7. Recheck current health, original lease/identity/claim, Run controls,
   complete source/configuration facts and ordinary-input capacity before and
   after evidence work, and in the final receipt transaction. Exclude any
   conflicting successor/adoption, accepted ready path, or ordinary step.

This conservative initial allowlist deliberately excludes HTTP/authentication,
credential, secret-redaction, capability and unclassified protocol failures.
They need their own positive classification policy before broadening support;
absence from `_RETRYABLE` alone is not that policy.

## Cases That Must Stay Refused

- Any `unavailable`, `stale`, `retry_wait`, cancelled/unknown attempt, absent
  exact attempt identity, or generic `MODEL_STEP_FAILED` replay result.
- All `_RETRYABLE` codes (`models.py:54`), even when retry fields are absent:
  `_settle_original` also disables retry after cancellation or unknown status
  (`:1020`), so absent retry fields do not prove a final provider failure.
- Length/content-filter outputs currently become
  `MODEL_RESPONSE_INCOMPLETE` (`infrastructure/models/providers.py:387`),
  which is retryable. B144's phrase "terminal length" is a future policy,
  not the current runtime behavior; do not change user-selected unlimited
  same-step retries by reclassifying it here.
- Any source/control/configuration change or healthy-to-storage-fault
  transition. Admission errors must retain their original meaning, not be
  converted into a fallback disposition.
- Late cleanup: `_settle_original` preserves an already-unknown attempt
  status (`models.py:1008`), even if the underlying result was otherwise
  usable. This deliberate uncertainty is not erased by retirement.

## Reuse And Remaining Work

Reuse `StoppedCompactionExchange`'s owner retention and preparation/retry
checks, but add a separate failed-result evidence path. Do not widen its
accepted `_facts` predicate or catch its rejection as proof of failure.
`ModelRetryService._facts/_prior/_history` already provide full prior retry
receipt verification (`runtime/model_retry.py:94`, `:153`, `:187`).

`gateway._verify_result` (`models.py:929`) verifies bounded attempt envelopes,
registered response bytes and continuation. For incomplete results it does
not structurally prove provider failure evidence; add the narrow evidence
decoder/classifier before using a response-rejection disposition. Provider
evidence is written before decoding (`providers.py:362`, `:383`), and generic
tool rejection is implemented at `generic_providers.py:120`.

`gateway._current(..., starting=True)` (`models.py:337`) preserves current
admission/source checks. `gateway.quiescence_check` (`:275`) additionally
proves original local task ownership and every retained attempt's retirement,
but is not a replacement for the exact named attempt/result binding.

Migration40 keeps original attempt identity/result and retirement immutable
(`0040_compactor_preparation.sql:499`, `:507`, `:518`) and verifies retirement
ownership (`:678`). Durable fallback must retain the original attempt/result,
retirement and source hashes, preserve charges/ordinal, and suppress only the
explicit same-source selection. No refund, new step, graph route, or send
authority follows from this analysis.

All read commands have ended. One exploratory `rg` named nonexistent
`infrastructure/models/transport.py`; the actual SDK source was subsequently
read. No test result or dynamic reproduction is claimed.
