# Approval display producer

Root owns this unit. Producer and codec are implemented and verified; no public
approval gate or AgentRuntime production assembly is enabled by this document.

Complete reference encoding, UTF-8 canonical JSON:

```json
{"format":"devflow.approval-display.v1","arguments_hash":"<original sha256>","redaction_policy_version":"<trusted policy id>","complete":true,"containers":[{"path":"","type":"object","size":1}],"fields":[{"path":"/patch","value":{"type":"text","value":"<complete patch>"}}]}
```

Paths are RFC6901 pointers. Containers record every non-redacted object/array,
including empty ones and the root. Fields record every scalar or whole redacted
subtree. Redacted objects/arrays appear as a single typed marker, with no children.
Known secrets in object keys cause the entire parent object to be redacted so
the pointer itself cannot disclose the secret. Text is never truncated.

Inline output uses frozen ArgumentReview only when all values/paths fit and no
empty container would be lost. Otherwise the full envelope is a managed same-Run
projection of the original restricted arguments. Display is never executable
input. Reference approval remains closed until C validates the formal independent
schema, original arguments hash/policy and complete reconstruction.

`ApprovalDisplayService(database, reader, writer, policy=ApprovalRedactionPolicy)`
accepts only exact registered same-Run restricted `tool_arguments`, reads their
bytes and verifies canonical JSON/hash before projecting. Policy is immutable
trusted construction: version, numeric projection rule, known secret strings and
classified JSON pointers. Standard nested credential field names also redact.
`prepare(run_id, arguments_ref)` returns an immutable publication with a private
HMAC proof; `register(tx, prepared, created_at=...)` verifies the proof and actual
source facts, then registers a referenced projection within the caller's UoW.
The returned display dict is defensive; original arguments are never modified.

Formal independent schema and pure codec live at
`contracts/schemas/approval-display-v1/display.schema.json` and
`contracts/approval_display_v1.py`; shared fixture is in
`contracts/fixtures/approval-display-v1/complete.json`. Semantic validation is
required in addition to JSON Schema: unique paths, explicit parent containers,
complete counts and array indices, root object or wholly redacted marker. Every
non-root pointer starts with slash; newline object keys remain legal. JSON floats
that underflow or lose decimal digits are rejected before normal parsing.

Verification: six producer/unit tests and three contract tests pass; one real
Windows integration verifies a >4096-character patch display through actual
HumanWaitService, dual SQLite/checkpoints, original resume consumption and file
write. Independent review also ran11 source/redaction/path-boundary cases.
C parity then found bare-newline pointer and unsafe float lexemes; root corrected
both and added their positive/negative cases. Strict mypy passed for both modules.
The new schema is not yet part of a release baseline; existing frozen files are
unchanged. Production policy acquisition and C approval capability remain separate
composition work, with no default declaration that arbitrary secrets are detected.
