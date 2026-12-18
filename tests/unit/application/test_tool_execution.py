"""Tool lifecycle rules without a desktop, native executor or database."""

import unittest
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from contracts.validation import ContractError
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.ports import GraphIdentity
from devflow.application.tool_execution.dispatch import Dispatch, dispatch_call, not_started_evidence, not_started_result
from devflow.application.tool_execution.native_read import (
    authorize_native_read_arguments,
    prepare_native_read,
    require_native_read_binding,
    require_native_read_policy,
    require_native_read_result_limit,
    validate_native_read_workspace,
)
from devflow.application.tool_execution.prepare import ToolPreflight
from devflow.application.tool_execution.reserve import ReservationLedger, reserve
from devflow.application.tool_execution.settle import (
    AdoptionBasis, CallReceipt, approval_denial_consumed, can_adopt_completed_result, replay,
    result_projection_document, result_status, validate_settlement_row,
    SettlementLedger, recheck_adoption, stage_settlement,
)
from devflow.application.tool_execution.validation_calls import validate_settlement_retry


class ToolLifecycleTests(unittest.TestCase):
    def test_denial_requires_exact_consumed_approval_state(self):
        self.assertTrue(approval_denial_consumed("denied", 1))
        self.assertTrue(approval_denial_consumed("denied", True))
        for status, settled in (("denied", 0), ("approved", 1), ("withdrawn", 1), ("expired", 1)):
            with self.subTest(status=status, settled=settled):
                self.assertFalse(approval_denial_consumed(status, settled))

    def test_preflight_cannot_cross_gateways(self):
        issuer = ToolPreflight()
        sealed = issuer.seal(b"{}")
        self.assertEqual(issuer.open(sealed), {})
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_PREFLIGHT_REQUIRED"):
            ToolPreflight().open(sealed)

    def test_reservation_rejects_stop_unsettled_and_lost_transition(self):
        for stopped, unsettled, code in (
            (True, False, "TOOL_CANCELLED"),
            (False, True, "TOOL_CALL_UNSETTLED"),
            (False, False, "TOOL_CALL_UNSETTLED"),
        ):
            with self.subTest(stopped=stopped, unsettled=unsettled):
                ledger = Mock(spec=ReservationLedger)
                ledger.has_unsettled_call.return_value = unsettled
                ledger.start.return_value = False
                register = Mock()
                with self.assertRaisesRegex(AdmissionDenied, code):
                    reserve(ledger, run_id="run", epoch=1, call_id="call", reservation_id="reservation",
                            invocation="{}", stopped=lambda: stopped, before_start=register,
                            timestamp=lambda: "now")
                ledger.started.assert_not_called()
                if stopped or unsettled:
                    register.assert_not_called()
                    ledger.start.assert_not_called()
                else:
                    register.assert_called_once()
                    ledger.start.assert_called_once_with("call", "reservation", "{}", "now")

    def test_revoked_result_still_charges_time_without_new_admission(self):
        budget, verify = Mock(), Mock()
        checkpoint = Mock(return_value=budget)
        self.assertFalse(recheck_adoption(
            True, authorize=Mock(side_effect=AdmissionDenied("RUN_STOPPING")),
            checkpoint=checkpoint, verify_call=verify,
        ))
        checkpoint.assert_called_once_with()
        budget.assert_not_called()
        verify.assert_not_called()

    def test_observation_recheck_preserves_evidence_and_propagates_unexpected_failure(self):
        request = {"call_id": "original", "identity": {"run_id": "run", "execution_epoch": 1},
                   "operation": "observe", "based_input_seq": 2, "context_revision": 3}
        result = {"kind": "completed", "outcome": "succeeded", "data_ref": {"artifact_id": "data"},
                  "evidence_ref": {"artifact_id": "evidence"}, "truncated": False}
        ledger = Mock(spec=SettlementLedger)
        def stage(code):
            return stage_settlement(
                ledger, request, result, adopted=True, projection_id="projection", now="now",
                register_artifacts=Mock(), settle_observation=Mock(side_effect=AdmissionDenied(code)),
                finish_process=Mock(), retire_patch=Mock(),
            )
        with self.assertRaisesRegex(AdmissionDenied, "RUN_NOT_READY"):
            stage("RUN_NOT_READY")
        ledger.finish.assert_not_called()
        receipt = stage("INDEX_CONFIGURATION_CHANGED")
        self.assertFalse(receipt.adopted)
        self.assertEqual(ledger.record_observation.call_args.kwargs["observation_id"], receipt.observation_id)
        self.assertFalse(ledger.record_observation.call_args.kwargs["adopted"])
        ledger.completed.assert_called_once_with(
            "run", {"call_id": "original", "status": "succeeded", "result_ref": "projection"}, "now"
        )

    def test_started_call_is_never_replayed_or_rebound(self):
        row = CallReceipt("{}", "original", "started", None, False, None, None)
        with self.assertRaises(IdempotencyConflict):
            replay("call", "different", row)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
            replay("call", "original", row)

    def test_adoption_requires_all_current_execution_facts(self):
        basis = AdoptionBasis("running", 2, "worker", None, None, 4, 4, 5, None, None)
        result = {"kind": "completed", "call_id": "call", "tool": {"tool_id": "read_file", "version": 1},
                  "outcome": "succeeded", "data_ref": {}, "evidence_ref": {}, "error_code": None,
                  "truncated": False}
        facts = dict(
            epoch=2, worker_id="worker", input_seq=4, revision=5, lease_held=True,
            healthy=True, deadline_exceeded=False, tool_enabled=True,
            availability_matches=True, workspace_claimed=True, owner_active=True,
        )
        self.assertTrue(can_adopt_completed_result(result, basis, **facts))
        facts["workspace_claimed"] = False
        self.assertFalse(can_adopt_completed_result(result, basis, **facts))

    def test_validation_settlement_retry_requires_owner_and_matching_epoch(self):
        identity = GraphIdentity("run", "thread", 2, "graph", 1)
        current = {"graph_thread_id": "thread", "execution_epoch": 2, "worker_id": "worker"}
        pending = ({"request": {"identity": asdict(identity)}}, object(), [])
        self.assertIs(validate_settlement_retry(
            identity, "call", current=current, worker_id="worker", stopped_calls=set(),
            owned_calls={"call"}, pending=pending,
        ), pending)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
            validate_settlement_retry(
                identity, "call", current=current, worker_id="worker", stopped_calls={"call"},
                owned_calls={"call"}, pending=pending,
            )

    def test_result_status_and_projection_are_redacted(self):
        result = {"kind": "completed", "call_id": "call", "tool": {"tool_id": "read_file", "version": 1},
                  "outcome": "failed", "data_ref": {"secret": "omitted"}, "evidence_ref": {},
                  "error_code": "FILE_NOT_FOUND", "truncated": False}
        self.assertEqual(result_status(result), "failed")
        self.assertEqual(result_projection_document(result, "call"), {
            "call_id": "call", "kind": "completed", "outcome": "failed", "error_code": "FILE_NOT_FOUND",
        })

    def test_settlement_row_rejects_conflict_and_replays_input_superseded(self):
        row = {"id": "call", "request_hash": "a" * 64, "status": "planned", "reservation_id": None,
               "result": '{"kind":"input_superseded"}'}
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_CONFLICT"):
            validate_settlement_row(row, "b" * 64, not_started=False, reservation_id=None)
        row["status"] = "cancelled"
        replayed = validate_settlement_row(row, "a" * 64, not_started=True, reservation_id=None)
        self.assertIsNotNone(replayed)
        self.assertEqual(replayed.status, "cancelled")


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_validation_failure_after_entry_cannot_be_claimed_as_not_started(self):
        async def execute(state):
            state.planned = True
            state.reservation_id = "reservation"
            state.handler_entered = True
            raise AdmissionDenied("RUN_STOPPING")

        known, settle = Mock(), AsyncMock()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_STOPPING"):
            await dispatch_call(validation=True, execute=execute, known=known, not_started=settle)
        known.assert_not_called()
        settle.assert_not_awaited()

    async def test_reserved_validation_cancelled_before_entry_uses_its_own_settlement(self):
        async def execute(state):
            state.planned = True
            state.reservation_id = "reservation"
            raise AdmissionDenied("RUN_PAUSED")

        known, settle = Mock(), AsyncMock()
        await dispatch_call(validation=True, execute=execute, known=known, not_started=settle)
        known.assert_not_called()
        settle.assert_awaited_once()
        state, code = settle.await_args.args
        self.assertEqual(state.disposition(code), "cancelled")

    def test_not_started_facts_and_result_preserve_reservation_disposition(self):
        state = Dispatch(planned=True, reservation_id="reservation")
        request = {"call_id": "call", "tool": {"tool_id": "native.read_file", "version": 1},
                   "request_hash": "a" * 64}
        evidence = not_started_evidence(request, state, "TOOL_CANCELLED")
        self.assertEqual(evidence["reservation_id"], "reservation")
        result = not_started_result(request, state, "TOOL_CANCELLED", {
            "artifact_id": "evidence", "sha256": "a" * 64, "size_bytes": 1,
            "classification": "restricted_raw",
        })
        self.assertEqual(result["status"], "cancelled")


class NativeReadAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.definition = {
            "recovery_class": "read_only",
            "origin": {"kind": "native", "handler_key": "read_file", "implementation_digest": "a" * 64},
            "cancellation": "cooperative",
            "limits": {"max_items": 100, "max_result_bytes": 4096},
        }
        self.arguments = {"path": "src/module.py", "max_lines": 10}

    def test_eligible_native_read_is_authorized(self):
        require_native_read_policy("ask", "readonly-v1")
        require_native_read_binding(definition=self.definition, handler_key="read_file",
                                    implementation_digest="a" * 64)
        authorize_native_read_arguments(self.arguments, self.definition)
        require_native_read_result_limit(self.definition)

    def test_policy_and_binding_changes_are_rejected(self):
        with self.assertRaisesRegex(AdmissionDenied, "POLICY_CHANGED"):
            require_native_read_policy("allow", "readonly-v1")
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_CAPABILITY_UNAVAILABLE"):
            require_native_read_binding(definition=self.definition, handler_key="read_file",
                                        implementation_digest="b" * 64)

    def test_native_limits_and_path_policy_are_enforced(self):
        with self.assertRaises(ContractError):
            self.arguments["max_lines"] = True
            authorize_native_read_arguments(self.arguments, self.definition)
        self.arguments["max_lines"] = 101
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_LIMIT_EXCEEDED"):
            authorize_native_read_arguments(self.arguments, self.definition)
        self.arguments["max_lines"] = 10
        self.arguments.update(path=".env")
        with self.assertRaisesRegex(AdmissionDenied, "FILE_ACCESS_DENIED"):
            authorize_native_read_arguments(self.arguments, self.definition)
        self.definition["limits"]["max_result_bytes"] = 1024
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_LIMIT_EXCEEDED"):
            require_native_read_result_limit(self.definition)

    def test_preparation_resolves_catalog_before_validating_arguments(self):
        definition = {
            **self.definition,
            "input_schema": {},
            "limits": {**self.definition["limits"], "max_argument_bytes": 4096},
        }
        registry = Mock()
        registry.resolve.return_value = definition
        prepare_native_read(
            registry,
            catalog={"catalog_id": "catalog"},
            tool={"tool_id": "read_file", "version": 1},
            arguments={**self.arguments, "start_line": 1},
            handler_key="read_file",
            implementation_digest="a" * 64,
            operation="read_file",
        )
        registry.register.assert_called_once()
        registry.resolve.assert_called_once()
        registry.schemas.validate.assert_called_once_with({}, {**self.arguments, "start_line": 1}, 4096)

    def test_workspace_validation_binds_identity_and_restricted_source(self):
        workspace_factory = Mock(return_value=SimpleNamespace(
            root_identity=SimpleNamespace(volume=1, file_id=2),
        ))
        artifact_store = Mock()
        reference = ArtifactRef("artifact", "a" * 64, 3, "restricted_raw")
        validate_native_read_workspace(
            canonical_root=r"C:\workspaces\project",
            expected_root_identity="1:2",
            data_directory=r"C:\app-data",
            run_id="run",
            source_reference=reference,
            workspace_factory=workspace_factory,
            artifact_store=artifact_store,
        )
        artifact_store.read_internal.assert_called_once_with(reference, run_id="run")
        with self.assertRaisesRegex(AdmissionDenied, "WORKSPACE_IDENTITY_CHANGED"):
            validate_native_read_workspace(
                canonical_root=r"C:\workspaces\project",
                expected_root_identity="1:3",
                data_directory=r"C:\app-data",
                run_id="run",
                source_reference=reference,
                workspace_factory=workspace_factory,
                artifact_store=artifact_store,
            )
        with self.assertRaisesRegex(AdmissionDenied, "CONTROL_DATA_WORKSPACE_OVERLAP"):
            validate_native_read_workspace(
                canonical_root=r"C:\app-data\project",
                expected_root_identity="1:2",
                data_directory=r"C:\app-data",
                run_id="run",
                source_reference=reference,
                workspace_factory=workspace_factory,
                artifact_store=artifact_store,
            )
