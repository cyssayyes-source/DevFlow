# Independent approval display review

Result: no actionable findings in the reviewed producer, semantic codec and
tests. This review does not enable reference approvals in the desktop consumer.
No production or test files were changed, and no commit was created.

Subsequent C parity review found one additional input: a bare newline pointer
could pass Python's schema end-anchor and be treated as a root child. Root fixed
the semantic codec to require `/` for every non-root pointer and added rejection
plus a positive `/\n` object-key case. This preserves legal control characters
in keys. The earlier independent result above predates that consumer finding.
The same C review also noted float lexemes that Python rounds before validation.
Root added a parse-float Decimal roundtrip guard and underflow/precision-loss
negative cases, retaining equivalent safe decimal/exponent spellings. Producer
requires canonical original argument bytes. These consumer fixes were followed
by nine focused producer/contract checks and strict typing.

## Reviewed scope

- `backend/src/devflow/runtime/approval_display.py`
- `contracts/approval_display_v1.py`
- `contracts/schemas/approval-display-v1/display.schema.json`
- `tests/runtime/test_approval_display.py`
- `contracts/tests/test_approval_display_v1.py`
- `tests/integration/test_approval_display.py`

Related artifact registration, canonical argument encoding and the frozen
ArgumentReview definition were inspected to check the actual boundaries.

## Evidence

The existing focused suite passed: 8 tests, no skips, including the real Windows
patch write through the persistent nested Human graph and both SQLite stores:

```powershell
.venv\Scripts\python.exe -m unittest tests.runtime.test_approval_display contracts.tests.test_approval_display_v1 tests.integration.test_approval_display -q
```

An additional read-only script exercised 11 cases against isolated real artifact
and SQLite stores. All passed, and temporary state was cleaned up:

- Whole-array, escaped-pointer object and whole-root classification produce one
  redacted marker with no descendant fields or containers.
- A known secret in a nested object key hides the parent object, including the
  escaped pointer that would otherwise reveal the key. A sensitive field whose
  value is an array similarly hides the whole array.
- Original restricted argument bytes remain unchanged in each redaction case.
- A 1024-character pointer fits inline; 1025 and 8192 characters select a complete
  reference. An 8193-character pointer is rejected.
- Canonical input depth 32 is accepted and depth 33 is rejected. The existing
  tool canonicalizer imposes this stricter source limit before the display
  codec's separate depth-64 limit.

The producer validates the complete envelope before selecting inline output
(`approval_display.py:149`). Empty containers force reference output, so they
cannot disappear from the leaf-only inline format (`approval_display.py:155`).
The codec rejects duplicate paths, absent parents, descendants of redacted
fields, missing children, array gaps and non-integer container sizes.

Preparation requires the exact registered restricted tool-argument reference in
the same Run. Registration verifies the process-local publication proof and
rechecks Run, hash, size, classification and source kind inside the caller's UoW
(`approval_display.py:170`). Existing tests cover forged metadata, a different
service issuer, rollback, unregistered sources and cross-Run rejection.

## Boundaries

Redaction correctness assumes the trusted policy supplies the relevant known
secret strings and classified pointers; this component does not claim arbitrary
secret discovery. Inline display follows the frozen leaf-field contract and is
not a reconstruction or execution format. C must still independently verify the
reference envelope, original arguments hash, policy identity and content bytes
before enabling reference approval. This review does not establish that desktop
integration or end-to-end secret-policy configuration is complete.
