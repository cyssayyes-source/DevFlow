# Validation evidence backup consumer (Round 51)

Date: 2026-12-06 (Asia/Shanghai). These C consumer tests use A's stable cb20b7f
BackupExporter, e7e8864 RuntimeCapture and B's be1179c bounded checkpoint backup.
The final committed source was checked and affected paths rerun after handoff.
No public capability, installed runtime or restore/upgrade mechanism is claimed.

## Consumer coverage

The same `RuntimeValidationAssertions` run over controlled and real Windows
execution backends. They use the original approved validation request, actual
ProcessJournal/ValidationJournal, graph/checkpoint owner and managed supervisor.
Both suites require the actual Windows workspace. Only the Windows execution
backend runs a real test report; controlled exit zero retains REPORT_MISSING.

`test_runtime_export_retains_validation_evidence_after_destination_failure`:

- Runs the original approved validation once and waits for the actual owner to
  become quiescent. The recorded result remains inconclusive and Run not_run.
- Refuses writing the registered validation-result blob at the destination.
  The incomplete pending directory remains without a manifest or final name.
  Source health, original watcher and all compared durable/checkpoint rows stay
  unchanged. This is a destination failure, not a source health failure.
- Retries the same exporter with process start and collector finish forbidden.
  Actual publication succeeds; wait and Gateway result reuse add no execution.
- Independently invokes verify_backup. Every validation document's copied bytes,
  hash, size, restricted_raw classification and Run ownership match the original.
  Compared business tables and all checkpoint/write rows match the live source;
  foreign-key checks and manifest counts pass. The failed pending directory is
  preserved beside exactly one final backup, and the original watcher remains.

The two existing capture cases also call BackupExporter. A held original
postprocess collector refuses with CAPTURE_TOOL_BUSY. Unknown disposal refuses
with CAPTURE_UNSETTLED_HISTORY before and after backend.close. Materialization is
forbidden in these windows; each refused attempt leaves only an empty artifacts
directory inside its pending stage. No database, manifest or final name appears.
Original health and persistent facts remain unchanged.

## Verification history

The first export pair reached actual publication after its destination-failure
checks but failed with BACKUP_STAGE_RENAME_FAILED_5 (26.301 seconds). C handed
the exact failure to A. A corrected staging to release the extra artifacts
directory handle after final checks, retaining the original stage DELETE and
parent handles through no-replace rename. No C production file was changed.

The export pair then passed in 26.650 seconds, with no skips:

```powershell
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_validation.ControlledRuntimeValidationTests.test_runtime_export_retains_validation_evidence_after_destination_failure tests.adapter_contracts.test_runtime_validation.WindowsRuntimeValidationTests.test_runtime_export_retains_validation_evidence_after_destination_failure -v
```

The four expanded capture/export refusal cases passed in 40.234 seconds, with
no skips:

```powershell
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_validation.ControlledRuntimeValidationTests.test_runtime_capture_waits_for_original_validation_collection tests.adapter_contracts.test_runtime_validation.WindowsRuntimeValidationTests.test_runtime_capture_waits_for_original_validation_collection tests.adapter_contracts.test_runtime_validation.ControlledRuntimeValidationTests.test_runtime_capture_preserves_unknown_disposal_after_backend_close tests.adapter_contracts.test_runtime_validation.WindowsRuntimeValidationTests.test_runtime_capture_preserves_unknown_disposal_after_backend_close -v
```

All command sessions and test-owned processes/stores were closed; temporary
directories were cleaned by the test owner. C's own copied SQLite readers use
explicit closing contexts.

After A's source-error precedence, native failure-matrix and live artifact-registry
fault corrections, the six cases above passed together in 61.747 seconds without
skips. Git blob hashes before and after that command were identical:

| Source | Git Blob |
| --- | --- |
| runtime/backup.py | fb1201173ae4d6a85db4eca442c1adf4cabce767 |
| runtime/capture.py | 3cfafd554d7c0c88e2519987ae589461b73aa9f4 |
| infrastructure/backups/business.py | 897be19e7964ed43a4bd1efd9ac058ce4edf8b02 |
| infrastructure/backups/materialize.py | b05c4486ea54fb9e572347e7706bf72adcf615dc |
| infrastructure/backups/staging.py | 14252cb843e1f64933b8a0d069cef12fcbd6d029 |
| infrastructure/checkpoints/sqlite.py | 7f2323efdbd0000d253a5c0b1ba621a0b3c1ff77 |

These paths are relative to backend/src/devflow. The C test's blob is
d460ca73d66808fdb86b9fda11250b017725d090. This table records the six-case candidate,
not the later implementation changes below.

A subsequently reproduced direct exporter-owner cancellation releasing the stage
before its retained capture completed. Its narrow backup.py correction joins the
actual capture on CancelledError before leaving the stage context. A also changed
materialize.py to compare copied metadata with the live trusted registry before
reading originals. A copied mismatch refuses export without changing source
health; actual live-registry read failure remains a source storage fault.

## Stable handoff verification

C reviewed both deltas against cb20b7f. The final backup.py blob is
0a50d93d5fd251fd7e94ccd4e12c40549d9e13cf; materialize.py is
6a73121072fbf9755d2098ea39cc6ca93672db4e. All other implementation blobs in the
table above are unchanged, and the working source matched the committed tree.
The four refusal cases stop before materialization and were not unnecessarily
repeated. The two affected export cases and A's owner-cancellation regression
passed against the stable source in 28.647 seconds, without skips:

```powershell
.venv/Scripts/python.exe -m unittest tests.adapter_contracts.test_runtime_validation.ControlledRuntimeValidationTests.test_runtime_export_retains_validation_evidence_after_destination_failure tests.adapter_contracts.test_runtime_validation.WindowsRuntimeValidationTests.test_runtime_export_retains_validation_evidence_after_destination_failure tests.integration.test_backup_export.BackupExportTests.test_cancelled_export_owner_joins_capture_before_releasing_stage -v
```

The owner-cancellation regression retains the actual capture and stage guards
across repeated owner-task cancellation. Original publication completes once;
BackupPublishedError preserves the verified receipt, then the original guards
are closed and maintenance is released. All test-owned tasks/processes/stores
and command sessions exited. Scoped whitespace checks passed.

This round changes only the shared C validation consumer test and C evidence.
The existing bootstrap capabilities remain desktop.lifecycle, projection.read
and run.observe; this internal export result does not enable any new capability.

Full restore, installed upgrade/failure recovery, active desktop shutdown,
public discovery/create/control and fixed-build G3/G4 remain unfinished gates.
