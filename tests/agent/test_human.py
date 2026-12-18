from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from langgraph.graph import START, StateGraph

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.human import (
    HumanState, WaitEntry, WaitProtocolError, WaitRequest, compile_human_graph,
)
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import GraphIdentity, ResumeIntent, WaitBinding


class LedgerRuntime:
    """Durable test ledger, deliberately not an implementation of A's protocol."""

    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS receipts (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.route = "proceed"
        self.withdrawn = False
        self.inspected_unentered = False
        self.binding = WaitBinding("approval", "wait-one", 1)
        self.after_calls = 0
        self.prepare_calls = 0
        self.entry_positions = []
        self.inspect_positions = []

    def put(self, key, value):
        body = json.dumps(value, sort_keys=True)
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row is not None and row[0] != body:
            raise WaitProtocolError("Conflicting fixture receipt")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO receipts VALUES (?, ?)", (key, body))

    async def prepare_wait(self, identity, request):
        self.prepare_calls += 1
        self.put("prepare", {"identity": asdict(identity), "request": asdict(request)})
        return self.binding

    async def recheck_wait_entry(self, identity, request, binding, position):
        if position.identity != identity:
            raise WaitProtocolError("Entry origin belongs to another execution")
        self.entry_positions.append(position)
        outcome = "withdrawn_unentered" if self.withdrawn else "enter"
        return WaitEntry(binding, "dispatch-one", outcome, "evidence-entry")

    async def inspect_wait_entry(self, identity, entry, position):
        if position.identity != identity:
            raise WaitProtocolError("Inspect origin belongs to another execution")
        self.inspect_positions.append(position)
        return replace(entry, outcome="withdrawn_unentered") if self.inspected_unentered else entry

    async def settle_unentered_wait(self, identity, entry):
        self.put("unentered", asdict(entry))

    def confirm(self, evidence):
        if evidence.status != "consumed":
            raise WaitProtocolError("Fixture coordinator requires graph evidence")
        self.put("consumed", evidence.intent_id)

    async def after_wait(self, identity, request, consumption, entry):
        self.after_calls += 1
        key = "consumed" if consumption is not None else "unentered"
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row is None or (consumption is not None and json.loads(row[0]) != consumption.intent_id):
            raise WaitProtocolError("Consumption has not been confirmed")
        return self.route

    def close(self):
        self.db.close()


class RootState(HumanState, total=False):
    input_cursor: dict[str, int]
    boundary_kind: str
    continuation_id: str
    completion: str | None


def compile_root(saver, runtime):
    human = compile_human_graph(runtime)

    async def human_wrapper(value):
        result = await human.ainvoke({key: value[key] for key in ("identity", "wait_request")})
        return {key: result[key] for key in ("wait_binding", "wait_entry", "wait_consumption", "wait_route")}

    root = StateGraph(RootState)
    root.add_node("initialize", lambda _: {})
    root.add_node("human", human_wrapper)
    root.add_node("completion_boundary", lambda _: {"boundary_kind": "completion_candidate", "completion": "candidate"})
    root.add_node("completion_gate", lambda _: {"boundary_kind": "boundary"})
    root.add_node("input_sync", lambda _: {})
    root.add_edge(START, "initialize")
    root.add_edge("initialize", "human")
    root.add_edge("human", "completion_boundary")
    root.add_edge("completion_boundary", "completion_gate")
    root.add_edge("completion_gate", "input_sync")
    root.add_edge("input_sync", "human")
    return root.compile(checkpointer=saver, interrupt_after=["initialize", "completion_boundary"], interrupt_before=["completion_gate", "input_sync"])


class HumanGraphTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "graph.db"
        self.business_path = Path(self.directory.name) / "ledger.db"
        self.runtime = LedgerRuntime(self.business_path)
        self.identity = GraphIdentity("run-one", "thread-one", 1, "human-candidate.v1", 1)
        self.request = WaitRequest("request-one", "approval", "artifact-proposal", 0, 0)

    def tearDown(self):
        self.runtime.close()
        self.directory.cleanup()

    def initial(self):
        return {"identity": asdict(self.identity), "wait_request": asdict(self.request), "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}

    def driver(self, saver):
        return DurableGraphAdapter(compile_root(saver, self.runtime), saver, self.identity)

    async def prepared(self, driver):
        initial = await driver.start(self.initial())
        self.assertEqual(self.runtime.prepare_calls, 0)
        prepared = await driver.advance(initial)
        self.assertFalse(prepared.waits)
        self.assertEqual(self.runtime.prepare_calls, 1)
        return prepared

    async def test_real_wait_restart_and_consumption_before_runtime_confirmation(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            prepared = await self.prepared(driver)
            waiting = await driver.advance(prepared)
            self.assertEqual(self.runtime.entry_positions, [prepared])
            self.assertEqual(self.runtime.inspect_positions, [prepared])
            self.assertTrue(any(task.checkpoint_namespace for task in prepared.tasks))
            self.assertEqual(waiting.kind, "human_wait")
            self.assertTrue(waiting.waits[0].checkpoint_namespace)
            self.assertEqual((await driver.inspect_wait(self.runtime.binding)).status, "entered")
            await driver.stop_and_drain(timeout=1)

        self.runtime.close()
        self.runtime = LedgerRuntime(self.business_path)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            restored = await driver.inspect()
            self.assertEqual(restored, waiting)
            consumed = await driver.resume(restored, ResumeIntent("intent-one", restored.waits[0], "decision", "artifact-decision"))
            self.assertEqual(self.runtime.inspect_positions, [restored])
            self.assertFalse(consumed.waits)
            self.assertEqual(self.runtime.prepare_calls, 0)
            self.assertEqual(self.runtime.after_calls, 0)
            evidence = await driver.inspect_wait(self.runtime.binding)
            self.assertEqual(evidence.status, "consumed")
            self.assertEqual(evidence.intent_id, "intent-one")
            self.runtime.confirm(evidence)
            self.runtime.route = "input_sync"
            completed = await driver.advance(consumed)
            self.assertEqual(completed.kind, "completion_candidate")
            state = await driver.graph.aget_state(driver.config)
            self.assertEqual(state.values["wait_route"], "input_sync")
            self.assertEqual(self.runtime.after_calls, 1)

    async def test_withdrawal_at_prepared_boundary_creates_no_interrupt(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            prepared = await self.prepared(driver)
            self.runtime.withdrawn = True
            unentered = await driver.advance(prepared)
            self.assertFalse(unentered.waits)
            self.assertEqual((await driver.inspect_wait(self.runtime.binding)).status, "unverified")
            completed = await driver.advance(unentered)
            self.assertEqual(completed.kind, "completion_candidate")
            self.assertIsNone((await driver.graph.aget_state(driver.config)).values["wait_consumption"])

    async def test_withdrawn_entered_wait_still_consumes_original_intent(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            waiting = await driver.advance(await self.prepared(driver))
            self.runtime.withdrawn = True
            consumed = await driver.resume(waiting, ResumeIntent("withdraw-one", waiting.waits[0], "withdraw", "artifact-withdrawal"))
            evidence = await driver.inspect_wait(self.runtime.binding)
            self.runtime.confirm(evidence)
            self.runtime.route = "paused"
            await driver.advance(consumed)
            self.assertEqual((await driver.graph.aget_state(driver.config)).values["wait_route"], "paused")

    async def test_business_confirmation_is_required_after_consumption(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            waiting = await driver.advance(await self.prepared(driver))
            consumed = await driver.resume(waiting, ResumeIntent("intent-one", waiting.waits[0], "decision", "artifact-decision"))
            with self.assertRaisesRegex(WaitProtocolError, "not been confirmed"):
                await driver.advance(consumed)

    async def test_question_uses_answer_and_does_not_append_body(self):
        self.runtime.binding = WaitBinding("question", "question-one", 1)
        self.request = replace(self.request, kind="question")
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            waiting = await driver.advance(await self.prepared(driver))
            consumed = await driver.resume(waiting, ResumeIntent("answer-one", waiting.waits[0], "answer", "artifact-answer"))
            self.runtime.confirm(await driver.inspect_wait(self.runtime.binding))
            await driver.advance(consumed)
            state = (await driver.graph.aget_state(driver.config)).values
            self.assertEqual(state["input_cursor"], {"applied_input_seq": 0, "context_revision": 0})
            self.assertEqual(state["wait_consumption"]["payload_ref"], "artifact-answer")

    async def test_unentered_dispatch_reconciliation_does_not_invent_resume(self):
        self.runtime.inspected_unentered = True
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            prepared = await self.prepared(driver)
            parked = await driver.advance(prepared)
            self.assertFalse(parked.waits)
            settled = await driver.advance(parked)
            self.assertFalse(settled.waits)
            completed = await driver.advance(settled)
            self.assertEqual(completed.kind, "completion_candidate")

    async def test_entered_interrupt_cannot_be_reclassified_as_unentered(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            waiting = await driver.advance(await self.prepared(driver))
            self.runtime.inspected_unentered = True
            with self.assertRaisesRegex(WaitProtocolError, "entered interrupt"):
                await driver.resume(waiting, ResumeIntent(
                    "withdraw-one", waiting.waits[0], "withdraw", "artifact-withdrawal",
                ))
            self.assertEqual(self.runtime.after_calls, 0)


if __name__ == "__main__":
    unittest.main()
