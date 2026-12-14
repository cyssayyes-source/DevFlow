from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
import unittest

from devflow.memory.layers import LongTermMemoryReference, ShortTermMemorySnapshot, WorkingMemoryProjection
from devflow.memory.models import MemoryScope


class MemoryLayerContractTests(unittest.TestCase):
    def test_working_memory_projection_is_rebuildable_and_bounded(self) -> None:
        projection = WorkingMemoryProjection(
            run_id="run-1", role="actor", goal="complete the task",
            constraints=("keep the scope isolated",), budget_metadata={"tokens": 1000},
        )

        self.assertEqual(projection.run_id, "run-1")
        self.assertEqual(dict(projection.budget_metadata), {"tokens": 1000})
        with self.assertRaises(FrozenInstanceError):
            projection.run_id = "run-2"  # type: ignore[misc]

    def test_short_term_snapshot_rejects_invalid_coverage(self) -> None:
        with self.assertRaisesRegex(ValueError, "coverage"):
            ShortTermMemorySnapshot(
                session_id="session-1", run_id="run-1", input_cursor=(0, 0),
                selected_message_refs=("message-1",), coverage=(3, 2),
            )

    def test_long_term_reference_carries_source_identity(self) -> None:
        reference = LongTermMemoryReference(
            memory_id="memory-1", revision=1, validity_version=2,
            scope=MemoryScope("user", "user-1"), title="Preference", content="Use concise output",
            selection_reason="exact", source_hash="a" * 64,
            expires_at=datetime.now(timezone.utc),
        )

        self.assertEqual(reference.scope.type, "user")
        self.assertEqual(reference.trust_label, "reference_only")

    def test_working_memory_projection_rejects_empty_required_fields(self) -> None:
        for field in ("run_id", "role", "goal"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                values = {"run_id": "run-1", "role": "actor", "goal": "goal"}
                values[field] = ""
                WorkingMemoryProjection(**values)
