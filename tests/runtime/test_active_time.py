"""One original monotonic interval bills a Run once across real transactions."""

from dataclasses import asdict, replace
import sqlite3
import unittest
from unittest.mock import patch

from devflow.runtime.active_time import RunActiveTime
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.scheduler import RunScheduler
from tests.runtime.support import RuntimeFixture
from tests.runtime import test_models as model_fixtures
from tests.integration.test_readonly_gateway import GatewayFixture


NS = 1_000_000_000
MAX_NS = 9_223_372_036_854_775_807


class ActiveTimeTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.run = self.new_run()
        self.identity = self.scheduler.schedule(self.run["id"])
        self.now = 100 * NS
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.now)

    def configure(self):
        self.timer.configure(self.identity)

    def apply(self, operation, *, commit=True):
        with self.db.transaction() as tx:
            result = operation(tx, self.identity)
            if commit:
                tx.commit()
            return result

    def snapshot(self, timer=None):
        with self.db.transaction() as tx:
            return (timer or self.timer).snapshot(tx, self.identity)

    def close(self, reason="pause", evidence=None, *, commit=True):
        return self.apply(lambda tx, identity: self.timer.close(tx, identity, reason=reason,
            evidence=evidence or {"kind": "trusted-test-quiescence", "identity": asdict(self.identity)}), commit=commit)

    def history(self):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM active_time_intervals ORDER BY ordinal")]

    def test_constructor_and_configure_do_not_bill_claimed_idle_time(self):
        self.assertFalse(self.apply(self.timer.managed))
        self.configure()
        self.assertTrue(self.apply(self.timer.managed))
        first = self.snapshot()
        self.now += 1000 * NS
        self.timer.configure(self.identity)
        self.assertEqual(self.snapshot(), first)
        self.assertEqual((first["total_ns"], first["limit_ns"], first["interval"]), (0, 60 * NS, None))
        self.apply(self.timer.checkpoint)
        self.assertEqual(self.snapshot(), first)
        self.assertEqual(self.history(), [])

    def test_nested_begin_tick_close_resume_charge_only_union_of_intervals(self):
        self.configure()
        self.apply(self.timer.begin)
        original = self.snapshot()
        self.now += 3 * NS
        self.apply(self.timer.begin)
        self.assertEqual(self.snapshot(), original)
        checkpoint = self.apply(self.timer.checkpoint)
        self.assertEqual(checkpoint["total_ns"], 3 * NS)
        self.assertEqual(self.apply(self.timer.checkpoint), checkpoint)
        self.now += 2 * NS
        closed = self.close()
        self.assertEqual((closed["total_ns"], closed["interval"]["status"]), (5 * NS, "closed"))
        self.now += 100 * NS
        self.assertEqual(self.close(), closed)
        self.assertEqual(self.apply(self.timer.checkpoint), closed)
        self.apply(self.timer.begin)
        self.now += NS
        ended = self.close("human")
        self.assertEqual((ended["total_ns"], ended["active_seconds"]), (6 * NS, 6.0))
        history = self.history()
        self.assertEqual(len(history), 2)
        self.assertEqual([row["high_water_ns"] - row["origin_ns"] for row in history], [5 * NS, NS])
        self.assertEqual([row["close_reason"] for row in history], ["pause", "human"])

    def test_checkpoint_and_close_rollback_do_not_lose_elapsed(self):
        self.configure()
        self.apply(self.timer.begin)
        self.now += NS
        self.assertEqual(self.apply(self.timer.checkpoint, commit=False)["total_ns"], NS)
        self.assertEqual(self.snapshot()["total_ns"], 0)
        self.now += NS
        self.assertEqual(self.apply(self.timer.checkpoint)["total_ns"], 2 * NS)
        self.now += NS
        self.close(commit=False)
        self.assertEqual((self.snapshot()["total_ns"], self.snapshot()["interval"]["status"]), (2 * NS, "open"))
        self.now += NS
        self.assertEqual(self.close()["total_ns"], 4 * NS)

    def test_checkpoint_change_tracks_persisted_version_across_rollback_and_idle(self):
        self.configure()
        idle, changed = self.apply(self.timer.checkpoint_with_change)
        self.assertFalse(changed)
        self.assertIsNone(idle["interval"])
        self.apply(self.timer.begin)
        before = self.snapshot()
        self.now += NS
        rolled_back, changed = self.apply(self.timer.checkpoint_with_change, commit=False)
        self.assertTrue(changed)
        self.assertEqual(rolled_back["total_ns"], NS)
        self.assertEqual(self.snapshot(), before)
        committed, changed = self.apply(self.timer.checkpoint_with_change)
        self.assertTrue(changed)
        self.assertEqual(committed, rolled_back)
        repeated, changed = self.apply(self.timer.checkpoint_with_change)
        self.assertFalse(changed)
        self.assertEqual(repeated, committed)
        closed = self.close()
        self.now += NS
        repeated, changed = self.apply(self.timer.checkpoint_with_change)
        self.assertFalse(changed)
        self.assertEqual(repeated, closed)

    def test_checkpoint_change_rechecks_lease_after_write_and_rolls_back_on_refusal(self):
        self.configure()
        self.apply(self.timer.begin)
        before = self.snapshot()
        self.now += NS
        with patch.object(self.scheduler.lease, "require_held", side_effect=[
                None, AdmissionDenied("INJECTED_LEASE_LOST")]):
            with self.assertRaisesRegex(AdmissionDenied, "INJECTED_LEASE_LOST"):
                self.apply(self.timer.checkpoint_with_change)
        self.assertEqual(self.snapshot(), before)
        committed, changed = self.apply(self.timer.checkpoint_with_change)
        self.assertTrue(changed)
        self.assertEqual(committed["total_ns"], NS)

    def test_failed_begin_is_not_billed_or_reused_as_committed_execution(self):
        self.configure()
        with self.db.transaction() as tx:
            self.timer.begin(tx, self.identity)
            lost = self.timer.snapshot(tx, self.identity)["interval"]["id"]
        self.assertEqual(self.history(), [])
        self.now += 40 * NS
        self.apply(self.timer.begin)
        current = self.snapshot()
        self.assertNotEqual(current["interval"]["id"], lost)
        self.now += NS
        self.assertEqual(self.close()["total_ns"], NS)

    def test_repeated_begin_rollbacks_retain_only_bounded_per_run_anchors(self):
        self.configure()
        for _ in range(100):
            self.apply(self.timer.begin, commit=False)
            self.now += NS
        self.assertEqual(self.history(), [])
        self.assertEqual(self.snapshot()["total_ns"], 0)
        self.assertEqual(len(self.timer._anchors), 1)
        self.apply(self.timer.begin)
        self.now += NS
        self.assertEqual(self.close()["total_ns"], NS)

    def test_begin_after_close_rollback_preserves_original_interval_and_elapsed(self):
        self.configure()
        self.apply(self.timer.begin)
        original = self.snapshot()["interval"]
        self.now += 2 * NS
        self.close(commit=False)
        self.now += 3 * NS
        self.apply(self.timer.begin)
        self.assertEqual(self.snapshot()["interval"], original)
        self.assertEqual(self.close()["total_ns"], 5 * NS)
        self.assertEqual(len(self.timer._anchors), 1)

    def test_close_and_rebegin_in_one_rolled_back_transaction_keeps_original_anchor(self):
        self.configure()
        self.apply(self.timer.begin)
        original = self.snapshot()["interval"]
        with self.db.transaction() as tx:
            for _ in range(100):
                self.now += 1
                self.timer.close(tx, self.identity, reason="pause", evidence={"stopped": True})
                self.timer.begin(tx, self.identity)
            self.assertNotEqual(self.timer.snapshot(tx, self.identity)["interval"]["id"], original["id"])
            self.assertEqual(len(self.timer._anchors), 1)
        self.assertEqual(self.snapshot()["interval"], original)
        self.now += NS
        self.apply(self.timer.begin)
        self.assertEqual(self.close()["total_ns"], NS + 100)
        self.assertEqual(len(self.history()), 1)

    def test_repeated_committed_intervals_do_not_retain_old_in_memory_anchors(self):
        self.configure()
        for _ in range(100):
            self.apply(self.timer.begin)
            self.now += 1
            self.close()
        self.assertEqual(self.snapshot()["total_ns"], 100)
        self.assertEqual(len(self.history()), 100)
        self.assertEqual(len(self.timer._anchors), 1)

    def test_injected_sql_failure_rolls_back_interval_high_water_and_projection(self):
        self.configure()
        self.apply(self.timer.begin)
        self.now += NS
        with self.db.transaction() as tx:
            tx.execute("CREATE TRIGGER fail_budget_projection BEFORE UPDATE ON budget_accounts "
                "BEGIN SELECT RAISE(ABORT,'injected projection failure'); END")
            tx.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "injected projection failure"):
            self.apply(self.timer.checkpoint)
        self.assertEqual(self.snapshot()["total_ns"], 0)
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER fail_budget_projection")
            tx.commit()
        self.now += NS
        self.assertEqual(self.apply(self.timer.checkpoint)["total_ns"], 2 * NS)

    def test_fresh_instance_rejects_open_origin_but_can_read_durable_facts(self):
        self.configure()
        self.apply(self.timer.begin)
        self.now += NS
        original = self.apply(self.timer.checkpoint)
        fresh = RunActiveTime(self.scheduler, monotonic_ns=lambda: 1)
        self.assertEqual(self.snapshot(fresh), original)
        for operation in (fresh.begin, fresh.checkpoint, fresh.require_available,
                lambda tx, identity: fresh.close(tx, identity, reason="terminal", evidence={"stopped": True})):
            with self.subTest(operation=operation.__name__), self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_OWNER_LOST"):
                self.apply(operation)
        self.assertEqual(self.snapshot(), original)
        self.now += NS
        self.assertEqual(self.close()["total_ns"], 2 * NS)

    def test_fresh_instance_resumes_closed_total_with_new_monotonic_origin(self):
        self.configure()
        self.apply(self.timer.begin)
        self.now += 7 * NS
        closed = self.close()
        fresh = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.now)
        self.now = 1
        self.assertEqual(self.snapshot(fresh), closed)
        self.apply(fresh.begin)
        self.now += 3 * NS
        self.assertEqual(self.apply(fresh.checkpoint)["total_ns"], 10 * NS)
        self.assertEqual(self.history()[0]["high_water_ns"] - self.history()[0]["origin_ns"], 7 * NS)

    def test_clock_boolean_float_negative_overflow_and_backward_fail_without_writes(self):
        self.configure()
        for value in (True, 1.0, -1, MAX_NS + 1):
            with self.subTest(value=value):
                self.now = value
                with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_CLOCK_INVALID"):
                    self.apply(self.timer.begin)
                self.assertEqual(self.history(), [])
        self.now = 100
        self.apply(self.timer.begin)
        self.now = 200
        before = self.apply(self.timer.checkpoint)
        self.now = 199
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_CLOCK_BACKWARD"):
            self.apply(self.timer.checkpoint)
        self.assertEqual(self.snapshot(), before)
        self.now = 300
        self.apply(self.timer.checkpoint, commit=False)
        self.now = 299
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_CLOCK_BACKWARD"):
            self.apply(self.timer.checkpoint)
        self.assertEqual(self.snapshot(), before)

    def test_exact_limit_blocks_without_authorizing_or_resetting_consumption(self):
        self.configure()
        self.apply(self.timer.begin)
        self.now += 60 * NS - 1
        self.apply(self.timer.require_available)
        self.assertEqual(self.snapshot()["total_ns"], 0)
        self.now += 1
        with self.assertRaisesRegex(AdmissionDenied, "RUN_ACTIVE_TIME_EXCEEDED"):
            self.apply(self.timer.require_available)
        self.assertEqual(self.snapshot()["total_ns"], 0)
        self.assertEqual(self.apply(self.timer.checkpoint)["total_ns"], 60 * NS)
        self.now += NS
        self.assertEqual(self.close("terminal")["total_ns"], 61 * NS)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_ACTIVE_TIME_EXCEEDED"):
            self.apply(self.timer.begin)

    def large_limit_run(self, seconds):
        request = {"text": "Inspect workspace", "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": seconds,
                "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared = self.service.prepare("third", request, binding=self.binding, catalog=self.catalog,
            graph_version="runtime-fixture-v1", state_schema_version=1, capabilities=frozenset())
        self.run = self.service.create("third", request, idempotency_key="large-limit", prepared=prepared)
        self.identity = self.scheduler.schedule(self.run["id"])

    def test_unrepresentable_limit_is_rejected_without_enrollment(self):
        self.large_limit_run(MAX_NS // NS + 1)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_LIMIT_UNREPRESENTABLE"):
            self.configure()
        self.assertFalse(self.apply(self.timer.managed))

    def test_cumulative_overflow_preserves_previous_interval_and_total(self):
        self.large_limit_run(MAX_NS // NS)
        self.configure()
        self.now = 0
        self.apply(self.timer.begin)
        self.now = (MAX_NS // NS - 1) * NS
        self.close()
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.now)
        self.now = 0
        self.apply(self.timer.begin)
        before = self.snapshot()
        self.now = 3 * NS
        for operation in (self.timer.checkpoint, self.timer.require_available):
            with self.subTest(operation=operation.__name__), self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_OVERFLOW"):
                self.apply(operation)
        self.assertEqual(self.snapshot(), before)

    def test_mode_limit_interval_identity_and_closed_history_are_immutable(self):
        self.configure()
        self.apply(self.timer.begin)
        self.now += NS
        before = self.close()
        statements = (
            "UPDATE active_time_runs SET limit_ns=limit_ns+1",
            "UPDATE active_time_runs SET mode='other'",
            "DELETE FROM active_time_runs", "DELETE FROM active_time_intervals",
            "UPDATE active_time_intervals SET origin_ns=origin_ns+1",
            "UPDATE active_time_intervals SET execution_epoch=execution_epoch+1",
            "UPDATE active_time_intervals SET high_water_ns=high_water_ns+1",
            "UPDATE active_time_intervals SET close_evidence='{}'",
            "UPDATE budget_accounts SET active_seconds=active_seconds+1",
            "UPDATE active_time_runs SET total_ns=0,version=version+1",
        )
        for sql in statements:
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
                tx.execute(sql)
        self.assertEqual(self.snapshot(), before)

    def test_configure_rejects_all_existing_budget_consumption_or_reservation(self):
        for field in ("model_attempts", "consumed_tokens", "reserved_tokens", "active_seconds", "reserved_seconds"):
            with self.subTest(field=field):
                with self.db.transaction() as tx:
                    tx.execute("INSERT OR IGNORE INTO budget_accounts(run_id) VALUES(?)", (self.run["id"],))
                    tx.execute(f"UPDATE budget_accounts SET {field}=1 WHERE run_id=?", (self.run["id"],))
                    tx.commit()
                with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_LEGACY_CONSUMPTION"):
                    self.configure()
                with self.db.transaction() as tx:
                    tx.execute(f"UPDATE budget_accounts SET {field}=0 WHERE run_id=?", (self.run["id"],))
                    tx.commit()
        self.configure()

    def test_graph_reservation_history_prevents_initial_enrollment(self):
        self.scheduler.reserve(self.identity, segment_id="before-enrollment", operation="start",
            request={"initial": {"identity": asdict(self.identity)}})
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_EXECUTION_HISTORY_PRESENT"):
            self.configure()

    def test_wrong_identity_worker_or_missing_claim_cannot_enroll_or_charge(self):
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_IDENTITY_CONFLICT"):
            self.timer.configure(replace(self.identity, execution_epoch=2))
        other = RunActiveTime(RunScheduler(self.db, self.health, self.lease, worker_id="other"))
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_IDENTITY_CONFLICT"):
            other.configure(self.identity)
        with self.db.transaction() as tx:
            tx.execute("DELETE FROM workspace_claims WHERE run_id=?", (self.run["id"],))
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "WORKSPACE_CLAIM_REQUIRED"):
            self.configure()

    def test_configure_only_survives_new_current_epoch_without_replacing_mode(self):
        self.configure()
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET execution_epoch=execution_epoch+1,worker_id='new-worker' WHERE id=?", (self.run["id"],))
            tx.commit()
        identity = replace(self.identity, execution_epoch=2)
        scheduler = RunScheduler(self.db, self.health, self.lease, worker_id="new-worker")
        timer = RunActiveTime(scheduler, monotonic_ns=lambda: 10)
        timer.configure(identity)
        with self.db.transaction() as tx:
            timer.begin(tx, identity)
            facts = timer.snapshot(tx, identity)
            tx.commit()
        self.assertEqual((facts["total_ns"], facts["limit_ns"], facts["interval"]["execution_epoch"],
            facts["interval"]["worker_id"]), (0, 60 * NS, 2, "new-worker"))

    def test_existing_closed_interval_never_crosses_epochs(self):
        self.configure()
        self.apply(self.timer.begin)
        self.close()
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET execution_epoch=execution_epoch+1 WHERE id=?", (self.run["id"],))
            tx.commit()
        fresh = RunActiveTime(self.scheduler)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_IDENTITY_CONFLICT"), self.db.transaction() as tx:
            fresh.begin(tx, replace(self.identity, execution_epoch=2))

    def test_close_requires_bounded_explicit_reason_and_preserves_first_evidence(self):
        self.configure()
        self.apply(self.timer.begin)
        before = self.snapshot()
        for reason, evidence in (("waiting_input", {"ok": True}), ("pause", {}), ("pause", {"oversize": "x" * 65536})):
            with self.subTest(reason=reason, size=len(str(evidence))):
                with self.assertRaises(AdmissionDenied):
                    self.apply(lambda tx, identity: self.timer.close(tx, identity, reason=reason, evidence=evidence))
        self.assertEqual(self.snapshot(), before)
        self.close()
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_CLOSE_CONFLICT"):
            self.close("terminal")


class ExistingModelHistoryTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    make_gateway = model_fixtures.ModelGatewayTests.make_gateway
    prepare = model_fixtures.ModelGatewayTests.prepare
    publish = model_fixtures.ModelGatewayTests.publish
    factory = model_fixtures.ModelGatewayTests.factory

    def setUp(self):
        model_fixtures.ModelGatewayTests.setUp(self)

    async def test_model_preparation_or_attempt_cannot_be_reenrolled(self):
        timer = RunActiveTime(self.scheduler)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_EXECUTION_HISTORY_PRESENT"):
            timer.configure(self.identity)
        await self.gateway.request_once(self.identity, self.prepared)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_EXECUTION_HISTORY_PRESENT"):
            timer.configure(self.identity)


class ExistingToolHistoryTests(GatewayFixture, unittest.TestCase):
    def setUp(self):
        self.setup_gateway(portable=True)

    def test_existing_tool_plan_prevents_initial_enrollment(self):
        self.gateway.plan(self.prepare())
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_EXECUTION_HISTORY_PRESENT"):
            RunActiveTime(self.scheduler).configure(self.identity)


if __name__ == "__main__":
    unittest.main()
