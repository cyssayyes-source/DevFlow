"""Shared concrete port facts for offline producer/consumer contract checks."""

import hashlib

from contracts.execution_v2 import execution_spec_digest
from devflow.application.tool_execution.ports import (
    ExecutionCapabilities, ExecutionOutput, ExecutionReservation, ExecutionSpec,
    ExecutionWorkspace, ProcessIdentity, ProcessObservation,
)
from devflow.runtime.ports.workspace import (
    FileIdentity, FileObservation, FileSnapshot, FileWritePlan, FileWriteResult,
)


def execution_facts():
    workspace = ExecutionWorkspace("workspace:one", "run_1", "workspace_1", 4,
                                   r"C:\workspace", (4294967295, 9007199254740993), "a" * 64, "b" * 64)
    spec = ExecutionSpec("run_1", "workspace_1", 4, "call_1", "reservation_1", workspace.execution_workspace_ref,
                         "a" * 64, (r"C:\Python\python.exe", "-c", "print('hello')"))
    reservation = ExecutionReservation("run_1", "workspace_1", 4, "call_1", "reservation_1", "a" * 64,
                                       execution_spec_digest(spec))
    identity = ProcessIdentity("windows-job.v1", workspace.execution_workspace_ref, "run_1", "workspace_1", 4,
                               "call_1", "reservation_1", 1234, 134000000000000001, "job_1")
    observation = ProcessObservation(identity, "stopped", True, True, 0, None, 0)
    file_identity = FileIdentity(4294967295, 9007199254740993)
    content = b"\xff\xfeh\x00i\x00\r\x00\n\x00"
    snapshot = FileSnapshot("src/file.txt", file_identity, FileIdentity(1, 2), FileIdentity(1, 3),
                            True, hashlib.sha256(content).hexdigest(), len(content))
    return {
        "ExecutionCapabilities": ExecutionCapabilities("windows-job.v1", "controlled_local", ("process_tree",),
                                                         ("background", "filesystem_isolation"), "b" * 64),
        "ExecutionWorkspace": workspace, "ExecutionSpec": spec, "ExecutionReservation": reservation,
        "ProcessIdentity": identity, "ProcessObservation": observation,
        "ExecutionOutput": ExecutionOutput(observation, b"hello\r\n\xff", b"\x00error", False),
        "FileIdentity": file_identity, "FileSnapshot": snapshot,
        "FileObservation": FileObservation(snapshot, content),
        "FileWritePlan": FileWritePlan(snapshot, snapshot.sha256, snapshot.size),
        "FileWriteResult": FileWriteResult("applied", snapshot, None),
    }
