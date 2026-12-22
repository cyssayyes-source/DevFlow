"""Replay preselection works before registration and preserves atomic source order."""

from dataclasses import replace
import unittest
from unittest.mock import patch

import httpx

from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.inputs import InputService
from devflow.runtime.replay_catalog import replay_candidates
from devflow.tools.validation import canonical_bytes
from tests.runtime.test_replay_sources import ReplayChecks


class ReplayCatalogTests(unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"
    setUp = ReplayChecks.setUp
    asyncSetUp = ReplayChecks.asyncSetUp
    completed = ReplayChecks.completed

    async def test_text_only_step_has_one_source_and_one_message(self):
        f = self.f

        async def text_response(request):
            f.http_calls.append(request)
            text = canonical_bytes({"kind": "step_candidate", "rationale": "Ready", "evidence_ids": []}).decode()
            return httpx.Response(200, json={
                "status": "completed", "usage": {"input_tokens": 13, "output_tokens": 7},
                "output": [{"type": "message", "role": "assistant", "status": "completed",
                            "content": [{"type": "output_text", "text": text}]}],
            })

        f.http_handler = text_response
        outcome = await f.adopt()
        await f.role_service().load_role_decision(f.identity, outcome)
        with f.db.transaction() as tx:
            (item,) = replay_candidates(tx, f.identity, outcome.response_ref)
        self.assertEqual(item.source_ids, (outcome.response_ref,))
        self.assertEqual(item.message_count, 1)
        self.assertTrue(item.mandatory)
        self.assertFalse(item.failed)
        self.assertIsNone(item.read_key)
        self.assertEqual(item.text, "")

    async def test_second_failed_call_marks_whole_group_without_splitting(self):
        f = self.f
        original = f.http_handler

        async def multiple(request):
            body = (await original(request)).json()
            body["output"].append({
                **body["output"][0], "call_id": "provider_second",
                "arguments": canonical_bytes({**f.arguments, "path": "missing.txt"}).decode(),
            })
            return httpx.Response(200, json=body)

        f.http_handler = multiple
        await self.completed(execute=False)
        for call_id in self.group.call_ids:
            call = await self.cycle.inspect_tool_call(f.identity, self.group, call_id)
            await self.cycle.execute_tool_once(f.identity, self.group, call)
        await self.cycle.verify_tool_group(f.identity, self.group)
        with f.db.transaction() as tx:
            (item,) = replay_candidates(tx, f.identity, "unrelated")
        self.assertEqual(item.message_count, 3)
        self.assertTrue(item.failed)
        self.assertIsNone(item.read_key)
        replay = f.sources.replay.acquire(f.identity, item.group_id, server_now=f.now)
        self.assertEqual(item.source_ids, replay.unit(unit_id="multiple", ordinal=0).source_ids)

    async def test_unregistered_read_matches_authorized_replay_without_reading_bodies(self):
        f = await self.completed()
        with f.db.transaction() as tx, patch.object(f.store, "read_internal", side_effect=AssertionError("body read")):
            self.assertIsNone(tx.execute("SELECT 1 FROM model_replay_sources").fetchone())
            (item,) = replay_candidates(tx, f.identity, "unrelated")
            other_epoch = replace(f.identity, execution_epoch=f.identity.execution_epoch + 1)
            self.assertEqual(replay_candidates(tx, other_epoch, "unrelated"), ())
            self.assertEqual(replay_candidates(tx, replace(f.identity, run_id="other"), "unrelated"), ())
        replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        unit = replay.unit(unit_id="read", ordinal=0)
        self.assertEqual(item.group_id, f.prepared_step.model_step_id)
        self.assertEqual(item.source_ids, unit.source_ids)
        self.assertEqual(item.message_count, len(unit.messages))
        self.assertGreater(item.size_bytes, 0)
        self.assertEqual(item.text, "hello.txt")
        self.assertFalse(item.mandatory)
        self.assertFalse(item.failed)
        self.assertEqual(item.read_key[0], "hello.txt")
        self.assertEqual(len(item.read_key[1]), 64)
        self.assertEqual(item.read_key[2:], ("1", "20"))
        with f.db.transaction() as tx:
            for purpose in unit.source_ids:
                self.assertEqual(replay_candidates(tx, f.identity, purpose), (replace(item, mandatory=True),))

    async def test_incomplete_group_denied_and_closed_read_retained_as_failure(self):
        f = await self.completed(execute=False)
        with f.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "CONTEXT_REPLAY_GROUP_INCOMPLETE"):
            replay_candidates(tx, f.identity, "unrelated")
        InputService(f.scheduler, f.store).guidance(f.run["id"],
            {"kind": "guidance", "text": "Do not read that file"}, idempotency_key="withdraw-read")
        await self.cycle.close_tool_group(f.identity, self.group)
        await self.cycle.verify_tool_group(f.identity, self.group)
        with f.db.transaction() as tx:
            (item,) = replay_candidates(tx, f.identity, "unrelated")
        self.assertTrue(item.failed)
        self.assertIsNone(item.read_key)
        self.assertEqual(item.message_count, 2)
        self.assertEqual(len(item.source_ids), 2)
