"""Five original DeepSeek logical steps, native effects and semantic finalization.

Only the model HTTP responses are fixtures. This is not machine validation or
an installed desktop authorization test.
"""

import asyncio
from hashlib import sha256
import os
import unittest

import httpx

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.credentials import SecretValue
from devflow.tools.validation import canonical_bytes
from tests.models import test_deepseek_combined_owner as support


@unittest.skipUnless(os.name == "nt", "Actual Windows journals and Job required")
class DeepSeekCombinedSuccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.support = support.DeepSeekCombinedOwnerTests()
        self.support.addCleanup = self.addCleanup
        self.support.addAsyncCleanup = self.addAsyncCleanup
        self.support.enterAsyncContext = self.enterAsyncContext
        await self.support.asyncSetUp()
        self.f = f = self.support.fixture
        request = f.request
        f.request = lambda: request() | {"execution_limits": {"mode": "loop_only.v1", "max_loops": 5}}
        original_transport = f.transport

        def transport(spec):
            if len(f.requests) < 2:
                return original_transport(spec)

            def handle(request):
                role = spec.document()["role"]
                f.requests.append((role, request))
                self.assertEqual(role, {3: "actor", 4: "evaluator", 5: "reporter"}[len(f.requests)])
                if role == "actor":
                    payload = {"kind": "step_candidate", "rationale": "Original tool group completed",
                        "evidence_ids": []}
                else:
                    # Only registered semantic candidates authorize evaluation/report.
                    with f.db.snapshot() as db:
                        candidate, = db.execute("SELECT candidate_ref FROM role_candidates "
                            "WHERE kind='step_candidate'").fetchall()
                    if role == "evaluator":
                        payload = {"kind": "accept_step", "rationale": "Requested change addressed",
                            "criterion_ids": ["request_addressed"], "evidence_ids": [candidate[0]]}
                    else:
                        payload = {"kind": "final_report", "report": "Updated note.txt and observed after.",
                            "evidence_ids": [candidate[0]]}
                return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
                    "role": "assistant", "status": "completed", "content": [{"type": "output_text",
                    "text": canonical_bytes(payload).decode()}]}],
                    "usage": {"input_tokens": 13, "output_tokens": 7}})

            value = support._DeepSeekStream(self, httpx.MockTransport(handle))
            self.support.transports.append(value)
            return value

        f.transport = transport

    async def test_original_three_tool_continuation_reaches_formal_success(self):
        f = self.f
        f.enable()
        f.execution = f.compose()
        owner = f.execution.owner
        intent = f.prepare()
        run = f.confirm(intent)
        owner._credential_store.install(intent.id, digest=intent.sha256,
            confirmation_scope="original-main-document", confirmation_id="original-main-send",
            secret=SecretValue("offline-combined-secret"))
        driver = owner.start_confirmed(run["id"])
        loop, watcher = driver._task, driver.supervisor._task
        approvals = set()

        async def complete():
            while not driver._task.done():
                if driver.phase == "human_wait" and driver._turn_task is None:
                    wait = driver.position.waits[0]
                    if wait.binding.wait_id not in approvals:
                        approval = owner.human.get(driver.identity, wait.binding)
                        self.assertEqual((f.workspace / "note.txt").read_bytes(),
                            b"before\n" if not approvals else b"after\n")
                        owner.human.decide(driver.identity, wait.binding, {"decision": "approve",
                            "approval_revision": wait.binding.revision,
                            "expected_approval_version": approval["version"],
                            "expected_run_version": owner.runs.get(run["id"])["version"]},
                            idempotency_key="success_approval_" + str(len(approvals)))
                        approvals.add(wait.binding.wait_id)
                        driver.notify()
                await asyncio.sleep(0.05)
            return await driver.wait()

        outcome = await asyncio.wait_for(complete(), 1800)
        self.assertEqual((outcome.status, outcome.reason), ("succeeded", None), outcome)
        self.assertIs(driver._task, loop)
        self.assertIs(driver.supervisor._task, watcher)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual(len(approvals), 2)
        self.assertEqual([role for role, _ in f.requests], ["planner", "actor", "actor", "evaluator", "reporter"])
        self.assertEqual((f.workspace / "note.txt").read_bytes(), b"after\n")
        with f.db.snapshot() as db:
            def rows(table):
                return [dict(row) for row in db.execute("SELECT * FROM " + table + " ORDER BY rowid")]
            calls, mappings, groups = rows("tool_calls"), rows("role_tool_mappings"), rows("tool_group_results")
            steps, attempts = rows("model_steps"), rows("model_attempts")
            process, = rows("process_results")
            result, = [row for row in rows("messages") if row["usage_class"] == "run_result"]
            finished, = [loads(row["payload"]) for row in rows("run_events") if row["type"] == "run.finished"]
            self.assertEqual(rows("workspace_claims"), [])
            self.assertTrue(all(row["status"] == "settled" for row in rows("graph_segments")))
            self.assertEqual(len(rows("agent_completion_candidates")), 1)
            account = db.execute("SELECT consumed_tokens,reserved_tokens,model_attempts FROM budget_accounts").fetchone()
            self.assertEqual(tuple(account), (100, 0, 5))
            replay, = [row for row in rows("model_replay_sources") if row["group_ref"] is not None]
        self.assertEqual([(row["operation"], row["status"], row["adopted"]) for row in calls],
            [("read_file", "succeeded", 1), ("apply_patch", "succeeded", 1), ("execute_process", "succeeded", 1)])
        self.assertEqual((len(mappings), len(groups), len(steps), len(attempts)), (3, 1, 5, 5))
        self.assertEqual({row["accepted_attempt_id"] for row in steps}, {row["id"] for row in attempts})
        self.assertEqual([row["provider_call_id"] for row in mappings],
            ["combined_read_file", "combined_apply_patch", "combined_execute_process"])
        self.assertEqual({row["attempt_id"] for row in mappings}, {attempts[1]["id"]})
        self.assertEqual((replay["group_ref"], replay["result_ref"], replay["attempt_id"]),
            (mappings[0]["group_ref"], groups[0]["evidence_ref"], attempts[1]["id"]))
        for attempt in attempts:
            request, response = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(response, request=request)
            self.assertEqual((attempt["status"], attempt["attempt_no"]), ("completed", 1))
            self.assertEqual(request["step"]["model_profile"]["provider_id"], "deepseek")
            self.assertTrue(attempt["local_retirement_ref"] and response["response_complete"])
        actor = loads(attempts[1]["result"])
        original = loads(f.store.read_internal(ArtifactRef(**actor["continuation_ref"]["artifact"]), run_id=run["id"]))
        continued = loads(f.requests[2][1].content)
        assistant, = [message for message in continued["messages"] if message.get("tool_calls")]
        self.assertEqual(assistant, original["response"]["choices"][0]["message"])
        self.assertEqual(assistant["reasoning_content"], "original opaque reasoning")
        tool_messages = [message for message in continued["messages"] if message["role"] == "tool"]
        self.assertEqual([message["tool_call_id"] for message in tool_messages],
            [mapping["provider_call_id"] for mapping in mappings])
        for message, call, mapping in zip(tool_messages, calls, mappings, strict=True):
            output = loads(message["content"])
            self.assertEqual(output["outcome"], "succeeded")
            history = loads(output["content"])
            self.assertEqual((history["format"], history["call_id"], history["provider_call_id"], history["historical"]),
                ("devflow.tool-history.v1", call["id"], mapping["provider_call_id"], True))
            self.assertEqual(history["facts"]["result"], owner.tools.result(driver.identity, call["id"]).result)
        observation = loads(process["observation"])
        self.assertEqual((observation["tree_stopped"], observation["writers_drained"], process["disposed"]), (True, True, 1))
        stdout = SqliteArtifactRegistry(f.db).get_artifact(process["stdout_ref"])
        self.assertEqual(f.store.read_internal(stdout.reference, run_id=run["id"]), b"after\r\n")
        final = owner.runs.get(run["id"])
        self.assertEqual((final["status"], final["validation_status"]), ("succeeded", "not_run"))
        self.assertEqual(final["result_message_id"], result["id"])
        report = f.store.read_projection(result["content_ref"], run_id=run["id"])
        self.assertEqual(report, b"Updated note.txt and observed after.")
        self.assertEqual(result["content_hash"], sha256(report).hexdigest())
        self.assertEqual((finished["status"], finished["validation_status"]), ("succeeded", "not_run"))
        before = f.dump()
        self.assertEqual(await driver.wait(), outcome)
        for call in calls:
            self.assertIsNotNone(owner.tools.result(driver.identity, call["id"]))
        self.assertTrue(await owner.release_terminal(run["id"]))
        self.assertEqual(f.dump(), before)
        self.assertEqual([item.closes for item in self.support.transports], [1] * 5)
        self.assertTrue(all(item.stream is not None and item.stream.closed for item in self.support.transports))


if __name__ == "__main__":
    unittest.main()
