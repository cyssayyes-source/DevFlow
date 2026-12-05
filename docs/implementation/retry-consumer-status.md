# A Retry-After Consumer

Implemented against B producer/codec commit `7807b71` on 2026-12-06. Changes are
limited to `runtime/models.py`, `tests/runtime/test_model_retry_advice.py`, and
this document. No schema release, public API, migration, timer loop or paid model
request is included. A root independently reviewed evidence binding and reran
four critical consumer cases (21.167 s, no skips); normal-import nonincremental
strict mypy passed. No concrete issue remained in that review.

## Behavior

For a failed `MODEL_RATE_LIMITED` or `MODEL_SERVICE_ERROR` result, the Gateway
reads the registered original response outside the business UoW. Only a JSON
document whose top-level codec is `devflow.model-retry.v1` enters B's strict
`decode_retry_advice`. That decoder checks the 4 KiB bound, canonical bytes,
restricted classification, exact response hash/size, original request hash,
Run/step/attempt/request/epoch/profile, and compatible HTTP/error fields.

An existing error response or partial-stream evidence with another codec, or an
opaque legacy body, remains ordinary response evidence. It does not become a
retry hint and retains the existing error/retry behavior. Missing or rejected HTTP
headers produce no hint in B's SDK transport; they do not turn a valid no-hint
rate-limit result into `MODEL_RESULT_INVALID`. A recognized retry document that
fails verification uses the existing invalid-result path, which cannot schedule a
retry. Foreign, unregistered or hash/size-mismatched references remain rejected.

The Gateway detaches the Provider-owned result before asynchronous verification,
so a Provider's later mutation cannot swap the response associated with a verified
hint. Settlement still rechecks the exact persisted attempt request and registered
artifact facts in its UoW; no artifact read was moved into that transaction.

For an already eligible retry, the original settlement now persists:

```text
retry_at = max(settlement_utc + existing_jitter,
               verified_received_at + verified_delay_seconds)
```

This uses B's trusted local reception time, not the server `Date` header or a new
cleanup timestamp. The existing conservative active-time debit includes the
effective remaining backoff. Provider cleanup that has already consumed the hint
does not restart its full delay; the existing jitter remains a lower bound.
Reconstructed Gateways read the original persisted retry time and reference.

Advice does not create an attempt or authorize another dispatch. Existing source,
pause/cancel, health, deadline, ownership, retirement and budget checks remain in
place. Superseded or locally stopped results retain their valid original advice
and usage evidence without a retry. Late cleanup preserves an unknown attempt's
status and cannot reopen it.

## Verification

The first new-suite run had 13 passing cases and four SDK test errors in 43.232 s.
Those four tests directly called the Gateway after the original graph driver had
stopped; the real checkpoint guard correctly rejected that unsupported test entry.
The tests now run the request through the actual `GraphCoordinator` and production
RunGraph, preserving checkpoint verification. No production guard was relaxed.

Final checks:

- `python -m unittest tests.runtime.test_model_retry_advice -v`: 18 passed in
  51.507 s, no skips. Includes real SQLite/artifact registration; long/zero/expired
  advice; elapsed cleanup; no hint; old response evidence; invalid binding,
  canonical bytes, size/hash, unregistered and foreign artifacts; result mutation;
  reads outside UoW; restart; pause/attempt limits; source/local stop; unknown late
  cleanup. Actual generic OpenAI nonstream and DeepSeek streaming SDK consumers
  use HTTP-date and invalid-header responses through the production runtime.
- `python -m unittest tests.runtime.test_models tests.models.test_retry_advice
  tests.models.test_gateway_integration -v`: 52 passed in 67.820 s, no skips.
  Existing Gateway, both Provider protocols, SDK producer/codec and original
  dual-store integration cases remain passing.
- `python -m mypy --no-incremental backend/src/devflow/runtime/models.py`:
  passed with normal imports and no issues.
- `git diff --check` for changed implementation/test paths: passed.

The focused legacy Gateway fixture supplies explicit source/checkpoint callbacks;
the four generic SDK cases use the production source, dispatch, role configuration
and actual checkpoint path. HTTP responses and clocks are controlled offline test
inputs. This is retry-timing consumption evidence, not old-epoch recovery or a new
global active-time implementation. The new model-retry schema still requires the
separate shared release procedure.
