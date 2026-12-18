# C0/C2 Windows Execution Evidence

Status: independently exercised G0 candidate ports and Windows adapter. No runtime,
HTTP route, ToolGateway, persistent reservation ledger, artifact store, or production
bootstrap has been connected. The frozen module/tool schemas were not changed.

Owner: session C. Consumers: session A's ToolGateway/lifecycle coordinator and C's
process tool. Execution contracts are in `application/tool_execution/ports.py`.
They use ordinary Python dataclasses/Protocol and contain no native handles. Session A must review
the wire mapping and reservation verifier before integration/release.

## Verified Environment

- Date: 2026-12-05 (Asia/Shanghai).
- Windows 11, `10.0.26300`, AMD64.
- Python `3.13.9`, Anaconda build, MSC v.1929 64 bit.
- Dependencies: Python standard library only, `kernel32` via `ctypes`.
- Native calls: `CreateJobObjectW`, kill-on-close job limits,
  `CreateProcessW(CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT)`, explicit
  inherited handle list, `AssignProcessToJobObject`, `ResumeThread`,
  job accounting and process creation-time queries.

From repository root:

```powershell
$env:PYTHONPATH = 'backend/src'
.\.venv-contracts\Scripts\python.exe -m unittest discover -s tests/execution -v
.\.venv-contracts\Scripts\python.exe -m unittest discover -s tests/adapter_contracts -p test_execution_backend.py -v
```

Observed results: 15 real Windows tests passed; 3 shared contract cases passed for
both the Windows implementation and the explicitly test-only controlled adapter.
No real Windows tests were skipped in this environment. The controlled implementation
proves substitution shape, not OS capabilities or a second isolated platform.

Real cases cover suspended startup, failure to assign a Job without executing task
code, reservation recheck before resume, cancellation without a PID, concurrent and
repeated startup, exact spec/policy/workspace binding, multi-level descendants,
parent exit while descendants remain alive, timeout termination, bounded and drained
stdout/stderr, inherited fake secret exclusion, identity tampering, unknown evidence,
unsupported isolation and preparation without running repository code.

The supervisor-crash test additionally starts a real managed process tree, waits
for a descendant's named Win32 readiness event, then exits the Python supervisor
with `os._exit` without cleanup. It retains kernel handles for the Job's launch
process, the actual interpreter (Windows venv launchers may add a process) and
the leaf. All handles become signaled after the supervisor exits, proving
kill-on-job-close stops the original processes without relying on PID reuse or
polling sleeps. This is component evidence; persisted restart reconciliation and
safe Run termination still belong to A's lifecycle integration.

## Construction and Lifecycle

```python
from devflow.infrastructure.execution.windows import (
    WindowsExecutionBackend, execution_spec_digest,
)
from devflow.application.tool_execution.ports import ExecutionSpec, ExecutionReservation

# Supplied by A: bounded lookup of a committed reservation and current stop signal.
backend = WindowsExecutionBackend(verify_reservation=runtime.verify_reservation)
workspace = backend.prepare(
    run_id=run_id, workspace_id=workspace_id, run_epoch=run_epoch,
    root=trusted_workspace_root, execution_policy_digest=policy_digest,
    required_capabilities=("process_tree", "timeout", "bounded_output"),
)
spec = ExecutionSpec(
    run_id, workspace_id, run_epoch, call_id, reservation_id,
    workspace.execution_workspace_ref, policy_digest,
    (trusted_absolute_executable, "--version"),
)
# A persists and supplies this binding; creating a dataclass alone is not approval.
reservation = ExecutionReservation(
    run_id, workspace_id, run_epoch, call_id, reservation_id,
    policy_digest, execution_spec_digest(spec),
)
try:
    identity = backend.start(spec, reservation)
    observation = backend.wait(identity, timeout_seconds=10)
    # Cancellation also accepts the known reservation before any PID exists.
    # backend.stop_reservation(reservation_id)
    output = backend.collect(identity)  # Fails unless tree and readers are stopped.
    # A persists raw output/evidence and references before publishing any result.
    backend.dispose(workspace.execution_workspace_ref)
finally:
    backend.close()  # Reports EXECUTION_STOP_UNVERIFIED if stop cannot be proved.
```

`start` verifies the exact spec digest, prepared workspace, reservation fields,
current runtime verifier result, and local replay/cancellation guard. The same
verifier runs again while the process is still suspended. Startup and local cancel
are serialized; cancellation after startup terminates the Job. The verifier must
not call back into this backend or block indefinitely.

`inspect` compares the retained process handle's creation time and the full identity
before observing job membership. Job active-process count, not root PID exit, proves
tree termination. Output-reader completion is a separate requirement. Unknown
supervision or I/O evidence cannot be collected/disposed as a successful completion.

`prepare` captures root identity and does not run commands, initialize Git, create
working copies, install dependencies, or mutate the workspace. `dispose` closes
native handles only after evidence is complete; it does not delete workspace files.
All output buffers share one configured byte cap; readers continue draining beyond
the cap. Timeout uses a monotonic clock and applies to the whole Job, including
descendants remaining after the root process exits.

## Limits and Pending Integration

- This is `controlled_local`, not a sandbox. File/network isolation, CPU/memory
  limits, background jobs, and shell-mode interpreters are explicitly unsupported.
  The OS account's filesystem/network privileges are not restricted.
- The primitive accepts absolute `.exe` argv only. `cmd`, PowerShell and Windows
  script hosts are rejected until their explicit shell profile is implemented.
- The environment is rebuilt from a small allowlist. Trusted bootstrap may add
  immutable named profiles, including the fixed Git observation variables. No
  arbitrary caller-supplied environment or inherited application secrets are used.
- Root/cwd reparse points and traversal are rejected, but no protection against
  arbitrary hostile same-user filesystem races or executable replacement is claimed.
- In-process handles are not restart recovery evidence. Kill-on-close helps on
  supervisor death; A must reconcile durable reservations and may not infer safe
  termination solely from a lost process handle or missing PID.
- Port types and `execution_spec_digest` are a C-owned G0 proposal, not a new
  published schema. Existing v1 process wire observations and artifact references
  require explicit A-owned persistence/mapping, authorization and recovery tests.
- Deadlines across restart, lease revocation, persistence failures, actual runtime
  integration T24 and G3 repeated system runs remain pending A0/A3/lifecycle ports.
- Capabilities report tested API support; every actual start must still successfully
  assign the suspended process to its Job. No supervisor fallback is permitted.
