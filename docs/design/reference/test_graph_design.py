"""Check design types and wiring, without exercising any business operation."""

from __future__ import annotations

import importlib.util
import unittest
from dataclasses import replace
from typing import get_args, get_type_hints, is_typeddict
from unittest.mock import patch

from . import graph_state, stategraph, tool_harness


class DesignShapeTests(unittest.TestCase):
    def test_every_typed_dict_resolves_and_graph_io_is_a_projection(self):
        for module in (graph_state, tool_harness):
            for name, value in vars(module).items():
                if is_typeddict(value):
                    with self.subTest(module=module.__name__, type=name):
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

    def test_only_allow_reaches_tool_reservation_and_waits_revalidate(self):
        tool = next(spec for spec in stategraph.SPECS if spec.name == "ToolCycleGraph")
        policy = next(branch for branch in tool.branches if branch.route == "tool_policy")
        routes = dict(policy.targets)
        result_kinds = {
            get_args(get_type_hints(result)["kind"])[0]
            for result in get_args(graph_state.ToolPolicyResult)
        }
        self.assertEqual(set(routes), result_kinds)
        self.assertEqual(routes["allow"], "reserve_tool_start")
        self.assertEqual(routes["require_approval"], "approval")
        self.assertEqual(routes["deny"], "record_not_executed")
        self.assertEqual(routes["stale"], "close_unexecuted_calls")
        self.assertEqual(routes["fault"], "report_control")
        incoming = {source for source, target in tool.edges if target == "reserve_tool_start"}
        incoming.update(
            branch.source for branch in tool.branches
            if any(target == "reserve_tool_start" for _, target in branch.targets)
        )
        self.assertEqual(incoming, {"validate_call"})
        self.assertIn(("approval", "recheck_after_wait"), tool.edges)
        wait = next(branch for branch in tool.branches if branch.route == "wait_basis")
        self.assertEqual(dict(wait.targets)["valid"], "validate_call")

    def test_policy_snapshot_and_authorization_sources_remain_distinct(self):
        for shape in (graph_state.RunInput, graph_state.GraphFrame):
            self.assertIs(get_type_hints(shape)["execution_policy"], graph_state.ExecutionPolicySnapshot)
        self.assertEqual(set(get_args(graph_state.PermissionPreset)), {"deny", "ask", "allow"})
        self.assertNotIn("approval_id", get_type_hints(graph_state.PolicyAuthorization))
        approval = get_type_hints(graph_state.ApprovalAuthorization)
        self.assertLessEqual({"approval_id", "approval_revision", "binding_hash", "expires_at"}, approval.keys())
        self.assertIs(get_type_hints(graph_state.ApprovalWait)["permission_binding"], graph_state.ToolPermissionBinding)

    def test_model_and_input_confirmation_have_distinct_durable_boundaries(self):
        model = next(spec for spec in stategraph.SPECS if spec.name == "ModelCallGraph")
        sync = next(spec for spec in stategraph.SPECS if spec.name == "InputSyncGraph")
        self.assertIn("request_once", model.before)
        self.assertIn("request_once", model.after)
        self.assertIn("append_inputs_once", sync.after)
        self.assertIn(("append_inputs_once", "require_confirmed_batch"), sync.edges)

    def test_catalog_and_tool_identity_survive_every_execution_boundary(self):
        for shape in (graph_state.RunInput, graph_state.GraphFrame, graph_state.ModelRequest):
            self.assertIs(get_type_hints(shape)["tool_catalog"], graph_state.ToolCatalogSnapshot)
        for shape in (
            graph_state.PlannedCall, graph_state.ToolPermissionBinding,
            tool_harness.ToolExposure, tool_harness.ReservedInvocation,
            tool_harness.ResultIdentity,
        ):
            with self.subTest(type=shape.__name__):
                self.assertIs(get_type_hints(shape)["tool"], graph_state.ToolRef)
        self.assertIs(get_type_hints(graph_state.ToolRef)["tool_id"], str)
        self.assertNotIn("definition_ref", get_type_hints(tool_harness.ToolDefinition))

    def test_background_start_cannot_claim_completed_execution(self):
        variants = get_args(tool_harness.AdapterResult)
        kinds = [get_args(get_type_hints(variant)["kind"])[0] for variant in variants]
        self.assertEqual(len(set(kinds)), len(variants))
        self.assertNotIn("outcome", get_type_hints(tool_harness.ProcessStartedResult))
        self.assertNotIn("outcome", get_type_hints(tool_harness.UnknownResult))
        self.assertIs(get_type_hints(tool_harness.ProcessStartedResult)["process"], tool_harness.ManagedProcessRef)

    def test_wait_selection_runs_after_the_prepared_boundary(self):
        human = next(spec for spec in stategraph.SPECS if spec.name == "HumanInteractionGraph")
        self.assertIn("prepare_wait", human.after)
        self.assertIn(("prepare_wait", "recheck_wait_entry"), human.edges)
        branch = next(branch for branch in human.branches if branch.route == "before_wait")
        self.assertEqual(branch.source, "recheck_wait_entry")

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


