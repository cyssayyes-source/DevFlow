"""Check design types and wiring, without exercising any business operation."""

from __future__ import annotations

import importlib.util
import unittest
from dataclasses import replace
from typing import get_type_hints, is_typeddict
from unittest.mock import patch

from . import graph_state, stategraph


class DesignShapeTests(unittest.TestCase):
    def test_every_typed_dict_resolves_and_graph_io_is_a_projection(self):
        for name, value in vars(graph_state).items():
            if is_typeddict(value):
                with self.subTest(type=name):
                    get_type_hints(value, include_extras=True)
        for spec in stategraph.SPECS:
            channels = get_type_hints(spec.schema)
            self.assertLessEqual(get_type_hints(spec.input_schema).keys(), channels.keys())
            self.assertLessEqual(get_type_hints(spec.output_schema).keys(), channels.keys())

    def test_topology_has_no_unreachable_or_implicit_success_path(self):
        stategraph.validate_specs()

    def test_root_cannot_end_before_the_runtime_completion_transaction(self):
        root = next(spec for spec in stategraph.SPECS if spec.name == "RunGraph")
        self.assertIn(("completion_boundary", "completion_gate"), root.edges)
        self.assertIn("completion_gate", root.before)
        invalid = replace(root, edges=(*root.edges, ("completion_boundary", stategraph.END)))
        with patch.object(stategraph, "SPECS", tuple(invalid if spec is root else spec for spec in stategraph.SPECS)):
            with self.assertRaises(ValueError):
                stategraph.validate_specs()

    def test_tool_reservation_and_dispatch_are_one_operation(self):
        tool = next(spec for spec in stategraph.SPECS if spec.name == "ToolCycleGraph")
        self.assertIn("reserve_tool_start", tool.before)
        self.assertNotIn("execute_one_tool", tool.before)
        self.assertNotIn("reserve_tool_start", tool.after)
        self.assertIn("persist_tool_observation", tool.after)

    def test_model_and_input_confirmation_have_distinct_durable_boundaries(self):
        model = next(spec for spec in stategraph.SPECS if spec.name == "ModelCallGraph")
        sync = next(spec for spec in stategraph.SPECS if spec.name == "InputSyncGraph")
        self.assertIn("request_once", model.before)
        self.assertIn("request_once", model.after)
        self.assertIn("append_inputs_once", sync.after)
        self.assertIn(("append_inputs_once", "require_confirmed_batch"), sync.edges)

    @unittest.skipUnless(importlib.util.find_spec("langgraph"), "LangGraph is an optional design-check dependency")
    def test_real_langgraph_compiles_every_graph_and_keeps_root_gate(self):
        from langgraph.checkpoint.memory import InMemorySaver

        def unbound_node(value):
            raise AssertionError("Design compile check must not execute application nodes")

        nodes = {}
        routes = {}
        for spec in stategraph.SPECS:
            children = {child.node for child in spec.children}
            nodes.update({f"{spec.name}.{node}": unbound_node for node in spec.nodes if node not in children})
            routes.update({f"{spec.name}.{branch.route}": unbound_node for branch in spec.branches})
        compiled_calls = []

        def wrap(key, child):
            compiled_calls.append((key, child))
            return unbound_node

        graph = stategraph.build_run_graph(nodes, routes, wrap, InMemorySaver())
        self.assertEqual({child.name for _, child in compiled_calls} | {graph.name}, {spec.name for spec in stategraph.SPECS})
        self.assertIn("completion_gate", graph.interrupt_before_nodes)
        self.assertFalse(any(target == stategraph.END for _, target in graph.builder.edges))
        for branches in graph.builder.branches.values():
            for branch in branches.values():
                self.assertNotIn(stategraph.END, branch.ends.values())


if __name__ == "__main__":
    unittest.main()
