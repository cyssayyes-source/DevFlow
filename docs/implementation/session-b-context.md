# B0/B3 context component handoff

Date: 2026-12-05. Status: independently validated candidate domain interface;
not a published cross-domain release or integrated RunManager capability.

## Files and ownership

- `backend/src/devflow/runtime/ports/context.py`: ordinary Python value objects
  and the deterministic builder/meter ports owned by B.
- `backend/src/devflow/context/builder.py`: source checks, canonical assembly,
  bounded selection and whole-unit omission, frozen tool exposure, and Session
  history selection.
- `backend/src/devflow/context/meter.py`: fixed-profile request byte measurement
  and explicit conservative token estimates for the frozen v2 Provider boundary.
- `tests/context/test_builder.py`, `tests/context/test_meter.py`: component and
  actual SDK serialization parity tests.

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

RequestMeter is mandatory and has no implicit production policy. The
`FrozenV2RequestMeter` uses the same Provider `project_request` and wire projection
as dispatch. Already authorized continuation and raw SSE artifacts are preloaded
by the caller; the Provider checks hashes, profile/source binding and replay
integrity without artifact reads or credential resolution during measurement.
SDK framing, streaming options, full tool definitions and opaque continuation
are included in the exact projected HTTP JSON byte count.

Its explicit `ByteEstimatePolicy` binds the complete profile hash, counts at
least one token per transmitted UTF-8 byte, and adds positive per-request,
per-message and per-tool overhead allowances. The estimate is always labeled
`estimated`; policy and request configuration hashes enter the counter version.
There is no character-divisor shortcut or model-name capacity inference. The
trusted configuration owner must validate the model's capacity/output semantics
and calibrate allowances. These offline tests do not establish a tokenizer bound,
an actual provider capacity guarantee, or a strict cumulative token budget.

This meter accepts only the frozen v2 six-tool identities, supplied separately
from the candidate generic exposure document. A non-actor role cannot carry
execution tools even when that exposure is empty. A populated generic exposure
is explicitly rejected until the corresponding Provider contract is published.
Use the same immutable Provider/schema resolver, output limit and streaming mode
for measurement and dispatch. A must persist the manifest and fixed step inputs;
the meter does not reserve budgets or authorize requests.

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
.\.venv-b\Scripts\python.exe -m unittest discover -s tests/context -v
```

Result: 34 tests passed on Python 3.13 in the existing agent environment.
The suite covers source invalidation without a revision change, expiry,
mandatory overflow, complete tool groups, chronology/deduplication, measured
bytes, frozen role exposure, old-version resolution, formal-result history,
and no continuation across Runs. Request-meter tests capture the actual pinned
OpenAI SDK HTTP body for both profiles, in streaming and non-streaming modes,
including a second request with opaque continuation. They also verify no artifact
or credential I/O during measurement, source tampering rejection, tool/role
restrictions, immutable configuration and mandatory-capacity refusal.

Pending: A/C interface review and machine-schema publication, real artifact
publication and admission races, calibrated real-model capacity profiles,
generic Provider exposure integration, and G1/G2/G3 evidence.
No real model requests or paid calls were executed. Model compaction remains
disabled; no B6/B7 capability is claimed.

## Generic Context V2

The independent `context.v2` boundary uses `GenericContextBuilder` from
`context/builder_v2.py` and the `context/documents_v2.py` codec. It accepts the
same supplied ContextUnit, SourceVersion, capacity and meter inputs, plus a
constructor-bound `tool_exposure_ref`. Its input bundle is model.v2; its assembly
and manifest are context.v2. The fixed catalog, exposure reference and digest
must agree across all three artifacts and the actual Provider. Do not pass these
documents to the frozen context-v1 or six-tool model validators.

Runtime must publish and authorize the exposure first, then preload its tool
material and historical continuation bytes into the matching generic Provider
and GenericRequestMeter. Construction, selection and measurement do not read
artifacts, acquire credentials, publish results or make requests. Same-Run
assistant history retains its original continuation and complete tool groups,
including when the new role exposes no execution tools.

For an authorized cross-Run result, use `runtime/ports/context_v2.py`:

- `HistoricalRunResult` requires source_run_id/source_run_status, formal result
  message ID, original message ID/version/hash, Session/Workspace, SourceVersion
  and complete content. Status is succeeded, failed or cancelled; message status
  must be final and usage class run_result.
- formal_result_message_id equals message_id and source.source_id;
  message_version equals source.version. message_sha256 and source.sha256 both
  cover the exact UTF-8 content bytes. A confirmed this agrees with its existing
  source projection and differs from the containing input snapshot hash.
- `historical_result_unit(...)` checks scope, hash and current source validity,
  then returns optional explicitly marked history data. It creates no assistant
  continuation, source_input_entry_id, tool call or tool result. Runtime still
  verifies formal-result ownership/terminal facts and supplies the unchanged
  source in the builder's authoritative snapshot.

`contracts/fixtures/context-v2/` contains codec examples and rejection cases.
The 74 context tests cover old/new rejection, whole-group trimming, immutable
exposure, source invalidation, historical failed/cancelled status and actual SDK
byte parity after Provider reconstruction. New domains require A's consumer
review and release baseline; model compaction and indexes remain disabled.

## Round 99: Oversized Atomic Replay Units

The B62 trimming rule handled an oversized union when every individual unit
fit the wire bound. B99 reproduced a remaining case: one optional ContextUnit
containing two complete, individually valid tool replay groups expanded past
8 MiB through original DeepSeek reasoning material. The compact bundle fit,
and the mandatory goal alone fit, but per-unit measurement raised before that
optional unit could be omitted. The extended actual SDK/MockTransport regression
failed in 36.544s at builder.py's per-unit measurement before the correction.

Both request meters now complete Provider replay validation and count the whole
projected JSON with the original HTTP encoding options. They retain only the
current encoded scalar, not a full expanded wire copy. JSON types, nesting,
Unicode, finite numbers and projected history are checked before reporting a
ValidatedRequestOverflow carrying the original profile's measurement. The
builder validates that measurement and may discard the entire optional unit.
Ordinary capacity errors are not proof of valid replay and remain failures;
mandatory overflow also remains a failure. The 8 MiB wire and all existing
candidate/capacity bounds remain, with no partial replay or hidden truncation.

The permanent regression covers separate and combined units, deterministic
omission, missing or modified originals from either group, and mandatory
overflow in both arrangements. Focused tests also cover both meters with an
oversized prefix followed by invalid JSON, a missing history, wrong-profile
measurements and an uncertified capacity error. Successful wire byte counts,
counter identities and published context schemas are unchanged. A narrow
independent static review found no definite blocker; it did not run tests or
claim wider integration acceptance. Final verification is recorded in B's
Round 99 progress entry.
