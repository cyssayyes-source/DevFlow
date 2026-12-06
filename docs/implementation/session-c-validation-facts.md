# C40: Internal Validation Facts

Status: C implementation for A3b consumption, 2026-12-06. This is an internal
observation boundary, not a published schema or a validation-status producer.
No renderer, bootstrap, automatic test execution or business table is connected.

## Files And Constructors

`runtime/ports/validation_facts.py` defines immutable DTOs and fixed internal
versions: `validation-selection.v1`, `validation-canonical-json.v1`, and
`unittest-json.v1`. `EvidenceDocument` stores immutable bytes and computes SHA-256
from those bytes; no independently supplied digest is accepted.

```python
ManifestCollector(
    workspace: WindowsWorkspace, *, selection: ManifestSelection,
    access_guard: FileAccessGuard, checkpoint: Checkpoint,
    limits: ValidationLimits | None = None,
).capture() -> InputManifest
validate_input_manifest(manifest, *, limits=None) -> None

PythonEnvironmentCollector(
    *, selection: EnvironmentSelection, limits: ValidationLimits | None = None,
).capture_current() -> EnvironmentFacts
environment_from_document(document: EvidenceDocument, *, limits=None) -> EnvironmentFacts
verify_environment(facts, *, limits=None) -> None

new_report_request(
    *, call_id: str, report_directory: str, start_directory: str,
    top_level_directory: str, environment: EnvironmentSelection,
    pattern: str = "test*.py",
) -> ReportRequest
report_argv(executable: str, root: str, request: ReportRequest, *, limits=None) -> tuple[str, ...]

ValidationEvidenceCollector(
    workspace: WindowsWorkspace, *, access_guard: FileAccessGuard,
    checkpoint: Checkpoint, limits: ValidationLimits | None = None,
)
collector.begin(
    *, workspace: ExecutionWorkspace, capabilities: ExecutionCapabilities,
    spec: ExecutionSpec, reservation: ExecutionReservation, request: ReportRequest,
    pre_manifest: InputManifest, pre_environment: EnvironmentFacts,
) -> ValidationCapture
collector.observe_manifest(capture, manifest) -> None
collector.record_interference(capture, *, reason: str, paths: tuple[str, ...]) -> None
collector.finish(
    capture, *, identity: ProcessIdentity, facts: ProcessFacts,
    post_manifest: InputManifest, post_environment: EnvironmentFacts,
) -> ValidationEvidence
```

Implementations are `tools/input_manifest.py`, `validation_environment.py`,
`validation_evidence.py`, and the shared `validation_documents.py`. The collector
is a single-call trusted instance; capture reconstruction or reuse after finish
is refused. It never starts a process, creates a reservation, approves a command,
registers an artifact or decides passed/failed applicability.

## Input Selection And Interference

`ManifestSelection(scope_id, roots, required_files=(), excluded_roots=())` uses
sorted, unique, exact relative paths and fixed recursive-all selection. Required
files can extend the explicitly listed roots, including an exact-file-only
selection. Exclusions are explicit prefixes within recursive roots. Traversal,
case aliases, overlapping roots/exclusions and excluded required inputs refuse.
There is no Git filter or implicit gitignore: untracked input bytes are included.

Each capture uses bounded directory inventories and original Windows identity
reads in two samples. Entries retain present/absent/unknown, raw byte hash/length,
identity and modification metadata; absent and empty are distinct. The full
document includes both samples, coverage, uncertainty, detected changes and
explicit nonatomic/transient-change limitations. The separate input fingerprint
includes version, complete selection, root identity and current path/existence/
byte facts, excluding observation metadata.

Reuse a ManifestCollector across one validation window. Unreadable paths, denied
access, limits and observed changes remain sticky. Changes detected between
successive captures are retained as well as changes within a capture. A-B-A can
therefore have equal input fingerprints while its full evidence remains changed
and incomplete. Trusted external detector facts can also be added to the evidence
collector; they cannot be erased by matching final hashes. Unobserved temporary
changes remain possible without a stronger filesystem observation mechanism.

Default bounds are 2,000 entries/cases, depth 32, 8 MiB per file, 64 MiB aggregate
reads, 4 MiB document and 128 selected distributions. Hard document/complexity
limits reject a capture; they never truncate it into complete coverage. Individual
read/scan limits produce explicit incomplete facts when a bounded document can
still be formed. Cancellation callbacks can abort reads without returning success.

## Actual Environment

`EnvironmentSelection(distributions=(), environment_names=(), configuration=())`
is trusted configuration. Environment names come from a fixed nonsecret allowlist;
configuration rejects secret-like names. Values are not read from an arbitrary
environment dump. Details are restricted evidence, not display projections.

The current process records its actual PID/creation FILETIME/local scope, Python
executable and base executable bytes, version/implementation, flags, sys.path,
site directories, venv prefixes, cwd and selected environment/configuration.
The unittest source files are hashed. Selected installed distributions use
METADATA/RECORD and actual installed file bytes, validating recorded hashes and
sizes. Metadata versions alone and lockfiles do not establish installation facts.
Missing, duplicate, editable, outside-root, linked, changing or incomplete installs
remain uncertain. Omitted distributions and startup/native/cached-code limitations
are explicit; selection does not mean all dependencies were verified.

