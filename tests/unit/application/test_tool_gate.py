"""Invocation gate decisions."""

import unittest

from devflow.application.tool_execution.gate import candidate_is_claimable, run_requires_stop


class ToolGateTests(unittest.TestCase):
    def setUp(self):
        self.invocation = {"call_id": "call", "execution_epoch": 2}

    def test_claim_requires_exact_started_reservation_once(self):
        row = {"status": "started", "invocation": self.invocation}
        self.assertTrue(candidate_is_claimable(self.invocation, self.invocation,
                                               already_claimed=False, stopped=False, row=row))
        self.assertFalse(candidate_is_claimable(self.invocation, self.invocation,
                                                already_claimed=True, stopped=False, row=row))
        self.assertFalse(candidate_is_claimable({"call_id": "other"}, self.invocation,
                                                already_claimed=False, stopped=False, row=row))

    def test_run_stops_on_any_lost_owner_fact(self):
        row = {"execution_epoch": 2, "worker_id": "worker", "cancel_requested_at": None,
               "status": "running", "stop_reason": None}
        self.assertFalse(run_requires_stop(row, self.invocation, worker_id="worker",
                                           healthy=True, lease_held=True, local_stop=False))
        self.assertTrue(run_requires_stop(row, self.invocation, worker_id="other",
                                          healthy=True, lease_held=True, local_stop=False))
        self.assertTrue(run_requires_stop(row, self.invocation, worker_id="worker",
                                          healthy=False, lease_held=True, local_stop=False))
