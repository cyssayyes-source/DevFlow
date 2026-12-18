"""Opt-in local embeddings and search through the original desktop Owner.

Model HTTP is offline. Indexing, mapped tools, replay, graph and finalization
are production implementations; this does not exercise desktop HTTP or UI.
"""

import asyncio
from dataclasses import replace
from hashlib import sha256
import os
import unittest

import httpx

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.runtime.desktop_profile_preset import build_desktop_agent_profile
from devflow.runtime.local_index_runtime import LocalIndexRuntime
from devflow.runtime.local_index_service import LocalIndexService
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.credentials import SecretValue
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.tools.local_embeddings import SemanticSearchSettings
from devflow.tools.validation import canonical_bytes
from tests.integration import test_desktop_agent_composition as support
from tests.models.generic_fixtures import tool_response
from tests.runtime.support import NOW


class SemanticOwnerFixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = f = support.DesktopAgentCompositionTests()
        f.addCleanup = self.addCleanup
        f.addAsyncCleanup = self.addAsyncCleanup
        f.enterAsyncContext = self.enterAsyncContext
        await f.asyncSetUp()
        self.source = b"def invoice_total(invoice):\n    return sum(invoice)\n"
        (f.workspace / "invoice.py").write_bytes(self.source)
        self.service = LocalIndexService(f.db, f.store)
        self.assertTrue(self.service.configure(SemanticSearchSettings(
            True, os.environ["DEVFLOW_TEST_MODEL_PATH"]))["model_ready"])
        self.index = LocalIndexRuntime(self.service)
        f.catalog = f.manager.install(created_at=NOW, index_context=self.index.context)
        self.index.select_build_tool(f.catalog.tools["build_index"])
        f.profile = build_desktop_agent_profile(f.binding, model_id="offline", thinking=False,
            streaming=False, catalog=f.catalog)
        f.options = replace(f.options, profiles=TrustedRunProfiles((f.profile,)),
            bindings=f.catalog.bindings, agent_catalog=f.catalog)
        original_request = f.request
        f.request = lambda: original_request() | {
            "text": "Build an index of invoice.py and find the invoice total function.",
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 5}}
        self.closes = []
        f.transport = self.transport

    def transport(self, spec):
        f, role = self.f, spec.document()["role"]

        def response(request):
            self.assertEqual((request.url.host, request.url.path), ("example.invalid", "/v1/responses"))
            f.requests.append((role, request))
            self.assertEqual(role, ("planner", "actor", "actor", "evaluator", "reporter")[len(f.requests) - 1])
            if len(f.requests) == 2:
                calls = [tool_response("openai", name=name, arguments=args, call_id=call_id)
                    for name, args, call_id in (
                        ("build_index", {"paths": ["invoice.py"], "scope": ".", "max_files": 1}, "original_build"),
                        ("semantic_search", {"query": "compute invoice total", "scope": ".", "top_k": 1},
                            "original_search"))]
                return httpx.Response(200, json=calls[0] | {
                    "output": [item for call in calls for item in call["output"]]})
            if role == "planner":
                payload = {"kind": "plan_proposal", "steps": [{"step_id": "inspect", "ordinal": 1,
                    "objective": "Locate the original invoice function using local search",
                    "goal_ids": ["original_request"], "depends_on": [], "required": True,
                    "acceptance": [{"criterion_id": "request_addressed", "kind": "semantic",
                        "requirement_ref": "original_request"}], "constraints": [],
                    "capabilities": ["workspace_read"]}]}
            elif role == "actor":
                payload = {"kind": "step_candidate", "rationale": "Original indexed function inspected",
                    "evidence_ids": []}
            else:
                with f.db.snapshot() as db:
                    candidate, = db.execute("SELECT candidate_ref FROM role_candidates "
                        "WHERE kind='step_candidate'").fetchall()
                payload = ({"kind": "accept_step", "rationale": "Original invoice function found",
                    "criterion_ids": ["request_addressed"], "evidence_ids": [candidate[0]]} if role == "evaluator" else
                    {"kind": "final_report", "report": "invoice.py defines invoice_total.",
                        "evidence_ids": [candidate[0]]})
            return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
                "role": "assistant", "status": "completed", "content": [{"type": "output_text",
                    "text": canonical_bytes(payload).decode()}]}], "usage": {"input_tokens": 13, "output_tokens": 7}})

        class Transport(httpx.MockTransport):
            async def aclose(inner):
                self.closes.append(role)
                await super().aclose()

        return Transport(response)

    async def exercise(self):
        f = self.f
        f.enable()
        f.execution = f.compose(index_runtime=self.index)
        owner = f.execution.owner
        intent = f.prepare()
        run = f.confirm(intent)
        owner._credential_store.install(intent.id, digest=intent.sha256,
            confirmation_scope="original-main-document", confirmation_id="original-main-send",
            secret=SecretValue("offline-semantic-secret"))
        driver = owner.start_confirmed(run["id"])
        loop, watcher = driver._task, driver.supervisor._task
        outcome = await asyncio.wait_for(driver.wait(), 900)
        self.assertEqual((outcome.status, outcome.reason), ("succeeded", None), outcome)
        self.assertIs(driver._task, loop)
        self.assertIs(driver.supervisor._task, watcher)
        await asyncio.wait_for(driver.supervisor.wait(), 10)
        self.assertEqual([role for role, _ in f.requests], ["planner", "actor", "actor", "evaluator", "reporter"])
        self.assertEqual((f.workspace / "invoice.py").read_bytes(), self.source)
        with f.db.snapshot() as db:
            def rows(table):
                return [dict(row) for row in db.execute("SELECT * FROM " + table + " ORDER BY rowid")]
            calls, mappings, groups = rows("tool_calls"), rows("role_tool_mappings"), rows("tool_group_results")
            steps, attempts = rows("model_steps"), rows("model_attempts")
            result, = [row for row in rows("messages") if row["usage_class"] == "run_result"]
            finished, = [loads(row["payload"]) for row in rows("run_events") if row["type"] == "run.finished"]
            self.assertEqual(rows("workspace_claims"), [])
            self.assertTrue(all(row["status"] == "settled" for row in rows("graph_segments")))
            self.assertEqual(len(rows("agent_completion_candidates")), 1)
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts WHERE kind IN "
                "('local_index_snapshot','local_index_manifest')").fetchone()[0], 2)
            account = db.execute("SELECT consumed_tokens,reserved_tokens,model_attempts FROM budget_accounts").fetchone()
            self.assertEqual(tuple(account), (100, 0, 5))
        self.assertEqual([(row["tool_id"], row["operation"], row["status"], row["adopted"]) for row in calls],
            [("native.build_index", "observe", "succeeded", 1),
             ("native.semantic_search", "observe", "succeeded", 1)])
        self.assertEqual([loads(row["tool_ref"]) for row in calls],
            [f.catalog.tools["build_index"], f.catalog.tools["semantic_search"]])
        self.assertEqual((len(mappings), len(groups), len(steps), len(attempts)), (2, 1, 5, 5))
        self.assertEqual({row["accepted_attempt_id"] for row in steps}, {row["id"] for row in attempts})
        data = []
        for call in calls:
            observation = owner.tools.result(driver.identity, call["id"])
            self.assertEqual((observation.status, observation.adopted), ("succeeded", True))
            body = loads(f.store.read_internal(ArtifactRef(**observation.result["data_ref"]), run_id=run["id"]))
            self.assertIsNone(body["error_code"])
            data.append(body["data"])
        build, found = data
        self.assertEqual([item["path"] for item in found["matches"]], ["invoice.py"])
        self.assertEqual(found["matches"][0]["sha256"], sha256(self.source).hexdigest())
        self.assertIn("invoice_total", found["matches"][0]["text"])
        self.assertEqual(found["index_revision"], build["index"]["revision"])
        self.assertEqual(found["coverage"]["stale_hits"], 0)
        self.assertFalse(found["coverage"]["complete"])
        for attempt in attempts:
            request, response = loads(attempt["request"]), loads(attempt["result"])
            validate_attempt_request(request)
            validate_attempt_result(response, request=request)
            self.assertEqual((attempt["status"], attempt["attempt_no"]), ("completed", 1))
            self.assertTrue(attempt["local_retirement_ref"] and response["response_complete"])
        continued = loads(f.requests[2][1].content)["input"]
        outputs = [item for item in continued if item.get("type") == "function_call_output"]
        self.assertEqual([item["call_id"] for item in outputs], ["original_build", "original_search"])
        for item, call, expected in zip(outputs, calls, data, strict=True):
            output = loads(item["output"])
            self.assertEqual(output["outcome"], "succeeded")
            history = loads(output["content"])
            self.assertEqual((history["call_id"], history["historical"]), (call["id"], True))
            self.assertEqual(history["facts"]["data"]["data"], expected)
        final = owner.runs.get(run["id"])
        self.assertEqual((final["status"], final["validation_status"]), ("succeeded", "not_run"))
        self.assertEqual(final["result_message_id"], result["id"])
        report = f.store.read_projection(result["content_ref"], run_id=run["id"])
        self.assertEqual(report, b"invoice.py defines invoice_total.")
        self.assertEqual(result["content_hash"], sha256(report).hexdigest())
        self.assertEqual((finished["status"], finished["validation_status"]), ("succeeded", "not_run"))
        before = f.dump()
        self.assertEqual(await driver.wait(), outcome)
        for call in calls:
            self.assertIsNotNone(owner.tools.result(driver.identity, call["id"]))
        self.assertTrue(await owner.release_terminal(run["id"]))
        self.assertEqual(f.dump(), before)
        self.assertEqual(self.closes, ["planner", "actor", "actor", "evaluator", "reporter"])


def actual_suite():
    class ActualSemanticOwnerTests(SemanticOwnerFixture):
        async def test_original_index_query_continuation_and_formal_success(self):
            await self.exercise()

    return unittest.TestSuite([ActualSemanticOwnerTests("test_original_index_query_continuation_and_formal_success")])
