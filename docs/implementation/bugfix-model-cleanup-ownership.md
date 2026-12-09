# Model Cleanup Ownership After State-Write Failure

Date: 2026-12-09. Bounded A1/A2 follow-up found while verifying A-BUG-013's
retained request worker. This does not establish the cause of the original A108
ten-second synchronous interval. The reporter-owned intake is unchanged.

## Reproduced Defects

When request or Provider cleanup exceeded the retirement wait, ModelGateway
attempted to persist `unknown` before registering its late-cleanup task. If that
SQLite write failed, the original runner exited before another Gateway-owned
task retained cleanup. Capture could report idle while the Provider was still
open, health stayed healthy and no owner completed later retirement/accounting.

The reproduction uses a real SQLite trigger on the private fixture database:

```sql
CREATE TRIGGER refuse_unknown BEFORE UPDATE OF status ON model_attempts
WHEN NEW.status='unknown'
BEGIN SELECT RAISE(ABORT,'original unknown write failed'); END
```

The trigger refuses the transition transactionally, so the prior `reserved` or
`requesting` state, absent result and absent retirement remain the durable facts.
The tests retain the original Provider behind its actual close event and join
the original tasks. Recovery cases remove the trigger before releasing closure;
the persistent-fault case retains it through closure and the late marker retry.
This is a controlled SQLite abort, not evidence of a physical disk failure.

The initial two-case invocation failed in 4.410s with six failed assertions:
health remained healthy, capture did not report busy and subsequent cleanup
could not establish retirement. The sent case established the ownership loss.
The unsent case initially contained a second, earlier legacy-protocol defect.

After the first ownership correction, sent cleanup passed but unsent cleanup
still failed (three cases in 4.779s, four failed assertions). A separate regression
without the trigger then failed in 2.013s with `KeyError: 'role'`. Exception
classification in `_execute` directly read `request['step']['role']`, which is
absent from the legacy `modules.v2` request. That second exception prevented the
allocated original Provider from entering closure at all. It is distinct from
the failed unknown-state write and was not counted as corrected by the first
candidate.

## Correction

Both sent and unsent branches now register their original late-cleanup task
before attempting the unknown-state transaction. The SQL error still propagates;
it cannot discard the Gateway's task ownership. Storage errors while marking
unknown fault health with `MODEL_ATTEMPT_STATE_STORAGE_FAILED` and stop admission
through the existing handlers. An existing storage-fault reason is preserved.
No state-write exception is converted into a successful durable transition.

After original request and Provider closure actually finish, late cleanup retries
the unknown marker before settling fees/retirement. If storage is available again,
the original attempt becomes durably unknown and receives its original retirement
record. It cannot adopt a response or gain a retry receipt. If writing still fails,
the exception propagates and retirement/accounting remain unresolved. No resource
closure is fabricated and no replacement request is issued.

Legacy exception classification now treats the absent role as the legacy envelope
it is. Existing protocol validation is unchanged. Ordinary Provider-check rejection
closes the allocated Provider, records the original unsent retirement and charges
zero; it no longer becomes a `KeyError` requiring recovery.

## Verification

Commands use `.venv/Scripts/python.exe` with `PYTHONPATH=backend/src;.`. All
Provider/SDK transports are offline; no user credential or paid endpoint is used.

| Invocation | Result |
| --- | --- |
| Sent/unsent unknown-write refusal, prior fault-reason preservation and ordinary legacy Provider rejection | 4 passed in 9.315s, no skips. |
| `tests.runtime.test_models_v2.GenericGatewayTests.test_unknown_write_failure_retains_original_measurement_worker` | 1 passed in 20.685s, no skips. |
| Four legacy cases above plus persistent unknown-write refusal | 5 passed in 7.358s, no skips. |
| `-m unittest tests.runtime.test_models tests.runtime.test_models_v2 -v` | 56 passed in 221.569s, no skips. Loaded before the persistent-fault case was added. |
| `-m mypy --no-incremental backend/src/devflow/runtime/models.py` | Strict normal-import check passed for one module. |
| Scoped whitespace checks, including both new evidence documents | Passed. |

Exact four-case selectors:

```text
tests.runtime.test_models.ModelGatewayTests.test_unknown_write_failure_retains_sent_provider_cleanup
tests.runtime.test_models.ModelGatewayTests.test_unknown_write_failure_retains_unsent_provider_cleanup
tests.runtime.test_models.ModelGatewayTests.test_unknown_write_failure_preserves_existing_fault_reason
tests.runtime.test_models.ModelGatewayTests.test_legacy_provider_rejection_closes_original_before_retirement
```

The sent/unsent cases require capture to stay busy and the full reservation to
remain held while original closure is blocked. Once the trigger is removed and
cleanup finishes, they require exactly one original retirement, durable unknown
status, no adoption/retry, and charges of 27 fixture tokens or zero for the unsent
case. The prior-reason case keeps `ORIGINAL_STORAGE_FAULT` throughout.

The actual worker regression uses the real paired dispatch, original measurement
and thread task. Both five-second product waits remain unchanged. A real unknown
write refusal occurs while the worker and original close task are still pending.
The original runner reports SQLite's error, but capture/drain still see live work,
credentials and HTTP remain untouched, and the reservation stays held. After
removing the trigger and releasing/joining the worker, exactly one retirement is
recorded with the original `MODEL_TIMEOUT`; unknown status, conservative charge
and no-retry/no-adoption behavior remain. Its twenty-second barrier safeguard and
fifteen-second observer wait are test cleanup bounds, not changed product gates.

The additional permanent-fault selector is:

```text
tests.runtime.test_models.ModelGatewayTests.test_persistent_unknown_write_failure_does_not_retire_closed_provider
```

It requires actual Provider closure while the trigger still rejects the late
unknown marker. Cleanup reports the original SQLite error; health stays faulted,
drain refuses completion and all 150 reserved tokens remain held. The attempt
stays `requesting` with no result, retirement, or usage evidence. Removing the
trigger afterward only cleans the fixture; the test claims no automatic recovery.

Together the two-module run and the additional permanent-fault case cover 57
distinct passing cases. Repeated focused runs are not added to that count.
All commands finished. The correction remains uncommitted. No other chat was
messaged and the intake is unchanged. A-BUG-013's original A108 timing root cause remains open.
Final source hashes, superseding the corresponding earlier evidence rows:

| File | SHA-256 |
| --- | --- |
| `backend/src/devflow/runtime/models.py` | `26D9CC8247A4CE1778234FDF98DD2E1FD9C295A42143B3AD1A968E2C8087D2E5` |
| `tests/runtime/test_models.py` | `62E956C63DB8CD92E33B1438599FFD017BD4C24CC1AD2CD63B59AF6748C88378` |
| `tests/runtime/test_models_v2.py` | `81F63EE3BD63E97486E757C0115626F28E3277099FA1E846D9816B59AB1D556C` |
