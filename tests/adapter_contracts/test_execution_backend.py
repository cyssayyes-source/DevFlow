import dataclasses
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from execution_factories import ControlledExecutionBackend, execution_factories
from devflow.infrastructure.execution.windows import execution_spec_digest
from devflow.runtime.ports.execution import ExecutionError, ExecutionReservation, ExecutionSpec


class ExecutionBackendContract(unittest.TestCase):
    """The same assertions execute for every implementation factory."""

    def test_common_execution_contract(self):
        for name, factory in execution_factories():
            with self.subTest(implementation=name), tempfile.TemporaryDirectory() as root:
                current = True
                backend = factory(verify_reservation=lambda _: current)
                try:
                    capabilities = backend.capabilities()
                    self.assertEqual(capabilities.execution_mode, "controlled_local")
                    self.assertIn("process_tree", capabilities.supported)
                    self.assertIn("network_isolation", capabilities.unsupported)
                    with self.assertRaisesRegex(ExecutionError, "EXECUTION_CAPABILITY_UNAVAILABLE"):
                        backend.prepare(run_id="r", workspace_id="w", run_epoch=1, root=root,
                                        execution_policy_digest="a" * 64, required_capabilities=("network_isolation",))
                    workspace = backend.prepare(run_id="r", workspace_id="w", run_epoch=1, root=root,
                                                execution_policy_digest="a" * 64)
                    self.assertEqual(Path(workspace.root), Path(root))
                    self.assertEqual(workspace.run_id, "r")
                    spec = ExecutionSpec("r", "w", 1, "c", "s", workspace.execution_workspace_ref,
                                         "a" * 64, (sys.executable, "-c", "pass"))
                    reservation = ExecutionReservation("r", "w", 1, "c", "s", "a" * 64, execution_spec_digest(spec))
                    unknown_profile = dataclasses.replace(spec, environment_profile_ref="unknown_profile")
                    with self.assertRaisesRegex(ExecutionError, "ENVIRONMENT_PROFILE_UNKNOWN"):
                        backend.start(unknown_profile, dataclasses.replace(reservation, spec_digest=execution_spec_digest(unknown_profile)))
                    with self.assertRaisesRegex(ExecutionError, "RESERVATION_MISMATCH"):
                        backend.start(spec, dataclasses.replace(reservation, call_id="other"))
                    with self.assertRaisesRegex(ExecutionError, "EXECUTION_BINDING_MISMATCH"):
                        backend.start(dataclasses.replace(spec, workspace_id="other"), reservation)
                    current = False
                    with self.assertRaisesRegex(ExecutionError, "RESERVATION_NOT_CURRENT"):
                        backend.start(spec, reservation)
                    current = True
                    identity = backend.start(spec, reservation)
                    self.assertEqual(identity.run_id, spec.run_id)
                    self.assertEqual(identity.reservation_id, spec.reservation_id)
                    self.assertGreater(identity.pid, 0)
                    self.assertGreater(identity.creation_time_100ns, 0)
                    with self.assertRaisesRegex(ExecutionError, "PROCESS_IDENTITY_MISMATCH"):
                        backend.stop(dataclasses.replace(identity, creation_time_100ns=identity.creation_time_100ns + 1))
                    observation = backend.wait(identity, 10)
                    self.assertEqual(observation.state, "stopped")
                    self.assertTrue(observation.tree_stopped)
                    self.assertTrue(observation.writers_drained)
                    self.assertEqual(backend.collect(identity).observation.identity, identity)
                    with self.assertRaisesRegex(ExecutionError, "RESERVATION_ALREADY_USED"):
                        backend.start(spec, reservation)
                    backend.dispose(workspace.execution_workspace_ref)
                    with self.assertRaisesRegex(ExecutionError, "PROCESS_IDENTITY_MISMATCH"):
                        backend.inspect(identity)
                finally:
                    backend.close()

    def test_common_cancel_before_start_contract(self):
        for name, factory in execution_factories():
            with self.subTest(implementation=name), tempfile.TemporaryDirectory() as root:
                backend = factory(verify_reservation=lambda _: True)
                try:
                    workspace = backend.prepare(run_id="r", workspace_id="w", run_epoch=1, root=root,
                                                execution_policy_digest="a" * 64)
                    spec = ExecutionSpec("r", "w", 1, "c", "s", workspace.execution_workspace_ref,
                                         "a" * 64, (sys.executable, "-c", "pass"))
                    reservation = ExecutionReservation("r", "w", 1, "c", "s", "a" * 64, execution_spec_digest(spec))
                    self.assertIsNone(backend.stop_reservation("s"))
                    with self.assertRaisesRegex(ExecutionError, "CANCELLED_BEFORE_START"):
                        backend.start(spec, reservation)
                finally:
                    backend.close()

    def test_common_unknown_result_contract(self):
        for name, factory in execution_factories():
            with self.subTest(implementation=name), tempfile.TemporaryDirectory() as root:
                backend = factory(verify_reservation=lambda _: True)
                try:
                    workspace = backend.prepare(run_id="r", workspace_id="w", run_epoch=1, root=root,
                                                execution_policy_digest="a" * 64)
                    spec = ExecutionSpec("r", "w", 1, "c", "s", workspace.execution_workspace_ref,
                                         "a" * 64, (sys.executable, "-c", "pass"))
                    reservation = ExecutionReservation("r", "w", 1, "c", "s", "a" * 64, execution_spec_digest(spec))
                    identity = backend.start(spec, reservation)
                    backend.wait(identity, 10)
                    injection = (patch.object(backend, "unknown", True) if isinstance(backend, ControlledExecutionBackend)
                                 else patch.object(backend._api, "active_processes", side_effect=OSError("injected")))
                    with injection:
                        observation = backend.inspect(identity)
                        self.assertEqual(observation.state, "unknown")
                        self.assertFalse(observation.tree_stopped)
                        with self.assertRaisesRegex(ExecutionError, "EXECUTION_NOT_DRAINED"):
                            backend.collect(identity)
                        with self.assertRaisesRegex(ExecutionError, "EXECUTION_NOT_DRAINED"):
                            backend.dispose(workspace.execution_workspace_ref)
                finally:
                    backend.close()


if __name__ == "__main__":
    unittest.main()
