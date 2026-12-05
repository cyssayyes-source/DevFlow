# C39: Backend Root Process Facts

Status: internal C implementation agreed with A on 2026-12-06. This is not a
public schema, a tool ProcessIdentity replacement, or a complete A6 recovery gate.

## Consumer Boundary

Plain DTOs/Protocol: `backend/src/devflow/runtime/ports/backend_process.py`.
Windows adapter: `backend/src/devflow/infrastructure/execution/backend_process.py`.

```python
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe

with WindowsBackendProcessProbe(max_handles=256) as probe:
    current = probe.capture_current()
    # A registers current immutably against the actual backend worker before claim.
    # Only A's trusted owner-record reader supplies an older registered identity.
    observation = probe.inspect(registered_original_owner)
```

`BackendProcessIdentity(local_scope, pid, creation_time_100ns)` is immutable and
contains no native HANDLE. PID is an exact nonzero DWORD integer; FILETIME is an
exact positive unsigned 64-bit integer. Floats and booleans are rejected. Preserve
the integer in Python/SQLite; do not round it through a JavaScript Number.

`BackendProcessObservation(identity, state, reason)` describes that root only:

| State | Reason | Evidence |
| --- | --- | --- |
| alive | null | Same PID/creation FILETIME on the held HANDLE; zero-time wait returned WAIT_TIMEOUT. |
| exited | handle_signaled | Same original identity on the held HANDLE; wait returned WAIT_OBJECT_0. |
| exited | pid_not_found | Fresh OpenProcess for the captured nonzero PID returned exactly ERROR_INVALID_PARAMETER (87), with fixed valid access flags and same local scope. |
| exited | pid_reused | Fresh HANDLE has the requested PID but a different nonzero creation FILETIME. The new process is not adopted or stopped. |
| unknown | scope_mismatch | Identity belongs to a different local installation scope. No process lookup occurs. |
| unknown | identity_mismatch | HANDLE reports a different PID, or a previously retained original HANDLE no longer verifies. |
| unknown | access_denied | OpenProcess returned ERROR_ACCESS_DENIED (5). |
| unknown | process_unavailable | OpenProcess returned ERROR_NOT_FOUND (1168); this does not use the special 87 inference. |
| unknown | inspection_failed | Other open/time/wait/handle-release failure. |
| unknown | resource_limit / probe_closed | No new lookup is permitted by this observer's lifecycle. |

The adapter requests only PROCESS_QUERY_LIMITED_INFORMATION and SYNCHRONIZE,
without handle inheritance. It retains verified original handles, including
exited roots, until close. Default capacity is 256, configurable from 1 to 4096;
exhaustion does not evict original evidence. Failed releases stay owned for a
close retry. A lock serializes capture/inspect/close. There is no termination,
Job lookup, tree count, pipe/output field, or tool execution method.

Scope derives from a SHA-256 of the UUID in the 64-bit HKLM MachineGuid registry
value, prefixed `windows-machine-v1:`. Missing/invalid/inaccessible MachineGuid
fails construction, with no hostname, PID-only or empty-scope fallback. This is
a local Windows installation scope, not cryptographic host attestation. Copying
a database to another installation is not supported for recovery; cloned systems
retaining the same MachineGuid must not share this trust domain.

## Official Guarantees And Deductions

Reviewed Microsoft sources:

- [Process Handles and Identifiers](https://learn.microsoft.com/en-us/windows/win32/procthread/process-handles-and-identifiers): PID uniquely identifies a process throughout the system during its lifetime; retained handles remain valid after termination.
- [OpenProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-openprocess): opens a local process, checks requested rights, and exposes errors through GetLastError. The page explicitly documents PID zero as ERROR_INVALID_PARAMETER and restricted System/CSRSS access as ERROR_ACCESS_DENIED.
- [GetProcessTimes](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes): returns creation FILETIME from the queried process HANDLE, using 100-nanosecond units since 1601.
- [Terminating a Process](https://learn.microsoft.com/en-us/windows/win32/procthread/terminating-a-process): termination signals the process object; process termination does not terminate its children.
- [NtOpenProcess](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntddk/nf-ntddk-ntopenprocess): distinguishes invalid client ID, invalid access rights and access denial.

`pid_reused` follows from lifetime PID uniqueness plus a trusted original
creation-time capture: a different process cannot concurrently be the original
live root with the same PID. A mismatched timestamp supplied by an untrusted
caller would not establish this premise. The port deliberately has no HTTP/IPC
exposure; A must establish provenance before calling inspect.

The OpenProcess reference does not explicitly enumerate every missing-PID case.
Treating its exact error 87 as absence is a Windows adapter deduction restricted
to captured nonzero DWORD PIDs and fixed, valid access flags. It is also used by
[psutil's Windows process-handle wrapper](https://github.com/giampaolo/psutil/blob/master/psutil/arch/windows/proc_utils.c).
The real experiments below establish this behavior on the current Windows host.
No other arbitrary exception, lookup failure or access denial becomes exit.

This corrects the earlier read-only audit's overbroad root-only refusal. Its
separate conclusion about tools remains valid: root exit, fresh empty backend
close and reacquired OS lease cannot prove the original Job tree stopped, old
pipe writers drained, tool outcome known or remote requests retired.

## Actual Verification

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests/execution -v
.venv/Scripts/python.exe -m mypy backend/src/devflow/runtime/ports/backend_process.py backend/src/devflow/infrastructure/execution/backend_process.py
.venv/Scripts/python.exe -m tests.execution.backend_process_experiment
```

All 44 execution tests passed in 4.640s without skips, including 14 new root
identity cases and the existing real Windows Job/descendant/crash/contract suite.
Both new production modules pass strict mypy. New cases cover real current capture,
fresh observation after child exit, retained original HANDLE exit (including exit
code 259), non-inheritable handles, close without termination, integer boundaries,
scope failure/mismatch, handle bounds and release retry. OS error and altered
timestamp cases are explicitly controlled fault tests, not claimed as real access
denial or OS PID reuse.

The standalone diagnostic is bounded to 512 CPython roots or 45 seconds. Each
root calls the production capture_current itself. All child processes and test
handles are released. PID reuse is controlled by Windows, so a future run that
does not observe reuse reports `both_observed: false`; it does not manufacture an
identity or fail an otherwise valid implementation.

The recorded run observed both conditions after 36 roots in 5.234s:

- Captured root PID 1020, FILETIME 134409872595742997: fresh inspection returned
  `exited/pid_not_found` after exit and release.
- Original captured PID 30648, FILETIME 134409872617162764, was actually reused by
  a new captured root with FILETIME 134409872646628532. The original identity
  returned `exited/pid_reused`; the new identity returned `alive` from the same
  probe and its Popen still reported running. The probe did not terminate it.

Preliminary native-process experiments independently observed real PID reuse
after 115 launches in 3.282s and error 87 for an exited/released owned root. The
CPython experiment above additionally verifies the actual capture DTO path.

## Remaining A Integration

A owns immutable worker-to-capture registration, dual-store zero-dispatch proof,
actual business/checkpoint locks and Run-version/claim/epoch CAS. The intended
first takeover scope is a claim acquired with no checkpoint, pending write,
segment, attempt, call, wait or input application. Any execution history remains
outside this increment. An `exited` observation supplies only the root condition;
it never releases a claim or advances an epoch by itself.

No bootstrap capability, public control, distribution, G3 status, validation
status or existing tools-v2/execution-v2 contract changed in this C round.
