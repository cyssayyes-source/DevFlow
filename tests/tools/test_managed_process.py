from copy import deepcopy
from dataclasses import replace
from time import monotonic
import unittest
from unittest.mock import create_autospec

from contracts.execution_v2 import execution_to_wire
from contracts.validation import ContractError
from devflow.application.tool_execution.ports import ProcessIdentity, ProcessObservation
from devflow.tools.executor import ExecutionControl
from devflow.tools.managed_process import (ManageProcessTool, ManagedLogLine, ManagedProcessFacts,
    ManagedProcessLedger, manage_process_input_schema, manage_process_output_schema,
    validate_manage_process_arguments)
from devflow.tools.validation import SchemaCatalog, digest
from tests.tools.test_harness import HarnessFixture


class ManagedProcessComponentTests(unittest.IsolatedAsyncioTestCase):
    """Port/immutable artifact fixtures only; no background or real ledger evidence."""

    def setUp(self):
        self.fixture = HarnessFixture()
        self.store = self.fixture.artifacts
        self.identity = ProcessIdentity("backend", "execution_workspace", "run_test", "workspace_test",
            1, "launch_call", "launch_reservation", 123, 987654321, "job")
        self.process = {"resource_id": "resource", "run_id": "run_test", "workspace_id": "workspace_test",
            "execution_epoch": 1, "launch_call_id": "launch_call", "backend_id": "backend",
            "identity_ref": self.store.put(execution_to_wire("ProcessIdentity", self.identity))}
        self.port = create_autospec(ManagedProcessLedger, instance=True)
        self.port.resolve.return_value = deepcopy(self.process)
        self.port.authorize.return_value = True
        self.port.query.return_value = self.facts(state="running")
        self.port.terminate.return_value = self.facts()
        self.tool = ManageProcessTool(self.port, self.store.read, tool=self.fixture.tool)
        self.control = ExecutionControl(monotonic() + 30, lambda: False)

    def facts(self, state="stopped", **changes):
        observation = ProcessObservation(self.identity, state, state == "stopped", state == "stopped",
            0 if state == "stopped" else None, None, 0 if state == "stopped" else 1)
        observation_ref = self.store.put(execution_to_wire("ProcessObservation", observation))
        return ManagedProcessFacts(deepcopy(self.process), self.store.put({"fixture": "committed observation"}),
                                   observation_ref, **changes)

    def invocation(self, operation="query", **changes):
        arguments = {"operation": operation, "resource_id": "resource"}
        if operation == "query":
            arguments.update(max_entries=10, max_output_bytes=1024)
        arguments.update(changes)
        invocation = deepcopy(self.fixture.invocation)
        invocation["arguments_ref"] = self.store.put(arguments)
        invocation["arguments_hash"] = digest(arguments)
        invocation["limits"]["max_result_bytes"] = 16384
        return invocation, arguments

    async def test_query_passes_original_binding_limits_and_cursor_to_ledger(self):
        invocation, arguments = self.invocation(cursor="cursor_bound_by_ledger")
        self.port.query.return_value = self.facts(state="running", logs=(ManagedLogLine("stdout", 4, "bounded log"),),
                                                  next_cursor="next_bound_cursor", truncated=True)
        observed = await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(observed.kind, "observed")
        self.assertFalse(observed.observation.data["stopped_verified"])
        self.assertEqual(observed.observation.data["logs"][0]["sequence"], 4)
        self.assertTrue(observed.observation.truncated)
        self.port.resolve.assert_awaited_once_with(invocation, "resource", self.control)
        self.port.authorize.assert_awaited_once_with(invocation, self.process, "query", self.control)
        self.port.query.assert_awaited_once_with(invocation, self.process, cursor="cursor_bound_by_ledger",
            max_entries=10, max_output_bytes=1024, control=self.control)
        self.port.terminate.assert_not_awaited()

    async def test_terminate_requires_independent_authorization_and_verified_stop(self):
        invocation, arguments = self.invocation("terminate")
        observed = await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual((observed.kind, observed.reason_code), ("observed", None))
        self.assertTrue(observed.observation.data["stopped_verified"])
        self.port.authorize.assert_awaited_once_with(invocation, self.process, "terminate", self.control)
        self.port.terminate.assert_awaited_once_with(invocation, self.process, self.control)
        self.port.query.assert_not_awaited()

    async def test_query_authorization_does_not_authorize_termination(self):
        self.port.authorize.side_effect = lambda invocation, process, operation, control: operation == "query"
        invocation, arguments = self.invocation("terminate")
        with self.assertRaises(ContractError) as denied:
            await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(denied.exception.code, "MANAGED_PROCESS_ACCESS_DENIED")
        self.port.terminate.assert_not_awaited()
        invocation, arguments = self.invocation()
        self.assertEqual((await self.tool.observe(invocation, arguments, self.control)).kind, "observed")

    async def test_foreign_resource_or_epoch_never_reaches_authorization_or_operation(self):
        invocation, arguments = self.invocation()
        for change in ({"resource_id": "other"}, {"run_id": "foreign"},
                       {"workspace_id": "foreign"}, {"execution_epoch": 2}):
            self.port.resolve.return_value = {**self.process, **change}
            with self.subTest(change=change), self.assertRaises(ContractError) as rejected:
                await self.tool.observe(invocation, arguments, self.control)
            self.assertEqual(rejected.exception.code, "MANAGED_PROCESS_SCOPE_MISMATCH")
        self.port.authorize.assert_not_awaited()
        self.port.query.assert_not_awaited()

    async def test_original_argument_artifact_hash_and_tool_must_match(self):
        invocation, arguments = self.invocation()
        for changed in ({**arguments, "resource_id": "other"}, {**arguments, "max_entries": 9}):
            with self.assertRaises(ContractError) as rejected:
                await self.tool.observe(invocation, changed, self.control)
            self.assertEqual(rejected.exception.code, "TOOL_ARGUMENTS_MISMATCH")
        invocation["tool"] = {**invocation["tool"], "version": 2}
        with self.assertRaises(ContractError) as rejected:
            await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(rejected.exception.code, "UNKNOWN_TOOL_VERSION")
        self.port.resolve.assert_not_awaited()

    async def test_launch_identity_cannot_be_replaced_with_another_pid_or_backend(self):
        invocation, arguments = self.invocation()
        self.port.resolve.return_value = {**self.process, "backend_id": "foreign"}
        with self.assertRaises(ContractError) as rejected:
            await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(rejected.exception.code, "MANAGED_PROCESS_IDENTITY_MISMATCH")
        self.port.query.assert_not_awaited()
        self.port.resolve.return_value = deepcopy(self.process)
        forged = ProcessObservation(replace(self.identity, pid=456), "stopped", True, True, 0, None, 0)
        self.port.query.return_value = replace(self.facts(),
            observation_ref=self.store.put(execution_to_wire("ProcessObservation", forged)))
        with self.assertRaises(ContractError) as rejected:
            await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(rejected.exception.code, "MANAGED_PROCESS_IDENTITY_MISMATCH")

    async def test_returned_resource_identity_and_evidence_digest_are_verified(self):
        invocation, arguments = self.invocation()
        self.port.query.return_value = replace(self.facts(), process={**self.process, "resource_id": "other"})
        with self.assertRaises(ContractError):
            await self.tool.observe(invocation, arguments, self.control)
        facts = self.facts()
        self.port.query.return_value = replace(facts,
            observation_ref={**facts.observation_ref, "sha256": "0" * 64})
        with self.assertRaises(ContractError) as rejected:
            await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(rejected.exception.code, "ARTIFACT_INTEGRITY_FAILED")

    async def test_unverified_terminate_remains_unknown_even_after_cancel_intent(self):
        invocation, arguments = self.invocation("terminate")
        for state in ("running", "unknown"):
            self.port.terminate.return_value = self.facts(state=state)
            with self.subTest(state=state):
                observed = await self.tool.observe(invocation, arguments, self.control)
                self.assertEqual((observed.kind, observed.reason_code), ("unknown", "EXECUTION_STOP_UNVERIFIED"))
                self.assertFalse(observed.observation.data["stopped_verified"])
        cancelled = False

        async def stop_then_signal(*args):
            nonlocal cancelled
            cancelled = True
            return self.facts()

        self.port.terminate.side_effect = stop_then_signal
        control = ExecutionControl(monotonic() + 30, lambda: cancelled)
        self.assertTrue((await self.tool.observe(invocation, arguments, control)).observation.data["stopped_verified"])

    async def test_malformed_stop_facts_do_not_become_success_from_exit_code_alone(self):
        invocation, arguments = self.invocation("terminate")
        stopped = execution_to_wire("ProcessObservation", ProcessObservation(self.identity, "stopped", True, True, 0, None, 0))
        stopped["writers_drained"] = False
        self.port.terminate.return_value = replace(self.facts(),
            observation_ref=self.store.put(stopped))
        with self.assertRaises(ContractError):
            await self.tool.observe(invocation, arguments, self.control)
        self.port.terminate.assert_awaited_once()

    async def test_log_bounds_order_and_terminate_no_log_rule_are_enforced(self):
        invocation, arguments = self.invocation(max_entries=1, max_output_bytes=5)
        for logs in ((ManagedLogLine("stdout", 1, "123456"),),
                     (ManagedLogLine("stdout", 1, "a"), ManagedLogLine("stderr", 2, "b")),
                     (ManagedLogLine("stdout", True, "a"),)):
            self.port.query.return_value = self.facts(state="running", logs=logs)
            with self.subTest(logs=logs), self.assertRaises(ContractError):
                await self.tool.observe(invocation, arguments, self.control)
        invocation, arguments = self.invocation("terminate")
        self.port.terminate.return_value = self.facts(logs=(ManagedLogLine("stdout", 1, "a"),))
        with self.assertRaises(ContractError):
            await self.tool.observe(invocation, arguments, self.control)

    async def test_port_cursor_rejection_and_cancellation_propagate_without_fallback_or_retry(self):
        import asyncio

        invocation, arguments = self.invocation(cursor="foreign_cursor")
        self.port.query.side_effect = ContractError("Cursor is foreign", "MANAGED_CURSOR_INVALID")
        with self.assertRaises(ContractError) as rejected:
            await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(rejected.exception.code, "MANAGED_CURSOR_INVALID")
        self.port.query.assert_awaited_once()
        invocation, arguments = self.invocation("terminate")
        self.port.terminate.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.tool.observe(invocation, arguments, self.control)
        self.port.terminate.assert_awaited_once()

    async def test_preexisting_stop_blocks_resource_resolution(self):
        invocation, arguments = self.invocation()
        with self.assertRaises(ContractError):
            await self.tool.observe(invocation, arguments, ExecutionControl(monotonic() + 30, lambda: True))
        self.port.resolve.assert_not_awaited()

    async def test_query_cannot_expand_invocation_item_or_byte_limits(self):
        invocation, arguments = self.invocation(max_entries=11)
        with self.assertRaises(ContractError) as rejected:
            await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(rejected.exception.code, "TOOL_LIMIT_EXCEEDED")
        invocation, arguments = self.invocation(max_output_bytes=20000)
        with self.assertRaises(ContractError) as rejected:
            await self.tool.observe(invocation, arguments, self.control)
        self.assertEqual(rejected.exception.code, "TOOL_LIMIT_EXCEEDED")
        self.port.resolve.assert_not_awaited()

    async def test_query_integral_floats_do_not_reach_the_integer_ledger_port(self):
        for values in ({"max_entries": 1.0}, {"max_output_bytes": 100.0}):
            invocation, arguments = self.invocation(**values)
            with self.subTest(values=values), self.assertRaises(ContractError) as rejected:
                await self.tool.observe(invocation, arguments, self.control)
            self.assertEqual(rejected.exception.code, "TOOL_SCHEMA_VALIDATION_FAILED")
        self.port.resolve.assert_not_awaited()
        self.port.query.assert_not_awaited()

    def test_schema_proposals_are_bounded_and_no_pid_or_scope_input_is_accepted(self):
        for args in ({"operation": "query", "resource_id": "resource", "pid": 123, "max_entries": 1, "max_output_bytes": 100},
                     {"operation": "query", "resource_id": "resource"},
                     {"operation": "terminate", "resource_id": "resource", "cursor": "log"},
                     {"operation": "query", "resource_id": "resource", "max_entries": True, "max_output_bytes": 100}):
            with self.subTest(arguments=args), self.assertRaises(ContractError):
                validate_manage_process_arguments(args)
        catalog = SchemaCatalog(self.store.read)
        for schema in (manage_process_input_schema(), manage_process_output_schema()):
            ref = self.store.put(schema)
            catalog.compile({"schema_id": schema["$id"], "sha256": ref["sha256"], "document_ref": ref})


if __name__ == "__main__":
    unittest.main()
