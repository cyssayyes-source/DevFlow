"""Test-only supervisor that exits without running Python cleanup."""

import json
import os
from pathlib import Path
import sys

from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.application.tool_execution.ports import ExecutionReservation, ExecutionSpec


def main():
    root, event_name = sys.argv[1:]
    leaf = (
        "import ctypes,os,time; from ctypes import wintypes; from pathlib import Path; "
        f"Path({str(Path(root) / 'leaf.pid')!r}).write_text(str(os.getpid())); "
        "k=ctypes.WinDLL('kernel32',use_last_error=True); "
        "k.OpenEventW.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.LPCWSTR]; "
        "k.OpenEventW.restype=wintypes.HANDLE; "
        "k.SetEvent.argtypes=[wintypes.HANDLE]; k.CloseHandle.argtypes=[wintypes.HANDLE]; "
        f"e=k.OpenEventW(2,False,{event_name!r}); "
        "assert e; assert k.SetEvent(e); k.CloseHandle(e); time.sleep(120)"
    )
    parent = (
        "import os,subprocess,sys,time; from pathlib import Path; "
        f"Path({str(Path(root) / 'parent.pid')!r}).write_text(str(os.getpid())); "
        f"subprocess.Popen([sys.executable,'-c',{leaf!r}]); time.sleep(120)"
    )
    backend = WindowsExecutionBackend(verify_reservation=lambda _: True)
    workspace = backend.prepare(run_id="run-crash", workspace_id="workspace-crash", run_epoch=1,
                                root=root, execution_policy_digest="a" * 64)
    spec = ExecutionSpec("run-crash", "workspace-crash", 1, "call-crash", "reservation-crash",
                         workspace.execution_workspace_ref, "a" * 64, (sys.executable, "-c", parent),
                         timeout_seconds=120)
    reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
                                        spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
    identity = backend.start(spec, reservation)
    print(json.dumps({"pid": identity.pid, "created": identity.creation_time_100ns,
                      "supervisor_pid": os.getpid()}), flush=True)
    sys.stdin.buffer.read(1)
    os._exit(17)


if __name__ == "__main__":
    main()