@unittest.skipUnless(importlib.util.find_spec("langgraph"), "LangGraph is an optional design-check dependency")
class HumanWaitExecutionTests(unittest.TestCase):
    """Exercise the real wiring with a controlled ledger, not database admission."""

    def _prepared_wait(self):
        from langgraph.checkpoint.memory import InMemorySaver
        from langgraph.graph import StateGraph
        from langgraph.types import interrupt

        artifact = {"artifact_id": "fixture", "sha256": "a" * 64, "size_bytes": 1, "classification": "restricted_raw"}
        confirmed = {"applied_input_seq": 0, "context_revision": 0, "confirmation_ref": None}
        basis = {
            "run_id": "run", "execution_epoch": 1, "inputs": confirmed,
            "sources": {"assembly_id": "assembly", "source_validity_digest": "b" * 64, "manifest_ref": artifact},
            "plan": None, "step": None, "evidence_digest": "c" * 64,
        }
        binding = {"kind": "question", "question_id": "question", "question_revision": 1, "basis": basis, "wait_ref": artifact}
        frame = {
            "identity": {"run_id": "run", "session_id": "session", "workspace_id": "workspace", "graph_thread_id": "run", "execution_epoch": 1, "graph_version": "test", "state_schema_version": 1},
            "execution_policy": {"policy_id": "policy", "version": 1, "preset": "ask", "execution_mode": "controlled_local", "execution_policy_digest": "d" * 64, "snapshot_ref": artifact},
            "tool_catalog": {"catalog_id": "catalog", "version": 1, "catalog_digest": "e" * 64, "manifest_ref": artifact},
            "confirmed": confirmed, "graph_input": {"applied_input_seq": 0, "context_revision": 0, "last_batch_id": None},
            "initial_context_ref": artifact, "plan": None, "step": None,
            "messages_ref": artifact, "observations_ref": artifact, "acceptance_ref": artifact,
            "loop": {"policy_ref": artifact, "counters_ref": artifact, "counters_version": 1},
        }
        ledger = {"status": "preparing", "entry_granted": False, "interrupted": False, "stopped_unentered": False, "withdraw_after_grant": False, "fail_before_interrupt": False, "consumed": []}
        visits = []

        def prepare(_value):
            visits.append("prepare")
            return {"wait_binding": binding, "resume_intent": None, "wait_route": None, "entry_outcome": None}

        def recheck(_value):
            visits.append("recheck")
            route = "withdrawn_unentered" if ledger["status"] in {"withdrawn", "expired"} else "wait"
            if route == "wait":
                ledger["entry_granted"] = True
                if ledger["withdraw_after_grant"]:
                    ledger["status"] = "withdrawn"
            return {"wait_route": route}

        def await_human(_value):
            visits.append("await_human")
            if ledger["stopped_unentered"] and not ledger["interrupted"]:
                self.assertIn(ledger["status"], {"withdrawn", "expired"})
                return {"entry_outcome": "withdrawn_unentered", "resume_intent": None}
            self.assertTrue(ledger["entry_granted"])
            if ledger["fail_before_interrupt"]:
                ledger["fail_before_interrupt"] = False
                raise RuntimeError("Controlled stop before interrupt")
            ledger["interrupted"] = True
            intent = interrupt({"question_id": binding["question_id"]})
            return {"entry_outcome": "consumed", "resume_intent": intent}

        def settle(_value):
            visits.append("settle_unentered")
            self.assertFalse(ledger["interrupted"])
            return {"wait_result": {"kind": "unentered_withdrawal", "binding": binding, "consumption_ref": artifact}}

        def consume(value):
            visits.append("consume")
            ledger["consumed"].append(value["resume_intent"])
            return {"wait_result": {"kind": "consumed", "binding": binding, "consumption_ref": artifact}}

        spec = next(spec for spec in stategraph.SPECS if spec.name == "HumanInteractionGraph")
        nodes = {
            "validate_wait_basis": lambda _value: {}, "prepare_wait": prepare,
            "recheck_wait_entry": recheck, "settle_unentered_wait": settle,
            "await_human": await_human, "record_wait_consumption": consume,
            "post_wait_boundary": lambda _value: {},
        }
        routes = {"before_wait": lambda value: value["wait_route"], "wait_entry_outcome": lambda value: value["entry_outcome"]}
        builder = StateGraph(spec.schema, input_schema=spec.input_schema, output_schema=spec.output_schema)
        for name in spec.nodes:
            builder.add_node(name, nodes[name])
        builder.add_edge(stategraph.START, spec.entry)
        for source, target in spec.edges:
            builder.add_edge(source, target)
        for branch in spec.branches:
            builder.add_conditional_edges(branch.source, routes[branch.route], dict(branch.targets))
        graph = builder.compile(checkpointer=InMemorySaver(), interrupt_before=list(spec.before), interrupt_after=list(spec.after))
        config = {"configurable": {"thread_id": "wait-test"}}
        graph.invoke({"frame": frame, "request_ref": artifact}, config)
        graph.invoke(None, config)
        self.assertEqual(graph.get_state(config).next, ("recheck_wait_entry",))
        self.assertEqual(visits, ["prepare"])
        return graph, config, ledger, visits, binding, artifact

    def test_withdrawal_or_expiry_while_parked_never_creates_interrupt(self):
        for status in ("withdrawn", "expired"):
            with self.subTest(status=status):
                graph, config, ledger, visits, _, _ = self._prepared_wait()
                ledger["status"] = status
                result = graph.invoke(None, config)
                self.assertEqual(result["wait_result"]["kind"], "unentered_withdrawal")
                self.assertEqual(graph.get_state(config).next, ())
                self.assertNotIn("__interrupt__", result)
                self.assertEqual(visits, ["prepare", "recheck", "settle_unentered"])
                self.assertEqual(ledger["consumed"], [])

    def test_answer_and_entered_withdrawal_consume_the_original_interrupt(self):
        from langgraph.types import Command

        for kind in ("answer", "withdraw"):
            with self.subTest(kind=kind):
                graph, config, ledger, visits, binding, artifact = self._prepared_wait()
                result = graph.invoke(None, config)
                original_interrupt = result["__interrupt__"][0].id
                self.assertEqual(graph.get_state(config).next, ("await_human",))
                ledger["status"] = "answered" if kind == "answer" else "withdrawn"
                intent = {"kind": kind, "binding": binding, "intent_id": "intent", "expected_checkpoint_ref": graph.get_state(config).config["configurable"]["checkpoint_id"], "expected_interrupt_ref": original_interrupt, "payload_ref": artifact}
                graph.invoke(Command(resume={original_interrupt: intent}), config)
                result = graph.invoke(None, config)
                self.assertEqual(result["wait_result"]["kind"], "consumed")
                self.assertEqual(graph.get_state(config).next, ())
                self.assertEqual(ledger["consumed"], [intent])
                self.assertEqual(visits.count("await_human"), 2)
                self.assertNotIn("settle_unentered", visits)

    def test_withdrawal_after_entry_dispatch_does_not_forge_unentered_evidence(self):
        graph, config, ledger, visits, _, _ = self._prepared_wait()
        ledger["withdraw_after_grant"] = True
        result = graph.invoke(None, config)
        self.assertTrue(result["__interrupt__"])
        self.assertEqual(ledger["status"], "withdrawn")
        self.assertNotIn("settle_unentered", visits)

    def test_proven_unentered_recovery_can_settle_the_queued_node(self):
        graph, config, ledger, visits, _, _ = self._prepared_wait()
        ledger["fail_before_interrupt"] = True
        with self.assertRaisesRegex(RuntimeError, "Controlled stop"):
            graph.invoke(None, config)
        self.assertEqual(graph.get_state(config).next, ("await_human",))
        ledger["status"] = "withdrawn"
        ledger["stopped_unentered"] = True
        ledger["entry_granted"] = False
        result = graph.invoke(None, config)
        self.assertEqual(result["wait_result"]["kind"], "unentered_withdrawal")
        self.assertNotIn("__interrupt__", result)
        self.assertEqual(visits.count("recheck"), 1)
        self.assertEqual(visits.count("settle_unentered"), 1)


if __name__ == "__main__":
    unittest.main()
