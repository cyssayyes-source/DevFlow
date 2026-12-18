"""Durable owner retirement evidence rules."""

import unittest

from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.retirement import validate_retirement_facts


class ToolRetirementTests(unittest.TestCase):
    def setUp(self):
        self.identity = GraphIdentity("run", "thread", 2, "graph", 1)
        self.row = {
            "id": "call", "execution_epoch": 2, "worker_id": "worker", "status": "succeeded",
            "reservation_id": "reservation", "result": '{"outcome":"succeeded"}', "finished_at": "now",
        }
        self.arguments = dict(
            worker_id="worker",
            execution_identity=(2, "worker", "thread", "graph", 1),
            rows=[self.row], owned_calls={"call"}, cleanup_pending=set(),
            stopped={self.identity}, drained={self.identity}, closed=False, quiescent=False,
        )

    def test_terminal_owned_call_can_retire_with_redacted_result_hash(self):
        facts = validate_retirement_facts(self.identity, **self.arguments)
        self.assertEqual(facts["identity"]["run_id"], "run")
        self.assertEqual(facts["calls"][0]["id"], "call")
        self.assertNotEqual(facts["calls"][0]["result"], self.row["result"])

    def test_unknown_unowned_or_pending_cleanup_blocks_retirement(self):
        for mutate in (
            lambda row, args: row.update(status="unknown"),
            lambda row, args: args.update(owned_calls=set()),
            lambda row, args: args.update(cleanup_pending={"call"}),
        ):
            row, arguments = dict(self.row), dict(self.arguments)
            mutate(row, arguments)
            arguments["rows"] = [row]
            with self.subTest(status=row["status"], owned=tuple(arguments["owned_calls"]), cleanup=tuple(arguments["cleanup_pending"])):
                with self.assertRaisesRegex(AdmissionDenied, "TOOL_RETIREMENT_UNVERIFIED"):
                    validate_retirement_facts(self.identity, **arguments)
