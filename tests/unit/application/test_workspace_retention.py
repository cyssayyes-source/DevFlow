"""Checkpoint capacity must account for owner-initiated rollback."""

import unittest
from unittest.mock import MagicMock, Mock

from devflow.application.workspace_protection.models import WorkspaceCheckpointPosition
from devflow.application.workspace_protection.retention import require_checkpoint_capacity
from devflow.application.workspace_protection.service import WorkspaceProtectionService
from devflow.workspaces.models import WorkspaceError


class CheckpointCapacityTests(unittest.TestCase):
    def test_last_write_leaves_room_for_terminal_and_rollback(self):
        for limit in (5, 99, 100):
            with self.subTest(limit=limit):
                for ordinal, phase in enumerate(("before", "after", "terminal", "rollback"), limit - 4):
                    require_checkpoint_capacity(phase, ordinal, limit)
                with self.assertRaises(WorkspaceError):
                    require_checkpoint_capacity("rollback", limit, limit)

    def test_new_write_refused_before_scan_but_repeating_a_known_call_is_safe(self):
        repository = Mock()
        repository.task_and_baseline.return_value = ((None,), (1,))
        repository.checkpoint_position.side_effect = [
            WorkspaceCheckpointPosition("existing", 97), WorkspaceCheckpointPosition(None, 97),
        ]
        scanner = Mock()
        transactions = MagicMock()
        service = WorkspaceProtectionService(transactions, Mock(), Mock(), Mock(), repository, Mock(), Mock(), scanner)
        service.before("run", "existing_call", ())
        repository.record_error.assert_not_called()
        with self.assertRaises(WorkspaceError) as failure:
            service.before("run", "new_call", ())
        self.assertEqual(failure.exception.code, "PROTECTION_CHECKPOINT_LIMIT")
        repository.record_error.assert_called_once_with(
            transactions.transaction.return_value.__enter__.return_value, "run", failure.exception.code,
        )
        scanner.scan.assert_not_called()

    def test_already_dispatched_write_can_still_finish_at_old_limit(self):
        require_checkpoint_capacity("after", 98, 100)
        require_checkpoint_capacity("terminal", 99, 100)
