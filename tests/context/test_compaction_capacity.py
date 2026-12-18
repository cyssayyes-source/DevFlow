"""A valid but oversized summary stays an audit candidate, not a successor."""

from dataclasses import asdict
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_summary import MAX_BODY_BYTES
from devflow.runtime import compaction_replacement as replacement
from devflow.runtime.compaction_successor import CompactionSuccessorService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.context import CapacityPolicy
from tests.runtime import test_compaction_replacement as support


class _CapacityFixture(support._Fixture):
    def rebuild_runtime(self):
        super().rebuild_runtime()
        # The parent registers dispatches after this construction hook. No
        # configuration or measurement is replaced after registration.
        self.capacity = self.capacity_policy

    async def prepare_summary(self):
        request = await super().prepare_summary()
        body = loads(self.summary_text)
        references = [item.excerpt_id for item in self.material.material.excerpts]
        body["risks"] = [
            {"text": f"Observation {index}: " + "Original work remains unresolved. " * 110,
             "excerpt_ids": references}
            for index in range(12)
        ]
        self.summary_text = canonical_bytes(body).decode()
        self.assertLessEqual(len(self.summary_text.encode()), MAX_BODY_BYTES)
        return request

    async def assert_capacity_refusal(self):
        await self.prepare_ready()
        original = self.originals()
        checkpoints = await self.checkpoint_rows()
        immutable = self.rows("compaction_successors", "compaction_adoptions",
                              "context_source_versions",
                              "agent_context_bindings", "agent_context_snapshots",
                              "messages", "run_inputs", "run_source_messages")
        original_input = self.store.read_internal(self.material.original.input_ref, run_id="loop")
        original_manifest = loads(self.store.read_internal(self.material.original.manifest_ref, run_id="loop"))
        self.assertEqual(original_manifest["capacity"], asdict(self.capacity_policy))
        calls = []
        measure = replacement.measure_dispatch

        def measured(spec, bundle, tools, **kwargs):
            result = measure(spec, bundle, tools, **kwargs)
            calls.append((kwargs["provider"], canonical_bytes(bundle), result))
            return result

        with patch.object(replacement, "measure_dispatch", side_effect=measured):
            result = await self.replacement.evaluate(self.position)
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[0][0], calls[1][0])
        self.assertEqual(calls[0][1], original_input)
        self.assertEqual(calls[0][2], result.original_measurement)
        self.assertEqual(calls[1][2], result.replacement_measurement)
        self.assertEqual(result.disposition, "capacity_exceeded")
        evaluation = loads(self.store.read_internal(result.evaluation_ref, run_id="loop"))
        candidate = loads(self.store.read_internal(result.input_ref, run_id="loop"))
        self.assertEqual(calls[1][1], canonical_bytes(candidate))
        self.assertEqual(evaluation["capacity"], asdict(self.capacity_policy))
        self.assertEqual(evaluation["original_measurement"], asdict(result.original_measurement))
        self.assertEqual(evaluation["replacement_measurement"], asdict(result.replacement_measurement))
        self.assertEqual(evaluation["disposition"], "capacity_exceeded")
        self.assertFalse(evaluation["adopted"])
        self.assertIsNone(evaluation["successor_step_id"])
        start, end = evaluation["original_message_interval"]
        before = loads(original_input)
        self.assertEqual(candidate["messages"][:start], before["messages"][:start])
        self.assertEqual(candidate["messages"][start + 1:], before["messages"][end:])
        self.assertEqual(candidate["messages"][start]["message"]["content"].encode(),
                         self.store.read_internal(self.ready.history_ref, run_id="loop"))
        self.assertEqual({key: value for key, value in candidate.items() if key != "messages"},
                         {key: value for key, value in before.items() if key != "messages"})

        stable = self.rows(*original, *immutable, "artifacts", "command_receipts")
        with patch.object(self.store, "publish_raw", side_effect=AssertionError("candidate republished")):
            replay = await replacement.CompactionReplacementService(self.coordinator, self.runtime).evaluate(self.position)
            self.assertEqual(replay, result)
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_REPLACEMENT_NOT_USEFUL"):
                await CompactionSuccessorService(self.coordinator, self.runtime).register(self.position)
        self.assertEqual(self.rows(*stable), stable)
        self.assertEqual(self.rows(*immutable), immutable)
        self.assertEqual(self.originals(), original)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.store.read_internal(self.material.original.input_ref, run_id="loop"), original_input)
        self.assertEqual(self.rows("compaction_successors")["compaction_successors"], [])
        self.assertEqual(self.rows("compaction_adoptions")["compaction_adoptions"], [])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        attempt = self.attempt()
        self.assertEqual((attempt["status"], attempt["charged_tokens"]), ("completed", 20))
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assert_original_send()
        self.assertEqual(self.position.next_nodes, ("compaction_ready",))
        budget = min(self.capacity_policy.input_limit_tokens,
                     self.capacity_policy.context_tokens - self.capacity_policy.max_output_tokens
                     - self.capacity_policy.margin_tokens)
        self.assertLessEqual(result.original_measurement.input_tokens, budget)
        self.assertLessEqual(result.original_measurement.request_bytes, self.capacity_policy.max_request_bytes)
        self.assertLessEqual(len(candidate["messages"]), self.capacity_policy.max_messages)
        return result, budget


class CompactionTokenCapacityTests(_CapacityFixture, unittest.IsolatedAsyncioTestCase):
    capacity_policy = CapacityPolicy(32_000, 30_000, 1_000, 1_000)

    async def test_accepted_summary_exceeds_input_tokens_without_successor_authority(self):
        result, budget = await self.assert_capacity_refusal()
        self.assertGreater(result.replacement_measurement.input_tokens, budget)
        self.assertLessEqual(result.replacement_measurement.request_bytes, self.capacity_policy.max_request_bytes)


class CompactionWireCapacityTests(_CapacityFixture, unittest.IsolatedAsyncioTestCase):
    capacity_policy = CapacityPolicy(100_000, 90_000, 1_000, 1_000, max_request_bytes=30_000)

    async def test_accepted_summary_exceeds_request_bytes_without_successor_authority(self):
        result, budget = await self.assert_capacity_refusal()
        self.assertLessEqual(result.replacement_measurement.input_tokens, budget)
        self.assertGreater(result.replacement_measurement.request_bytes, self.capacity_policy.max_request_bytes)