Full observation documents include sticky uncertainty and process identity.
Stable environment fingerprints exclude process identity and sticky history.
Restored bytes can regain the original fingerprint while the historical change
remains in the observation document. Metadata changes between inventory and the
RECORD-backed file read are detected, including a concurrently refreshed RECORD.

The parent's environment does not attest to the test child. The report carries
actual before/after child environments, which must match the original process
PID/FILETIME, local scope, executable hash and requested selection. Flags, import
paths, site, venv, cwd, selected variables/configuration and installed bytes remain
part of the fingerprint. Differences from parent or changes within the child
produce explicit uncertainty. A must establish the actual expected child
environment before any future applicability decision.

Current host limitation: some uv Python paths pass through a reparse point.
Existing WindowsWorkspace restrictions produce FILE_UNVERIFIED/TOOL_FILES_UNVERIFIED
instead of weakening file checks. The actual supervised integration uses a private
temporary copy of the real interpreter, avoiding a venv PID redirector; this is
a test fixture, not a rebuilt desktop distribution.

## Report And Process Binding

The command builder returns an argv for A to authorize through the existing
ExecutionSpec/reservation/Gateway path. It uses the explicit module
`python -B -m devflow.tools.unittest_runner` with report path, nonce, call,
discovery scope/pattern and bounds. No command is executed by building it.
The report path uses a new 256-bit random nonce and must be explicitly excluded
from input selection. Begin verifies that the exact path does not exist and
captures its parent identity plus full trusted runner/interpreter bytes.

The runner exclusively creates the report, writes and fsyncs a canonical start
line before discovering/importing tests, then writes and fsyncs a canonical finish
line on the same file object. Both lines carry the profile/canonical version,
nonce and call; runner digest, actual `sys.orig_argv`, cwd and before/after child
environment bind the execution. No existing file is overwritten. Per-test facts
preserve success, failure, error, skipped, expected failure and unexpected success;
subtest failures/errors remain distinct events. Repeated test IDs need explicit,
contiguous execution ordinals. Counts must agree exactly with the case events.

`parse_unittest_report(content: bytes, *, limits=None) -> UnittestReport` rejects
duplicate JSON keys, unknown fields, noncanonical data, floats/bools for integer
facts, mismatched lines, truncation, zero cases, invalid outcomes and count/ordinal
conflicts. Standard-library unittest performs execution; standard JSON parsing
plus existing bounded canonical helpers validates the report. No dependency was
added. Class/module setup errors with no started TestCase currently leave an
incomplete report and return exit 2; the profile does not invent a testsRun count.

Finish requires the original capture, full spec/reservation/workspace/backend
binding, original process identity, and stop/tree/writer facts before reading the
report. An unknown stop leaves the report unread. It validates parent identity,
nonce/call, exact original argv/cwd, runner/interpreter hashes, timestamps and
actual child identity/environment. Wrong or malformed bounded bytes are retained
as `report_document` with reasons, without a verified report. Exit-code conflicts,
truncated process output and interruptions remain uncertainty. Exit zero and a
success string cannot produce a parsed complete test report or `passed`.

All reports, executable bytes, environment details and raw stdout/stderr remain
restricted materials. This is controlled_local: tests can monkeypatch their own
process, replace output or forge JSON. The nonce and bindings prevent accidental
stale/mixed use; they are not hostile-code attestation. Only A's registered trusted
producer may supply these facts. Model JSON is never a producer endpoint.

## Review And Verification

The independent read-only integration review found two P2 defects before commit:
metadata changing between inventory and installed-file reads, and insufficient
validation of initial manifest entries. Both were fixed with dedicated regression
cases. Root review also added cross-capture A-B-A history, separated environment
fingerprints from sticky history, and bounded reads against remaining byte budget.

Commands from repository root:

```powershell
.venv/Scripts/python.exe -m unittest tests.tools.test_input_manifest tests.tools.test_validation_environment tests.tools.test_unittest_report tests.tools.test_validation_evidence -q
.venv/Scripts/python.exe -m mypy backend/src/devflow/runtime/ports/validation_facts.py backend/src/devflow/tools/validation_documents.py backend/src/devflow/tools/input_manifest.py backend/src/devflow/tools/validation_environment.py backend/src/devflow/tools/unittest_runner.py backend/src/devflow/tools/unittest_report.py backend/src/devflow/tools/validation_evidence.py
```

Final combined verification: all 43 tests passed in 46.412s without skips
(12 manifest, 10 environment, 12 report and 9 actual Windows Job integration).
Strict mypy passed for all seven production modules. Focused staged whitespace
checks passed. All test-owned children and command sessions exited.

The real Windows integration uses WindowsExecutionBackend/ForegroundProcessTool
with a test-owned committed-reservation verifier, not A's production ledger. It
tests actual approved Job execution, complete child report and precise identity,
failed cases, original raw bytes, foreign nonce, forged capture, old reports,
unchanged hashes after observed writes, unknown stop and real barrier-triggered
cancellation. These are component results, not public control, machine passed,
production Agent validation or repeated G3 evidence.

## A Handoff Obligations

A creates/approves the original spec and request, preserves pre-execution facts,
registers restricted original bytes and exact call/source/strategy, and compares
the transaction basis on result publication. A owns necessary scopes, relevant
dependency/configuration coverage, guidance revisions, rerun/supersession and
current applicability. Root/job facts and parsed tests alone cannot grant Run
success or claim release. The internal DTO has no passed/failed applicability
field. A's validation ledger/producer remains the next integration step.
