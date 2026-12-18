from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import sqlite3
import threading
import unittest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import DrainEvidence, GraphPosition, TaskPosition
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.scheduler import RunScheduler
from tests.runtime.support import RuntimeFixture


class SchedulerTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()

    def test_same_workspace_schedule_race_retains_one_claim(self):
        first, second = self.new_run(), self.new_run("second")
        barrier = threading.Barrier(2)

        def schedule(run):
            barrier.wait(timeout=5)
            try:
                return self.scheduler.schedule(run["id"])
            except AdmissionDenied as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(schedule, (first, second)))
        self.assertEqual(results.count("WORKSPACE_BUSY"), 1)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT sum(execution_epoch) FROM runs").fetchone()[0], 1)

    def test_queued_pause_replay_and_continue_do_not_acquire_claim(self):
        run = self.new_run()
        command = PauseCommand(run["id"], 0, "pause", "pause")
        receipt = self.scheduler.set_pause(command)
        self.assertEqual((receipt.pause_status, receipt.pause_generation), ("paused", 1))
        self.assertEqual(self.scheduler.set_pause(command), receipt)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_NOT_QUEUED"):
            self.scheduler.schedule(run["id"])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
        continued = self.scheduler.set_pause(PauseCommand(run["id"], 1, "continue", "continue"))
        self.assertEqual(continued.pause_generation, 2)
        identity = self.scheduler.schedule(run["id"])
        with self.assertRaises(AdmissionDenied):
            self.scheduler.schedule(run["id"])
        self.assertEqual(identity.execution_epoch, 1)

    def test_reservation_requires_current_identity_health_and_single_slot(self):
        identity = self.scheduler.schedule(self.new_run()["id"])
        other = self.scheduler.schedule(self.new_run("third")["id"])
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_EPOCH_CONFLICT"):
            self.scheduler.reserve(replace(identity, execution_epoch=2), segment_id="wrong", operation="start", request={})
        reservation = self.scheduler.reserve(identity, segment_id="one", operation="start", request={})
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_SEGMENT_ALREADY_RESERVED"):
            self.scheduler.reserve(identity, segment_id="one", operation="start", request={})
        with self.assertRaises(IdempotencyConflict):
            self.scheduler.reserve(identity, segment_id="one", operation="start", request={"different": True})
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_CAPACITY"):
            self.scheduler.reserve(other, segment_id="two", operation="start", request={})
        self.scheduler.mark_unknown(reservation, error_code="WRITE_UNVERIFIED")
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_CAPACITY"):
            self.scheduler.reserve(other, segment_id="two", operation="start", request={})
        self.assertEqual(self.service.get(identity.run_id)["status"], "recovering")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 2)

    def test_recovery_event_failure_preserves_reservation_and_original_claim(self):
        identity = self.scheduler.schedule(self.new_run()["id"])
        reservation = self.scheduler.reserve(identity, segment_id="one", operation="start", request={})
        with self.db.transaction() as tx:
            tx.execute("""CREATE TRIGGER reject_recovery BEFORE INSERT ON run_events
                          WHEN NEW.type='run.status_changed' BEGIN SELECT RAISE(ABORT, 'injected'); END""")
            tx.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected"):
            self.scheduler.mark_unknown(reservation, error_code="WRITE_UNVERIFIED")
        with self.db.snapshot() as connection:
            segment = connection.execute(
                "SELECT status,error_code,finished_at FROM graph_segments WHERE id=?", (reservation.segment_id,)
            ).fetchone()
            self.assertEqual(tuple(segment), ("reserved", None, None))
            self.assertIsNotNone(connection.execute(
                "SELECT 1 FROM workspace_claims WHERE run_id=?", (identity.run_id,)
            ).fetchone())
        self.assertEqual(self.service.get(identity.run_id)["status"], "running")
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_SEGMENT_UNSETTLED"):
            self.scheduler.completed(identity, segment_id="one", operation="start", request={})

    def test_pause_after_reservation_does_not_block_drain_or_release_claim(self):
        identity = self.scheduler.schedule(self.new_run()["id"])
        reservation = self.scheduler.reserve(identity, segment_id="one", operation="start", request={})
        paused = self.scheduler.set_pause(PauseCommand(identity.run_id, 0, "pause", "pause"))
        self.assertEqual(paused.pause_status, "requested")
        position = GraphPosition(identity, "checkpoint", ("input_sync",),
                                 (TaskPosition("task", "input_sync", "", "checkpoint"),), (), "boundary")
        drain = DrainEvidence(identity, True, True, 0, 0, "checkpoint")
        for invalid in (replace(drain, driver_stopped=False, writers_stopped=False),
                        replace(drain, checkpoint_id="other"), replace(drain, write_failures=1)):
            with self.assertRaises((ValueError, AdmissionDenied)):
                self.scheduler.settle(reservation, position, invalid)
        self.scheduler.settle(reservation, position, drain)
        self.scheduler.settle(reservation, position, drain)
        self.assertEqual(self.scheduler.completed(identity, segment_id="one", operation="start", request={}), position)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            self.scheduler.reserve(identity, segment_id="next", operation="advance", request={})
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status='reserved'").fetchone()[0], 0)

    def test_expired_worker_lease_cannot_steal_or_fence_current_owner(self):
        identity = self.scheduler.schedule(self.new_run()["id"])
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET lease_expires_at='2000-01-01T00:00:00Z' WHERE id=?", (identity.run_id,))
            tx.commit()
        other = RunScheduler(self.db, self.health, self.lease, worker_id="other")
        with self.assertRaisesRegex(AdmissionDenied, "WORKSPACE_CLAIM_CONFLICT"):
            other.reserve(identity, segment_id="steal", operation="start", request={})
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT execution_epoch FROM runs WHERE id=?", (identity.run_id,)).fetchone()[0], 1)

    def test_unimplemented_wait_input_and_unhealthy_dispatch_fail_closed(self):
        identity = self.scheduler.schedule(self.new_run()["id"])
        for operation in ("resume", "apply_inputs"):
            with self.assertRaisesRegex(AdmissionDenied, "WAIT_OR_INPUT_LEDGER_REQUIRED"):
                self.scheduler.reserve(identity, segment_id="one", operation=operation, request={})
        self.health.storage_fault("CHECKPOINT_FAULT")
        with self.assertRaisesRegex(AdmissionDenied, "BACKEND_NOT_READY"):
            self.scheduler.reserve(identity, segment_id="one", operation="start", request={})


if __name__ == "__main__":
    unittest.main()
