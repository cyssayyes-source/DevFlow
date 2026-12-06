# Validation Ledger Integration

No public route, bootstrap activation, machine passed, Agent acceptance or
dependency changes. This is an internal producer and ledger integration only.

## Internal Construction

```python
validation = ValidationJournal(scheduler, store, artifact_limits=ValidationArtifactLimits())
process = ProcessJournal(scheduler, runs, metadata, store, binding=binding,
    backend_factory=backend_factory, validation=validation)
gateway = ReadOnlyToolGateway(scheduler, runs, metadata, store, bindings=(), process=process)
request = ValidationRequest(executable=trusted_python_path,
    selection=ManifestSelection("unit-tests", (".",), excluded_roots=("reports",)),
    environment=EnvironmentSelection(), requirements_ref=registered_raw_requirements,
    report_directory="reports")
prepared = gateway.prepare_validation(identity, call_id, tool, request,
    based_input_seq=sequence, context_revision=revision, source_ref=registered_raw_source)
gateway.plan(prepared)
# Consume the exact original ProcessJournal/HumanWaitService approval.
result = await gateway.execute(prepared)
# Only after post-execution persistence failure, on the original gateway:
result = await gateway.retry_validation_settlement(identity, call_id)
```

Production types are in `runtime/validation_records.py`. All constructors and
methods above are trusted composition capabilities, not caller-supplied tool
arguments or model/renderer endpoints. The application must select the runner,
interpreter, requirements, input scope, exclusions and environment coverage.

The three append-only tables are defined in `0030_validation_records.sql`.
Report nonce/path/options and argv are generated before process preparation and
approval. The original durable request is reused. After the common reservation
commits, one owned capture runs, then a second original-reservation transaction
registers pre-execution evidence. Physical startup verifies this exact capture.
Post-collection runs after the executor deadline wrapper but before the common
result transaction and remains inside the Gateway's owned task.

The C collector is single use. Candidate bytes and publications stay with the
original owner across result transaction failure; retry does not call the process
or collector again. New owners cannot supply this capability. A lost owner or
irrecoverable evidence publication remains a recovery boundary.

All results are `inconclusive`; raw physical observations, effective process
outcome, disposal, parsed report counts, uncertainty and current input watermarks
are separate. The parent environment is not automatically the child environment.
Sampling is non-atomic; controlled-local test code can alter its own report.
No report text or zero exit code grants current validation or acceptance.

Validation publications use independent fixed count, document and total limits.
The existing ToolDefinition limits are unchanged. Original runner/interpreter,
input/environment documents, reports and process bytes are restricted material.

The profile requires at least 64 KiB per collector document and capacity for its
18-document complete closure. Before physical dispatch it reserves the actual
seven pre documents plus eleven maximum-sized post documents against the fixed
total quota. Insufficient count or aggregate capacity becomes a never-started
disposition. Child environment fingerprints have their own registered original
documents. A same-scope rerun compares the entire canonical input selection,
including roots, exact required files, exclusions and selection version.

Disposal or executor unknown leaves the report unread, even if the separately
retained physical process observation recorded stopped/success. A malformed
bounded report is retained only when effective stop is verified. Post collection
errors retain physical result and an incomplete validation observation. Successful
collection candidates are cached before artifact publication, so publication and
final-transaction retries cannot sample the workspace or call C finish again.

Each journal retains at most 1024 request preparations and 128 original captures.
Settled or durably never-started calls release their in-memory candidates.
Storage failures after reservation deliberately retain original capture evidence
and block ordinary replay; loss of that owner remains a recovery boundary. The
settlement retry only publishes the original owner candidate and never reopens
its stopped execution gate.

## Verification

The actual Windows/HITL integration suite passed all 15 tests in 133.826 seconds
without skips. It covers original approval and pre-start persistence, failed and
malformed reports, unknown/disposal gates, physical cancellation, post-worker
drain, result rollback and artifact retry, foreign Run requirements, source
revocation, changed publishers and impossible count/aggregate quotas. The
original process gateway suite also passed all 18 tests in 96.880 seconds.

Final focused checks after exact-scope, child-fingerprint and cached publication
assertions passed all four tests in 48.107 seconds. Normal-import, nonincremental
strict mypy passed for all three modified/new production modules. No test-owned
command sessions remain active.

Root independent verification repeated all 15 actual Windows/HITL cases in
138.685 seconds without skips. The root strict check passed 72 source entries;
32 backup-verifier and two architecture regressions passed in 24.029 seconds
against the new schema. The manifest now records business schema 30. No public
validation wire format, production control capability or passed decision changed.
