from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import unittest

from contracts.validation import ContractError
from devflow.context.builder import (
    ContextError, DeterministicContextBuilder, canonical_bytes, freeze_tool_exposure,
    resolve_exposed_tool, select_session_history, verify_source_guard,
)
from devflow.runtime.ports.context import (
    CapacityPolicy, ContextUnit, HistoryMessage, InputMeasurement, SourceVersion,
)


NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
CONTEXT = {
    "run_id": "run_current", "workspace_id": "workspace_demo", "execution_epoch": 1,
    "context_revision": 0, "based_input_seq": 0,
}
PROFILE = {
    "provider_id": "openai", "model_id": "configured-model", "api_profile": "openai.responses.v1",
    "config_version": 1, "adapter_version": "adapter_v1", "capability_version": "capability_v1",
}


def digest(value):
    return sha256(canonical_bytes(value)).hexdigest()


def artifact(char="a"):
    return {"artifact_id": "artifact_demo", "sha256": char * 64, "size_bytes": 32, "classification": "restricted_raw"}


def catalog():
    return {"catalog_id": "catalog_demo", "version": 1, "catalog_digest": "a" * 64, "manifest_ref": artifact()}


def entry(name="read", version=1):
    return {
        "provider_name": name,
        "tool": {"tool_id": "native.read_file", "version": version, "definition_digest": "b" * 64, "definition_ref": artifact("b")},
        "provider_schema_ref": artifact("c"),
    }


def exposure(role="actor", entries=()):
    return freeze_tool_exposure(role=role, catalog=catalog(), profile_sha256=digest(PROFILE), entries=entries)


def wrapper(role="user", content="Fix the defect", calls=None, call_id=None, outcome=None, usage="process"):
    return {
        "message": {"role": role, "content": content, "tool_calls": calls or [], "tool_call_id": call_id, "tool_outcome": outcome},
        "provenance": {
            "source_model_step_id": "step_demo" if role == "assistant" else None,
            "source_attempt_id": "attempt_demo" if role == "assistant" else None,
            "source_input_entry_id": None,
            "based_input_seq": 0 if role == "assistant" else None,
            "context_revision": 0 if role == "assistant" else None,
            "usage_class": usage, "superseded_reason": "new guidance" if usage == "superseded" else None,
        },
        "continuation_ref": None,
    }


def source(source_id="source_goal"):
    return SourceVersion(source_id, "workspace_demo", 1, 1, "a" * 64)


def unit(unit_id="unit_goal", ordinal=0, *, messages=None, mandatory=True, priority=100, sources=("source_goal",)):
    return ContextUnit(unit_id, ordinal, tuple(messages or [wrapper()]), sources, mandatory, priority)


class FixtureMeter:
    """Deterministic test meter only, not a real model tokenizer or upper bound."""

    def measure(self, bundle, exposure):
        return InputMeasurement(
            sum(len(item["message"]["content"]) for item in bundle["messages"]) + len(json.loads(exposure.document_bytes)["entries"]) * 20,
            "estimated", "fixture-meter.v1", digest(bundle["model_profile"]),
            len(canonical_bytes(bundle)) + len(exposure.document_bytes),
        )


