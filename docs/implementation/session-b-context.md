# B0/B3 context component handoff

Date: 2026-12-05. Status: independently validated candidate domain interface;
not a published cross-domain release or integrated RunManager capability.

## Files and ownership

- `backend/src/devflow/runtime/ports/context.py`: ordinary Python value objects
  and the deterministic builder/meter ports owned by B.
- `backend/src/devflow/context/builder.py`: source checks, canonical assembly,
  bounded selection and whole-unit omission, frozen tool exposure, and Session
  history selection.
- `tests/context/test_builder.py`: focused component tests.

Existing v2 ModelInputBundle/ModelMessage/ModelProfile documents are reused and
validated through `contracts.modules_v2`; no frozen schema or release baseline
is changed. SourceGuard, manifest, exposure, and assembly envelope remain
candidate domain interfaces pending A/C consumer review and publication.

## Guarantees and integration obligations

The builder receives authorized snapshots. It performs no workspace reads,
artifact reads, network requests, model calls, business writes, or implicit
summaries. It validates each atomic replay unit and the final bundle using the
existing model protocol, preserves original message order, and only removes
whole optional units. Repeated identical source/unit pairs are deduplicated;
mandatory quotations are retained. Mandatory overflow raises
`CONTEXT_LIMIT_EXCEEDED` without truncation or model dispatch.

The manifest includes selected source versions and validity digest, omitted
unit IDs/reasons, unit hashes, fixed exposure hash, capacity, counter version,
and measurement quality. SourceGuard checks the exact Run/workspace/epoch/input
basis and current source version, hash, validity, status, and expiry. Equality
with server time is expired. This check is independent of context_revision.
A must acquire fresh source facts and invoke it at request reservation,
response adoption, plan publication, and tool admission, alongside A's own
transactional state and authorization checks.

Only actor may expose execution tools. Supplied provider names must be ASCII
and collision free. Exposure entries bind exact ToolRef definition digests and
schema references; response resolution uses its original immutable snapshot.
C remains responsible for catalog membership, availability, original schema
validation, safe provider schema projection, and definition artifact integrity.
The context component never infers those facts from a tool description.

`PreparedContext.input_bytes/input_sha256` are the unchanged v2 bundle body.
`assembly_bytes/assembly_sha256` cover that bundle plus the candidate exposure
document; the manifest binds both hashes. A must publish these bytes through
its immutable ArtifactStore before a model step can use them. The frozen v2
Provider boundary currently consumes only its existing six-tool format; the
candidate generic exposure is deliberately not injected into that old shape.

RequestMeter is mandatory and has no production default. It must deterministically
measure the final provider request, including tool definitions, raw continuation,
and provider framing, using already supplied data. Estimated counts must be
conservative, bound to the fixed profile, and labeled estimated. Both measured
tokens and actual projected request bytes are checked. Unit tests use an explicit
fixture meter; they do not prove tokenizer or real model capacity compatibility.

Cross-Run history includes only authoritative result_message_id assistant
messages marked run_result and explicitly persistent user constraints. Applied
input evidence is additionally required for guidance/answer messages. Process,
superseded, tool groups, and unrequested system history are excluded. Opaque
continuation is removed from historical semantic copies, preserving originals.
Initial snapshot persistence and restoration remain A's responsibility.

## Verification

From the repository root:

```powershell
$env:PYTHONPATH='backend/src'
.\.venv-contracts\Scripts\python.exe -m unittest discover -s tests/context -v
```

Result: 23 tests passed on Python 3.13 in the existing contracts environment.
The suite covers source invalidation without a revision change, expiry,
mandatory overflow, complete tool groups, chronology/deduplication, measured
bytes, frozen role exposure, old-version resolution, formal-result history,
and no continuation across Runs.

Pending: A/C interface review and machine-schema publication, real artifact
publication and admission races, profile-aware production request meters,
raw continuation sizing, Provider exposure integration, and G1/G2/G3 evidence.
No real model requests or paid calls were executed. Model compaction remains
disabled; no B6/B7 capability is claimed.
