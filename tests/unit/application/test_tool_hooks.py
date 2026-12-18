"""Application semantics for native before-call hooks."""

import unittest

from devflow.application.tool_execution.hooks import encode_hook_view, run_after_hooks, run_before_hooks


class ToolHookLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_continue_and_veto_are_audited_in_order(self):
        evidence = {
            "artifact_id": "evidence",
            "sha256": "a" * 64,
            "size_bytes": 3,
            "classification": "restricted_raw",
        }

        class Hook:
            def __init__(self, decision):
                self.decision = decision

            async def before_call(self, view):
                self.view = view
                return self.decision

            async def after_call(self, view, result_projection_ref):
                return None

        first, second = Hook({"kind": "continue"}), Hook({
            "kind": "veto", "reason_code": "POLICY_VETO", "evidence_ref": evidence,
        })
        audits = []
        reads = []

        async def read(reference, run_id):
            reads.append((reference, run_id))

        veto = await run_before_hooks(
            (("first", first), ("second", second)),
            {"run_id": "run", "call_id": "call"},
            run_id="run",
            evidence_reader=read,
            audit_sink=lambda *record: audits.append(record),
            encode_view=encode_hook_view,
        )
        self.assertEqual(veto, "POLICY_VETO")
        self.assertEqual([record[:3] for record in audits], [
            ("first", "continue", None), ("second", "veto", "POLICY_VETO"),
        ])
        self.assertEqual(reads, [(evidence, "run")])
        self.assertEqual(first.view, {"run_id": "run", "call_id": "call"})

    async def test_hook_error_is_audited_as_veto_and_stops_later_hooks(self):
        class FailingHook:
            async def before_call(self, view):
                raise RuntimeError("hook failure")

            async def after_call(self, view, result_projection_ref):
                return None

        class LaterHook:
            called = False

            async def before_call(self, view):
                self.called = True
                return {"kind": "continue"}

            async def after_call(self, view, result_projection_ref):
                return None

        later = LaterHook()
        audits = []
        veto = await run_before_hooks(
            (("failing", FailingHook()), ("later", later)),
            {"run_id": "run", "call_id": "call"},
            run_id="run",
            evidence_reader=lambda reference, run_id: None,
            audit_sink=lambda *record: audits.append(record),
            encode_view=encode_hook_view,
        )
        self.assertEqual(veto, "TOOL_HOOK_FAILED")
        self.assertEqual(audits, [("failing", "veto", "TOOL_HOOK_FAILED", None)])
        self.assertFalse(later.called)

    async def test_after_hook_failure_is_audited_without_changing_result(self):
        class Hook:
            async def before_call(self, view):
                return {"kind": "continue"}

            async def after_call(self, view, result_projection_ref):
                raise RuntimeError("after failure")

        audits = []
        await run_after_hooks(
            (("observer", Hook()),),
            {"run_id": "run", "call_id": "call"},
            {"artifact_id": "projection", "sha256": "a" * 64, "size_bytes": 1,
             "classification": "redacted_projection"},
            audit_sink=lambda *record: audits.append(record),
            encode_view=encode_hook_view,
        )
        self.assertEqual(audits, [("observer", "failed", "TOOL_AFTER_HOOK_FAILED")])
