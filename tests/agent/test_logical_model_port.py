"""The new internal logical values cannot silently mix count or request fields."""

from dataclasses import asdict, replace
import subprocess
import sys
import unittest

from devflow.agent.logical_model import preparation
from devflow.runtime.ports.agent import ModelGraphError, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel


class LogicalModelPortTests(unittest.TestCase):
    def setUp(self):
        self.identity = GraphIdentity("run", "thread", 1, "devflow-run-graph-loop-only-v1", 7)
        self.request = ModelRoleRequest("request", "actor", "purpose")
        self.step = PreparedModelStep("request", "step", "actor", "input", "a" * 64)
        self.prepared = PreparedLogicalModel(self.identity, self.request, self.step, "receipt", "b" * 64, 1, 1)
        self.limit = ModelLoopLimit(self.identity, self.request, "refusal", "b" * 64, 1, 1)

    def test_exact_detached_roundtrip_and_framework_free_port(self):
        for result in (self.prepared, self.limit):
            self.assertEqual(preparation(asdict(result)), result)
            self.assertIsNot(preparation(asdict(result)), result)
        command = "import sys; import devflow.runtime.ports.logical_model; assert not any(x.split('.')[0] in {'langgraph','langchain_core','openai','contracts'} for x in sys.modules)"
        child = subprocess.run([sys.executable, "-c", command], capture_output=True, text=True, timeout=15)
        self.assertEqual(child.returncode, 0, child.stderr)

    def test_strict_counts_refs_and_original_request_linkage(self):
        for value in (True, False, 0, -1, 1.0, "1", 9007199254740992):
            with self.subTest(value=value), self.assertRaises(ModelGraphError):
                replace(self.prepared, ordinal=value)
            with self.subTest(value=value), self.assertRaises(ModelGraphError):
                replace(self.limit, max_loops=value)
        for value in ("", " ", "a" * 513, None):
            with self.subTest(value=value), self.assertRaises(ModelGraphError):
                replace(self.limit, decision_ref=value)
        for value in ("", "b" * 63, "B" * 64, "z" * 64, None):
            with self.subTest(value=value), self.assertRaises(ModelGraphError):
                replace(self.prepared, limits_ref=value)
        with self.assertRaises(ModelGraphError):
            replace(self.prepared, step=replace(self.step, role="reporter"))
        with self.assertRaises(ModelGraphError):
            replace(self.limit, consumed_loops=0)
        with self.assertRaises(ModelGraphError):
            replace(self.limit, consumed_loops=True)
        for result in (self.prepared, self.limit):
            for document in (None, {}, {**asdict(result), "unexpected": 1},
                             {**asdict(result), "identity": {**asdict(self.identity), "execution_epoch": True}}):
                with self.subTest(document=document), self.assertRaises(ModelGraphError):
                    preparation(document)