class ContextBuilderTests(unittest.TestCase):
    def build(self, **kwargs):
        request = {
            "assembly_id": "assembly_demo", "context": CONTEXT, "model_profile": PROFILE,
            "role": "actor", "units": (unit(),), "sources": (source(),), "exposure": exposure(),
            "capacity": CapacityPolicy(1000, 1000, 100, 100), "server_now": NOW,
        }
        request.update(kwargs)
        return DeterministicContextBuilder(FixtureMeter()).build(**request)

    def test_deterministic_bytes_manifest_and_immutable_output(self):
        messages = [wrapper(content="keep the exact user quotation")]
        prepared = self.build(units=(unit(messages=messages),))
        second = self.build(units=(unit(messages=messages),))
        self.assertEqual(prepared, second)
        self.assertEqual(sha256(prepared.input_bytes).hexdigest(), prepared.input_sha256)
        self.assertEqual(sha256(prepared.manifest_bytes).hexdigest(), prepared.manifest_sha256)
        self.assertEqual(sha256(prepared.assembly_bytes).hexdigest(), prepared.assembly_sha256)
        self.assertIn("keep the exact user quotation", prepared.input_bytes.decode())
        messages[0]["message"]["content"] = "mutated after assembly"
        self.assertNotIn("mutated", prepared.input_bytes.decode())
        self.assertFalse(json.loads(prepared.manifest_bytes)["model_compaction_enabled"])

    def test_source_invalidates_without_changing_context_revision(self):
        prepared = self.build()
        verify_source_guard(prepared.source_guard, context=CONTEXT, current_sources=(source(),), server_now=NOW)
        for changed in (
            replace(source(), validity_version=2), replace(source(), sha256="b" * 64),
            replace(source(), status="stale"), replace(source(), status="deleted"),
        ):
            with self.subTest(changed=changed), self.assertRaises(ContextError) as raised:
                verify_source_guard(prepared.source_guard, context=CONTEXT, current_sources=(changed,), server_now=NOW)
            self.assertEqual(raised.exception.code, "CONTEXT_SOURCE_STALE")

    def test_source_expiry_at_server_now_is_rejected(self):
        expires = replace(source(), expires_at="2026-12-05T00:00:01Z")
        prepared = self.build(sources=(expires,))
        with self.assertRaises(ContextError) as raised:
            verify_source_guard(
                prepared.source_guard, context=CONTEXT, current_sources=(expires,),
                server_now=NOW.replace(second=1),
            )
        self.assertEqual(raised.exception.code, "CONTEXT_SOURCE_STALE")

    def test_guard_rejects_changed_input_epoch_and_missing_sources(self):
        prepared = self.build()
        for changed in ({**CONTEXT, "execution_epoch": 2}, {**CONTEXT, "based_input_seq": 1}, {**CONTEXT, "context_revision": 1}):
            with self.subTest(changed=changed), self.assertRaises(ContextError):
                verify_source_guard(prepared.source_guard, context=changed, current_sources=(source(),), server_now=NOW)
        with self.assertRaises(ContextError):
            verify_source_guard(prepared.source_guard, context=CONTEXT, current_sources=(), server_now=NOW)

    def test_mandatory_context_overflow_fails_without_truncation(self):
        with self.assertRaises(ContextError) as raised:
            self.build(capacity=CapacityPolicy(20, 20, 5, 5))
        self.assertEqual(raised.exception.code, "CONTEXT_LIMIT_EXCEEDED")

    def test_capacity_includes_output_and_margin(self):
        with self.assertRaises(ContextError) as raised:
            self.build(capacity=CapacityPolicy(10, 1000, 5, 5))
        self.assertEqual(raised.exception.code, "CONTEXT_LIMIT_EXCEEDED")

    def test_optional_selection_keeps_chronology_and_removes_low_priority_first(self):
        prepared = self.build(
            units=(
                unit("old", 1, messages=[wrapper(content="old history" * 4)], mandatory=False, priority=1),
                unit("goal", 2, messages=[wrapper(content="mandatory")]),
                unit("new", 3, messages=[wrapper(content="new evidence")], mandatory=False, priority=10),
            ),
            capacity=CapacityPolicy(60, 60, 10, 10),
        )
        self.assertEqual([item["message"]["content"] for item in json.loads(prepared.input_bytes)["messages"]], ["mandatory", "new evidence"])
        manifest = json.loads(prepared.manifest_bytes)
        self.assertEqual(manifest["units"][0]["reason"], "capacity")

    def test_tool_calls_and_results_are_one_indivisible_unit(self):
        call = {"provider_call_id": "provider_call_demo", "invocation": {"name": "list_files", "version": 1, "arguments": {"path": ".", "recursive": False, "max_entries": 20}}}
        assistant = wrapper("assistant", content="inspect", calls=[call])
        tool = wrapper("tool", content="not run because guidance changed", call_id="provider_call_demo", outcome="not_executed")
        prepared = self.build(units=(unit("goal", 0), unit("tools", 1, messages=[assistant, tool], mandatory=False)), capacity=CapacityPolicy(30, 30, 5, 5))
        self.assertEqual(len(json.loads(prepared.input_bytes)["messages"]), 1)
        with self.assertRaises(ContractError):
            self.build(units=(unit("call", 0, messages=[assistant]), unit("result", 1, messages=[tool])))

    def test_human_message_cannot_interrupt_a_tool_group(self):
        call = {"provider_call_id": "provider_call_demo", "invocation": {"name": "list_files", "version": 1, "arguments": {"path": ".", "recursive": False, "max_entries": 20}}}
        with self.assertRaises(ContractError):
            self.build(units=(unit(messages=[
                wrapper("assistant", calls=[call]), wrapper(),
                wrapper("tool", call_id="provider_call_demo", outcome="succeeded"),
            ]),))

    def test_tools_are_counted_in_capacity(self):
        with self.assertRaises(ContextError) as raised:
            self.build(exposure=exposure(entries=(entry(),)), capacity=CapacityPolicy(40, 40, 10, 5))
        self.assertEqual(raised.exception.code, "CONTEXT_LIMIT_EXCEEDED")

    def test_wrong_profile_meter_cannot_approve_capacity(self):
        class WrongMeter:
            def measure(self, bundle, exposure):
                return InputMeasurement(1, "estimated", "wrong-meter", "0" * 64, 100)
        with self.assertRaises(ContextError) as raised:
            DeterministicContextBuilder(WrongMeter()).build(
                assembly_id="assembly_demo", context=CONTEXT, model_profile=PROFILE,
                role="actor", units=(unit(),), sources=(source(),), exposure=exposure(),
                capacity=CapacityPolicy(1000, 1000, 100, 100), server_now=NOW,
            )
        self.assertEqual(raised.exception.code, "CONTEXT_CAPABILITY_UNAVAILABLE")

    def test_bounds_cannot_be_bypassed_with_booleans(self):
        with self.assertRaises(ContextError):
            self.build(capacity=CapacityPolicy(True, 100, 10, 10))
        with self.assertRaises(ContextError):
            self.build(sources=(replace(source(), validity_version=True),))

    def test_repeated_evidence_is_deduplicated_without_losing_mandatory_copy(self):
        prepared = self.build(units=(unit("optional", 0, mandatory=False), unit("mandatory", 1)))
        self.assertEqual(len(json.loads(prepared.input_bytes)["messages"]), 1)
        self.assertEqual(json.loads(prepared.manifest_bytes)["units"][0]["reason"], "duplicate")

    def test_trimmed_duplicate_group_has_capacity_reasons_and_no_selected_source(self):
        baseline = self.build()
        original = unit("optional_old", 1, messages=[wrapper(content="optional evidence" * 10)],
                        mandatory=False, sources=("source_optional",))
        duplicate = replace(original, unit_id="optional_new", ordinal=2)
        arguments = {"units": (duplicate, unit(), original),
                     "sources": (source(), source("source_optional"))}
        roomy = self.build(**arguments)
        self.assertEqual([item["reason"] for item in json.loads(roomy.manifest_bytes)["units"]],
                         ["mandatory", "within_capacity", "duplicate"])
        for limit in (
            {"input_limit_tokens": baseline.measurement.input_tokens},
            {"max_request_bytes": max(len(baseline.assembly_bytes), baseline.measurement.request_bytes)},
            {"max_messages": 1},
        ):
            with self.subTest(limit=limit):
                arguments["capacity"] = replace(CapacityPolicy(1000, 1000, 100, 100), **limit)
                prepared = self.build(**arguments)
                self.assertEqual(prepared, self.build(**arguments))
                self.assertEqual(prepared.input_bytes, baseline.input_bytes)
                self.assertEqual(prepared.source_guard.sources, (source(),))
                manifest = json.loads(prepared.manifest_bytes)
                self.assertEqual([item["reason"] for item in manifest["units"]],
                                 ["mandatory", "capacity", "capacity"])
                self.assertEqual([item["selected"] for item in manifest["units"]], [True, False, False])
                self.assertEqual(len(manifest["candidate_sources"]), 2)

    def test_duplicate_capacity_reason_does_not_cross_source_identity(self):
        original = unit("optional_old", 1, mandatory=False, sources=("source_optional",))
        duplicate = replace(original, unit_id="optional_new", ordinal=2)
        mandatory_copy = unit("mandatory_copy", 3)
        prepared = self.build(
            units=(unit(), original, duplicate, mandatory_copy),
            sources=(source(), source("source_optional")),
            capacity=CapacityPolicy(1000, 1000, 100, 100, max_messages=1),
        )
        self.assertEqual([item["reason"] for item in json.loads(prepared.manifest_bytes)["units"]],
                         ["mandatory", "capacity", "capacity", "duplicate"])
        self.assertEqual(prepared.source_guard.sources, (source(),))

    def test_tool_exposure_changes_the_immutable_assembly_hash(self):
        first = self.build(exposure=exposure(entries=(entry(version=1),)))
        second = self.build(exposure=exposure(entries=(entry(version=2),)))
        self.assertEqual(first.input_sha256, second.input_sha256)
        self.assertNotEqual(first.assembly_sha256, second.assembly_sha256)
        self.assertNotEqual(first.manifest_sha256, second.manifest_sha256)

    def test_meter_counts_replay_and_schema_request_bytes(self):
        class LargeRequestMeter(FixtureMeter):
            def measure(self, bundle, exposure):
                return replace(super().measure(bundle, exposure), request_bytes=1_048_577)
        with self.assertRaises(ContextError) as raised:
            DeterministicContextBuilder(LargeRequestMeter()).build(
                assembly_id="assembly_demo", context=CONTEXT, model_profile=PROFILE,
                role="actor", units=(unit(),), sources=(source(),), exposure=exposure(),
                capacity=CapacityPolicy(1000, 1000, 100, 100), server_now=NOW,
            )
        self.assertEqual(raised.exception.code, "CONTEXT_LIMIT_EXCEEDED")


