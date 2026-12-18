"""Frozen budget compatibility and explicit loop-only policy parsing."""

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import sqlite3
import unittest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.application.runs.limits import CumulativeBudget, RunLimits, limits_from_configuration
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from tests.runtime.support import RuntimeFixture


BUDGET = {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
          "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
          "deadline_seconds": 600, "max_graph_steps": 30}
NOW = datetime(2026, 12, 7, tzinfo=timezone.utc)
DEADLINE = "2026-12-07T00:10:00Z"


class RunLimitPolicyTests(unittest.TestCase):
    def test_legacy_policy_keeps_all_limits_exact_boundary_and_original_deadline_text(self):
        configuration = {"schema_version": 1, "budget": BUDGET, "deadline_at": DEADLINE}
        limits = limits_from_configuration(configuration)
        self.assertEqual(asdict(limits.budget), BUDGET)
        self.assertIsNone(limits.max_loops)
        self.assertFalse(limits.deadline_exceeded(NOW + timedelta(seconds=599, microseconds=999999)))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_DEADLINE_EXCEEDED"):
            limits.require_time(NOW + timedelta(seconds=600))
        self.assertEqual(limits.invocation_deadline(now=NOW, timeout_ms=5000), DEADLINE)
        configuration["budget"] = {}
        self.assertEqual(asdict(limits.budget), BUDGET)

    def test_loop_only_has_no_cumulative_budget_or_run_deadline_but_bounds_each_invocation(self):
        limits = limits_from_configuration({"schema_version": 2,
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 7}, "deadline_at": None})
        self.assertIsNone(limits.budget)
        self.assertIsNone(limits.deadline)
        self.assertEqual(limits.max_loops, 7)
        future = NOW + timedelta(days=365 * 20)
        limits.require_time(future)
        self.assertFalse(limits.deadline_exceeded(future))
        self.assertEqual(limits.invocation_deadline(now=NOW, timeout_ms=1234), "2026-12-07T00:00:01.234000Z")
        self.assertEqual(limits.invocation_deadline(now=NOW + timedelta(seconds=3), timeout_ms=1234),
                         "2026-12-07T00:00:04.234000Z")

    def test_unknown_missing_mixed_and_inexact_policies_never_become_unlimited(self):
        old = {"schema_version": 1, "budget": BUDGET, "deadline_at": DEADLINE}
        new = {"schema_version": 2, "execution_limits": {"mode": "loop_only.v1", "max_loops": 7}, "deadline_at": None}
        invalid = [{}, old | {"schema_version": True}, old | {"schema_version": 1.0},
            old | {"schema_version": 3}, old | {"deadline_at": None}, old | {"deadline_at": "not-a-time"},
            old | {"deadline_at": "2026-12-07T00:00:00"}, old | {"execution_limits": new["execution_limits"]},
            new | {"budget": None}, new | {"budget": BUDGET}, new | {"deadline_at": DEADLINE},
            {key: value for key, value in new.items() if key != "deadline_at"}]
        for maximum in (True, False, 0, -1, 1.0, "7", None, 9007199254740992):
            invalid.append(new | {"execution_limits": {"mode": "loop_only.v1", "max_loops": maximum}})
        for key in BUDGET:
            invalid.append(old | {"budget": BUDGET | {key: True}})
            invalid.append(old | {"budget": BUDGET | {key: 1.0}})
        for value in ({}, {"mode": "future", "max_loops": 7},
                      {"mode": "loop_only.v1", "max_loops": 7, "max_attempts": 100}):
            invalid.append(new | {"execution_limits": value})
        for configuration in invalid:
            with self.subTest(configuration=configuration), self.assertRaisesRegex(StorageError, "RUN_LIMITS_CORRUPT"):
                limits_from_configuration(configuration)

    def test_direct_values_and_technical_timeout_inputs_are_strict(self):
        limit = RunLimits("loop_only.v1", None, 1, None)
        for updates in ({"mode": "future"}, {"budget": CumulativeBudget(**BUDGET)},
                        {"deadline_at": DEADLINE}, {"max_loops": True}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                replace(limit, **updates)
        for timeout in (True, 0, -1, 1.0, 3_600_001):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                limit.invocation_deadline(now=NOW, timeout_ms=timeout)
        with self.assertRaises(ValueError):
            limit.require_time(NOW.replace(tzinfo=None))
        with self.assertRaises(ValueError):
            limit.invocation_deadline(now=datetime.max.replace(tzinfo=timezone.utc), timeout_ms=1000)


class RunLimitStorageTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.run_id = self.new_run()["id"]

    def test_actual_legacy_run_reads_exact_policy_without_writes(self):
        with self.db.snapshot() as reader:
            before = tuple(reader.iterdump())
            limits = read_run_limits(reader, self.run_id)
            self.assertEqual(limits, limits_from_configuration(self.service.configuration(self.run_id)))
            self.assertEqual(asdict(limits.budget), BUDGET)
            self.assertEqual(tuple(reader.iterdump()), before)
            with self.assertRaisesRegex(AdmissionDenied, "RUN_CONFIGURATION_UNAVAILABLE"):
                read_run_limits(reader, "missing")

    def test_source_hash_duplicate_json_and_sql_projection_corruption_are_storage_faults(self):
        with self.db.snapshot() as reader:
            original = dict(reader.execute("SELECT * FROM run_configurations WHERE run_id=?", (self.run_id,)).fetchone())
        configuration = json.loads(original["config_snapshot"])
        mutations = [{"config_hash": "0" * 64}, {"budget_limits": json.dumps(BUDGET | {"max_graph_steps": 31})},
                     {"budget_limits": json.dumps(BUDGET | {"max_graph_steps": 30.0})},
                     {"deadline_at": DEADLINE}, {"budget_limits": "[]"}]
        wrong_run = json.dumps(configuration | {"run_id": "other"})
        duplicate = original["config_snapshot"][:-1] + ',"schema_version":1}'
        for content in (wrong_run, duplicate):
            mutations.append({"config_snapshot": content, "config_hash": sha256(content.encode()).hexdigest()})
        for mutation in mutations:
            with self.subTest(mutation=tuple(mutation)), self.db.transaction() as tx:
                # Roll back the guard removal and injected source damage together.
                tx.execute("DROP TRIGGER immutable_run_configuration")
                fields = ",".join(key + "=?" for key in mutation)
                tx.execute("UPDATE run_configurations SET " + fields + " WHERE run_id=?", (*mutation.values(), self.run_id))
                with self.assertRaisesRegex(StorageError, "RUN_LIMITS_CORRUPT"):
                    read_run_limits(tx, self.run_id)
        with self.db.snapshot() as reader:
            self.assertEqual(dict(reader.execute("SELECT * FROM run_configurations WHERE run_id=?", (self.run_id,)).fetchone()), original)

    def test_sql_reader_accepts_only_null_projection_for_explicit_new_mode(self):
        # This isolates the reader's new column semantics; production migration is separate.
        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        connection.row_factory = sqlite3.Row
        connection.execute("CREATE TABLE run_configurations(run_id TEXT,config_snapshot TEXT,config_hash TEXT,"
                           "budget_limits TEXT,deadline_at TEXT)")
        value = {"run_id": "new", "schema_version": 2,
                 "execution_limits": {"mode": "loop_only.v1", "max_loops": 10}, "deadline_at": None}
        content = json.dumps(value)
        connection.execute("INSERT INTO run_configurations VALUES(?,?,?,NULL,NULL)",
                           ("new", content, sha256(content.encode()).hexdigest()))
        self.assertEqual(read_run_limits(connection, "new"), RunLimits("loop_only.v1", None, 10, None))
        for budget, deadline in (("null", None), ("{}", None), (None, DEADLINE)):
            connection.execute("UPDATE run_configurations SET budget_limits=?,deadline_at=?", (budget, deadline))
            with self.subTest(budget=budget, deadline=deadline), self.assertRaisesRegex(StorageError, "RUN_LIMITS_CORRUPT"):
                read_run_limits(connection, "new")


if __name__ == "__main__":
    unittest.main()
