# Foreground process fact validation (Round 44)

The C-owned foreground tool now validates adapter capabilities, identities,
observations and output with the existing tools-v2 execution codec before using
them as process facts. The capability's backend identity is fixed when the tool
is constructed. No schema, dependency, authorization or public capability changed.

## Reproduced Defect

The previous implementation compared exit_code and active_processes with integer
zero without validating their types. A controlled backend returning False for
both produced ProcessFacts(outcome="succeeded"). This was directly reproduced
before the fix. The released contract already requires exact integer fields.
Truthy nonboolean stop flags and an invalid truncated value had similar unchecked
paths; a different backend_id was not included in the start identity comparison.

## Corrected Boundary

Only a valid, same-backend, same-invocation start identity becomes the owned
identity. An invalid start response triggers cleanup through the original
reservation, so it cannot redirect the stop call. A verified cleanup result may
retain real stopped/output facts, but the original identity error remains failed.

Every inspect/stop observation is validated before replacing the last known
observation. A reservation cleanup result must also match the original invocation
and backend. Invalid or foreign observations cannot become retained stop evidence.
If cleanup cannot establish valid facts, the outcome remains unknown.

Collected bytes are checked against the exact spec quota before wire encoding.
The existing codec then checks the complete output, including exact types,
identity and stopped-state constraints. Invalid output is neither exposed as raw
bytes nor counted as success. A valid last observation may be retained separately
from an unknown collection outcome.

## Verification

`tests/tools/test_process_boundary.py` covers malformed integer/boolean facts,
invalid and oversized output, wrong-backend and malformed start identities,
foreign reservation cleanup and a changed collected identity. The controlled
backend does not launch a process.

The actual Windows test starts a long-lived process and replaces only the returned
backend_id. It proves that original-reservation cleanup reaches the original
identity, stops the Job tree, drains writers and returns failed with the identity
error. Existing real cancellation, timeout, output bounds and Git/index preservation
also pass. The 20 component tests passed in 5.792 seconds without skips; the
production module passed nonincremental strict mypy.

All 26 shared runtime execution/validation cases passed in 210.086 seconds without
skips, covering both backend factories through real approval, budget supervision,
unknown retirement, validation collection and original-candidate settlement.
All command sessions and test-owned children exited. Focused diff checks passed.

```powershell
.venv/Scripts/python.exe -m unittest tests.tools.test_process_boundary tests.tools.test_process -q
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_execution tests.adapter_contracts.test_runtime_validation -q
.venv/Scripts/python.exe -m mypy --no-incremental backend/src/devflow/tools/process.py
```

This boundary does not establish Run completion, current validation applicability,
installed desktop shutdown or fixed-build G3 acceptance. Existing unknown outcomes
continue to require the runtime's original-owner retirement checks.