class ToolExposureTests(unittest.TestCase):
    def test_only_planner_and_actor_can_have_tool_exposure(self):
        for role in ("planner", "actor"):
            with self.subTest(role=role):
                self.assertEqual(json.loads(exposure(role, (entry(),)).document_bytes)["entries"], [entry()])
        for role in ("evaluator", "reporter", "compactor"):
            with self.subTest(role=role):
                self.assertEqual(json.loads(exposure(role).document_bytes)["entries"], [])
                with self.assertRaises(ContextError):
                    exposure(role, (entry(),))

    def test_names_are_ascii_and_unambiguous(self):
        for entries in ((entry(), entry()), (entry("invalid.name"),), (entry("bad name"),)):
            with self.subTest(entries=entries), self.assertRaises(ContextError):
                exposure(entries=entries)

    def test_old_response_resolves_the_frozen_version(self):
        old = exposure(entries=(entry(version=1),))
        new = exposure(entries=(entry(version=2),))
        self.assertEqual(resolve_exposed_tool(old, "read")["version"], 1)
        self.assertEqual(resolve_exposed_tool(new, "read")["version"], 2)
        self.assertNotEqual(old.sha256, new.sha256)
        with self.assertRaises(ContextError) as raised:
            resolve_exposed_tool(old, "unexposed")
        self.assertEqual(raised.exception.code, "MODEL_TOOL_NOT_EXPOSED")

    def test_mutating_original_projection_does_not_change_frozen_exposure(self):
        item = entry()
        frozen = exposure(entries=(item,))
        item["tool"]["version"] = 2
        self.assertEqual(resolve_exposed_tool(frozen, "read")["version"], 1)


