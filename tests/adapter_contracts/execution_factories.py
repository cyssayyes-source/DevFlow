"""Execution contract implementations. The controlled implementation is test-only."""

import os
from pathlib import Path
import uuid

from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.application.tool_execution.ports import (
    ExecutionCapabilities, ExecutionError, ExecutionOutput, ExecutionWorkspace,
    ProcessIdentity, ProcessObservation,
)


class ControlledExecutionBackend:
    """Deterministic port double. No OS process is created or claimed to be tested."""

    def __init__(self, *, verify_reservation):
        self.verify = verify_reservation
        self.workspaces = {}
        self.records = {}
        self.used = set()
        self.cancelled = set()
        self.closed = False
        self.unknown = False

    def capabilities(self):
        # This port double validates the allowlisted profile identity; it never
        # launches a process or provides evidence about an OS environment.
        return ExecutionCapabilities("controlled-test", "controlled_local", ("process_tree", "timeout", "bounded_output", "environment_allowlist"),
                                     ("network_isolation", "filesystem_isolation"), "b" * 64)

    def prepare(self, *, run_id, workspace_id, run_epoch, root, execution_policy_digest,
                required_capabilities=(), execution_mode="controlled_local"):
        if self.closed:
            raise ExecutionError("EXECUTION_BACKEND_CLOSED")
        if execution_mode != "controlled_local" or not set(required_capabilities) <= set(self.capabilities().supported):
            raise ExecutionError("EXECUTION_CAPABILITY_UNAVAILABLE")
        root = Path(root).resolve()
        info = root.stat()
        workspace = ExecutionWorkspace("test:" + uuid.uuid4().hex, run_id, workspace_id, run_epoch,
                                       str(root), (info.st_dev, info.st_ino), execution_policy_digest, "b" * 64)
        self.workspaces[workspace.execution_workspace_ref] = workspace
        return workspace

    def start(self, spec, reservation):
        if self.closed:
            raise ExecutionError("EXECUTION_BACKEND_CLOSED")
        workspace = self.workspaces.get(spec.execution_workspace_ref)
        if workspace is None:
            raise ExecutionError("EXECUTION_WORKSPACE_UNKNOWN")
        if spec.environment_profile_ref != "minimal.v1":
            raise ExecutionError("ENVIRONMENT_PROFILE_UNKNOWN")
        if any(getattr(spec, key) != getattr(workspace, key) for key in ("run_id", "workspace_id", "run_epoch", "execution_policy_digest")):
            raise ExecutionError("EXECUTION_BINDING_MISMATCH")
        if (reservation.spec_digest != execution_spec_digest(spec)
                or any(getattr(spec, key) != getattr(reservation, key) for key in
                       ("run_id", "workspace_id", "run_epoch", "call_id", "reservation_id", "execution_policy_digest"))):
            raise ExecutionError("RESERVATION_MISMATCH")
        if spec.reservation_id in self.cancelled:
            raise ExecutionError("EXECUTION_CANCELLED_BEFORE_START")
        if spec.reservation_id in self.used:
            raise ExecutionError("RESERVATION_ALREADY_USED")
        if self.verify(reservation) is not True:
            raise ExecutionError("RESERVATION_NOT_CURRENT")
        self.used.add(spec.reservation_id)
        identity = ProcessIdentity("controlled-test", spec.execution_workspace_ref, spec.run_id, spec.workspace_id,
                                   spec.run_epoch, spec.call_id, spec.reservation_id, 1, 100, uuid.uuid4().hex)
        self.records[identity.job_id] = identity
        return identity

    def inspect(self, identity):
        if self.records.get(identity.job_id) != identity:
            raise ExecutionError("PROCESS_IDENTITY_MISMATCH")
        if self.unknown:
            return ProcessObservation(identity, "unknown", False, False, None, None, None)
        return ProcessObservation(identity, "stopped", True, True, 0, None, 0)

    def wait(self, identity, timeout_seconds=None):
        return self.inspect(identity)

    def stop(self, identity):
        return self.inspect(identity)

    def stop_reservation(self, reservation_id):
        self.cancelled.add(reservation_id)
        return next((self.stop(value) for value in self.records.values() if value.reservation_id == reservation_id), None)

    def collect(self, identity):
        observation = self.inspect(identity)
        if observation.state != "stopped":
            raise ExecutionError("EXECUTION_NOT_DRAINED")
        return ExecutionOutput(observation, b"", b"", False)

    def dispose(self, execution_workspace_ref):
        records = [value for value in self.records.values() if value.execution_workspace_ref == execution_workspace_ref]
        for identity in records:
            if self.inspect(identity).state != "stopped":
                raise ExecutionError("EXECUTION_NOT_DRAINED")
        for identity in records:
            del self.records[identity.job_id]
        self.workspaces.pop(execution_workspace_ref, None)

    def close(self):
        self.closed = True
        for reference in tuple(self.workspaces):
            self.dispose(reference)


def execution_factories():
    implementations = [("controlled-test", ControlledExecutionBackend)]
    if os.name == "nt":
        implementations.append(("windows-real", WindowsExecutionBackend))
    return implementations
