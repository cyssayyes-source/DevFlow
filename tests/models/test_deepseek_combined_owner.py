"""DeepSeek SSE over the original combined desktop composition and journals.

Reuses A94's actual two-approval read/patch/Windows-process acceptance. Only
trusted provider settings and offline HTTP framing change; no live credential.
"""

import asyncio
from dataclasses import replace
import os
import unittest

import httpx

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.desktop_profile_preset import build_desktop_agent_profile
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.credentials import ProviderBinding, SecretValue
from devflow.application.runs.profiles import TrustedRunProfiles
from tests.integration import test_desktop_agent_composition as combined
from tests.models.streaming_fixtures import WireStream, event


class _DeepSeekStream(httpx.AsyncBaseTransport):
    def __init__(self, case, original):
        self.case, self.original = case, original
        self.closes = 0
        self.stream = None

    async def handle_async_request(self, request):
        self.case.assertEqual((request.method, request.url.host, request.url.path),
            ("POST", "example.invalid", "/v1/chat/completions"))
        body = loads(request.content)
        self.case.assertIs(body["stream"], True)
        self.case.assertEqual(body["thinking"], {"type": "enabled"})
        original = await self.original.handle_async_request(request)
        content = loads(await original.aread())
        await original.aclose()
        base = {"id": "combined_deepseek", "model": "offline", "object": "chat.completion.chunk"}

        def chunk(delta, finish=None):
            return event({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})

        frames = [chunk({"role": "assistant", "content": None, "reasoning_content": "original opaque reasoning"})]
        calls = [item for item in content["output"] if item["type"] == "function_call"]
        if calls:
            # Exercise independent call indices and incremental argument assembly.
            for index, call in enumerate(calls):
                arguments = call["arguments"]
                frames.append(chunk({"tool_calls": [{"index": index, "id": call["call_id"], "type": "function",
                    "function": {"name": call["name"], "arguments": arguments[:11]}}]}))
                frames.append(chunk({"tool_calls": [{"index": index,
                    "function": {"arguments": arguments[11:]}}]}))
        else:
            text = content["output"][0]["content"][0]["text"]
            frames.extend((chunk({"content": text[:19]}), chunk({"content": text[19:]})))
        frames.append(chunk({}, "tool_calls" if calls else "stop"))
        frames.append(event({**base, "choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 7}}))
        frames.append(event("[DONE]"))
        self.stream = WireStream(frames)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.stream)

    async def aclose(self):
        self.closes += 1
        await self.original.aclose()


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace, journals and Job required")
class DeepSeekCombinedOwnerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = combined.DesktopAgentCompositionTests(
            "test_last_actor_executes_all_three_original_tools_before_the_loop_limit")
        f = self.fixture
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        await f.asyncSetUp()
        f.binding = ProviderBinding("combined-deepseek", 1, "deepseek", "deepseek.chat-completions.v1",
            "https://example.invalid/v1", "combined-offline-secret")
        SqliteProviderConfigurations(f.db).register(f.binding, expected_version=None)
        f.profile = build_desktop_agent_profile(f.binding, model_id="offline", thinking=True,
            streaming=True, catalog=f.catalog)
        f.options = replace(f.options, profiles=TrustedRunProfiles((f.profile,)))
        self.transports = []
        original_transport = f.transport

        def transport(spec):
            self.assertEqual(spec.document()["model_binding"]["profile"]["provider_id"], "deepseek")
            value = _DeepSeekStream(self, original_transport(spec))
            self.transports.append(value)
            return value

        f.transport = transport

    async def test_streamed_three_call_group_retains_both_approvals_and_real_effects(self):
        f = self.fixture
        f.enable()
        f.execution = f.compose()
        owner = f.execution.owner
        intent = f.prepare()
        run = f.confirm(intent)
        owner._credential_store.install(intent.id, digest=intent.sha256, confirmation_scope="original-main-document",
            confirmation_id="original-main-send", secret=SecretValue("offline-combined-secret"))
        config = owner.runs.configuration(run["id"])
        self.assertCountEqual(config["patch_tools"],
            [f.catalog.tools[name] for name in ("apply_patch", "write_file", "edit_file")])
        self.assertEqual(config["process_tools"], [f.catalog.tools["execute_process"]])
        self.assertEqual(f.requests, [])
        driver = owner.start_confirmed(run["id"])
        approvals = set()

        async def complete():
            while not driver._task.done():
                if driver.phase == "human_wait" and driver._turn_task is None:
                    wait = driver.position.waits[0]
                    if wait.binding.wait_id not in approvals:
                        approval = owner.human.get(driver.identity, wait.binding)
                        self.assertEqual((f.workspace / "note.txt").read_bytes(), b"before\n" if not approvals else b"after\n")
                        owner.human.decide(driver.identity, wait.binding, {"decision": "approve",
                            "approval_revision": wait.binding.revision, "expected_approval_version": approval["version"],
                            "expected_run_version": owner.runs.get(run["id"])["version"]},
                            idempotency_key="deepseek_approve_" + str(len(approvals)))
                        approvals.add(wait.binding.wait_id)
                        driver.notify()
                await asyncio.sleep(0.05)
            return await driver.wait()

        outcome = await asyncio.wait_for(complete(), 480)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"), outcome)
        self.assertEqual(len(approvals), 2)
        self.assertEqual([role for role, _ in f.requests], ["planner", "actor"])
        self.assertEqual((f.workspace / "note.txt").read_bytes(), b"after\n")
        with f.db.snapshot() as db:
            calls = [dict(row) for row in db.execute("SELECT * FROM tool_calls ORDER BY rowid")]
            process = dict(db.execute("SELECT * FROM process_results WHERE call_id=?", (calls[-1]["id"],)).fetchone())
            self.assertEqual([(row["operation"], row["status"], row["adopted"]) for row in calls],
                [("read_file", "succeeded", 1), ("apply_patch", "succeeded", 1), ("execute_process", "succeeded", 1)])
            for table, expected in (("workspace_claims", 0), ("model_steps", 2), ("model_attempts", 2)):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], expected)
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 1)
        observation = loads(process["observation"])
        self.assertEqual((observation["tree_stopped"], observation["writers_drained"], process["disposed"]), (True, True, 1))
        artifact = SqliteArtifactRegistry(f.db).get_artifact(process["stdout_ref"])
        self.assertEqual(f.store.read_internal(artifact.reference, run_id=run["id"]), b"after\r\n")
        before = f.dump()
        for call in calls:
            self.assertIsNotNone(owner.tools.result(driver.identity, call["id"]))
        self.assertEqual(await driver.wait(), outcome)
        self.assertEqual(f.dump(), before)
        self.assertEqual(owner.runs.get(run["id"])["validation_status"], "not_run")
        self.assertTrue(await owner.release_terminal(run["id"]))
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        self.assertTrue(all(item.stream is not None and item.stream.closed for item in self.transports))
        with f.db.snapshot() as db:
            attempts = [dict(row) for row in db.execute("SELECT * FROM model_attempts ORDER BY rowid")]
            mappings = [dict(row) for row in db.execute("SELECT * FROM role_tool_mappings ORDER BY ordinal")]
            account = db.execute("SELECT consumed_tokens,reserved_tokens,model_attempts FROM budget_accounts").fetchone()
            self.assertEqual(tuple(account), (40, 0, 2))
        self.assertEqual([row["provider_call_id"] for row in mappings],
            ["combined_read_file", "combined_apply_patch", "combined_execute_process"])
        for attempt in attempts:
            request, result = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(result, request=request)
            self.assertEqual(request["step"]["model_profile"]["provider_id"], "deepseek")
            self.assertIsNotNone(attempt["local_retirement_ref"])
            continuation = loads(f.store.read_internal(ArtifactRef(**result["continuation_ref"]["artifact"]),
                run_id=attempt["run_id"]))
            self.assertTrue(continuation["transport"]["terminal_seen"])
            self.assertTrue(continuation["transport"]["done_seen"])
            self.assertFalse(continuation["transport"]["truncated"])
            self.assertIsNone(continuation["transport"]["error_code"])
            self.assertEqual(continuation["response"]["choices"][0]["message"]["reasoning_content"],
                "original opaque reasoning")


if __name__ == "__main__":
    unittest.main()