class HistorySelectionTests(unittest.TestCase):
    def item(self, message_id, ordinal, *, run_id="run_old", usage="process", role="assistant", persistent=False):
        return HistoryMessage(message_id, run_id, "session_demo", "workspace_demo", ordinal, wrapper(role, content=message_id, usage=usage), persistent)

    def test_only_formal_result_survives_guidance_replacement(self):
        history = (
            self.item("answer_a", 0, usage="superseded"), self.item("intermediate", 1),
            self.item("answer_b", 2, usage="run_result"), self.item("unapplied_guidance", 3, role="user"),
        )
        selected = select_session_history(history, session_id="session_demo", workspace_id="workspace_demo", current_run_id="run_current", formal_result_message_ids={"run_old": "answer_b"})
        self.assertEqual([item.message_id for item in selected], ["answer_b"])

    def test_scope_and_explicit_persistent_user_constraints(self):
        accepted = self.item("constraint", 0, role="user", persistent=True)
        other_workspace = replace(self.item("other_workspace", 1, usage="run_result"), workspace_id="workspace_other")
        other_session = replace(self.item("other_session", 2, usage="run_result"), session_id="session_other")
        current = self.item("current", 3, run_id="run_current", usage="run_result")
        selected = select_session_history((accepted, other_workspace, other_session, current), session_id="session_demo", workspace_id="workspace_demo", current_run_id="run_current", formal_result_message_ids={"run_old": "other_session", "run_current": "current"})
        self.assertEqual([item.message_id for item in selected], ["constraint"])

    def test_opaque_continuation_is_never_carried_to_next_run(self):
        item = self.item("formal", 0, usage="run_result")
        item.message["continuation_ref"] = {
            "schema_version": 1, "model_profile": PROFILE, "source_run_id": "run_old",
            "source_model_step_id": "step_demo", "source_attempt_id": "attempt_demo", "artifact": artifact(),
        }
        selected = select_session_history((item,), session_id="session_demo", workspace_id="workspace_demo", current_run_id="run_current", formal_result_message_ids={"run_old": "formal"})
        self.assertIsNone(selected[0].message["continuation_ref"])
        self.assertIsNotNone(item.message["continuation_ref"])

    def test_even_persistent_guidance_requires_input_application(self):
        item = self.item("guidance", 0, role="user", persistent=True)
        item.message["provenance"].update({"source_input_entry_id": "input_demo", "based_input_seq": 1, "context_revision": 1})
        def select(candidate):
            return select_session_history((candidate,), session_id="session_demo", workspace_id="workspace_demo", current_run_id="run_current", formal_result_message_ids={})
        self.assertEqual(select(item), ())
        self.assertEqual(len(select(replace(item, input_applied=True))), 1)


if __name__ == "__main__":
    unittest.main()
