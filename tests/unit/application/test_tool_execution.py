"""Tool lifecycle rules without a desktop, native executor or database."""

import unittest
from unittest.mock import AsyncMock, Mock

from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.application.tool_execution.dispatch import dispatch_call
from devflow.application.tool_execution.prepare import ToolPreflight
from devflow.application.tool_execution.reserve import ReservationLedger, reserve
from devflow.application.tool_execution.settle import CallReceipt, approval_denial_consumed, replay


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
                    reserve(ledger, run_id="run", call_id="call", reservation_id="reservation",
                            invocation="{}", stopped=lambda: stopped, before_start=register,
                            timestamp=lambda: "now")
                if stopped or unsettled:
                    register.assert_not_called()
                    ledger.start.assert_not_called()
                else:
                    register.assert_called_once()
                    ledger.start.assert_called_once_with("call", "reservation", "{}", "now")

    def test_started_call_is_never_replayed_or_rebound(self):
        row = CallReceipt("{}", "original", "started", None, False, None, None)
        with self.assertRaises(IdempotencyConflict):
            replay("call", "different", row)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_CALL_UNSETTLED"):
            replay("call", "original", row)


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
