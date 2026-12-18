"""Registered parser facts reach the next exact measured ChatModels request.

Trusted actor context and small model/ToolCycle roots remain explicit fixtures;
this does not claim production Owner scheduling or semantic retrieval quality.
"""

from copy import deepcopy
from dataclasses import asdict
import os
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.agent.role_output import role_output_schema
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.models.langchain_transport import LangChainTransport
from devflow.runtime import model_dispatch
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest
from devflow.runtime.sources import EMPTY_EVIDENCE_DIGEST
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.local_embeddings import LocalEmbeddings
from devflow.tools.symbol_index import TreeSitterSymbols
from tests.agent import test_index_tool_recovery as parser_support


class _ReplayMeter:
    def __init__(self, spec, provider, material, replay):
        self.spec, self.provider, self.material, self.replay = spec, provider, material, replay

    def measure(self, bundle, exposure):
        return model_dispatch.measure_dispatch(self.spec, dict(bundle), self.material,
            provider=self.provider, replay_artifacts=self.replay)


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class IndexModelContinuationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.parser = parser_support.IndexToolRecoveryTests(
            "test_original_parser_result_reopens_without_parse_or_index_build")
        p = self.parser
        p.addCleanup, p.addAsyncCleanup, p.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        p.setUp()

    async def asyncSetUp(self):
        await self.parser.asyncSetUp()

    async def test_original_parser_history_is_measured_sent_and_revocable(self):
        p = self.parser
        with (
            patch.object(p.index_service, "prepare_build", side_effect=AssertionError("No implicit build")),
            patch.object(LocalEmbeddings, "__init__", side_effect=AssertionError("No semantic model")),
        ):
            await p.consume_parser_result()
            with (
                patch.object(TreeSitterSymbols, "parse", side_effect=AssertionError("No parser during continuation")),
                patch.object(ReadOnlyToolGateway, "execute", side_effect=AssertionError("No tool redispatch")),
            ):
                await self.continue_original_result()

    async def continue_original_result(self):
        p, f = self.parser, self.parser.fixture
        original_step = f.prepared_step
        tool_facts = p.facts()
        f.sources = GenericContextSourceService(f.db, f.store, f.store, catalog=f.native.metadata)
        replay = f.sources.replay.acquire(f.identity, original_step.model_step_id, server_now=f.now)
        history = loads(replay.messages)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[1]["message"]["tool_call_id"], f.provider_call_id)
        parsed = loads(history[1]["message"]["content"])
        self.assertTrue(parsed["historical"])
        self.assertEqual(parsed["call_id"], p.call_id)
        self.assertEqual(parsed["facts"]["coverage"], "complete_result_data")
        self.assertEqual(parsed["facts"]["data"]["data"]["symbols"][0]["name"], "invoice_total")
        replay_material = f.sources.replay.material(f.run["id"], (replay.response_ref,), server_now=f.now)

        publication = f.sources.prepare_exposure(f.run["id"], model_profile=f.profile, role="actor", tools=())
        with f.db.transaction() as tx:
            exposure = f.sources.register_exposure(tx, f.identity, publication, server_now=f.now)
            trigger_id = tx.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                (f.run["id"],)).fetchone()[0]
            tx.commit()
        material = {**f.sources.load_tool_material(f.run["id"], exposure.reference), **replay_material.tool_artifacts}
        f.spec = f.dispatch_spec(exposure)
        provider = model_dispatch._provider(f.spec, material, artifacts=f.artifacts, credentials=f.credentials)
        self.addAsyncCleanup(provider.aclose)
        self.assertIs(type(provider._transport), LangChainTransport)
        trigger = f.sources.acquire(f.run["id"], trigger_id, kind="trigger", server_now=f.now)
        trigger_unit = f.sources.prepare_unit(trigger, unit_id="trigger", ordinal=0, mandatory=True, server_now=f.now)
        prepared = GenericContextBuilder(_ReplayMeter(f.spec, provider, material, replay_material.artifacts),
            tool_exposure_ref=asdict(exposure.reference)).build(
                assembly_id="parser-continuation", context=f.context, model_profile=f.profile, role="actor",
                units=(trigger_unit, replay.unit(unit_id="original-parser-group", ordinal=1, mandatory=True)),
                sources=(trigger.source, *replay.sources), exposure=exposure.snapshot,
                capacity=f.capacity, server_now=f.now)
        publication = f.sources.prepare_context(f.run["id"], prepared, dispatch=f.spec)
        with f.db.transaction() as tx:
            registered = f.sources.register_context(tx, f.identity, publication, server_now=f.now)
            tx.commit()
        self.assertEqual(len(f.http_calls), 1)
        bundle = loads(prepared.input_bytes)
        f.basis = DecisionBasis(f.run["id"], f.identity.execution_epoch, 0, 0,
            prepared.source_guard, EMPTY_EVIDENCE_DIGEST)
        step = {key: deepcopy(bundle[key]) for key in ("contract_version", "context", "model_profile", "role",
            "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")}
        step.update(model_step_id="parser-continuation-step", expected_step_version=1,
            input_ref=asdict(registered.input_ref), input_hash=registered.input_ref.sha256,
            max_output_tokens=100, timeout_seconds=10)
        f.prepared_context, f.step_request = prepared, step

        async def checkpoint(identity, prepared_step):
            await f.driver.verify_prepared_step(identity, prepared_step)

        async def response(request):
            f.http_calls.append(request)
            self.assertEqual((request.method, request.url.host, request.url.path),
                ("POST", "example.invalid", "/v1/responses"))
            body = loads(request.content)
            outputs = [item for item in body["input"] if item.get("type") == "function_call_output"]
            calls = [item for item in body["input"] if item.get("type") == "function_call"]
            self.assertEqual(len(outputs), 1)
            self.assertEqual(outputs[0]["call_id"], f.provider_call_id)
            output = loads(outputs[0]["output"])
            self.assertEqual(output["outcome"], "succeeded")
            self.assertEqual(loads(output["content"]), parsed)
            self.assertEqual([(item["name"], item["call_id"]) for item in calls], [(f.provider_name, f.provider_call_id)])
            self.assertFalse(body.get("tools"))
            self.assertEqual(len(request.content), prepared.measurement.request_bytes)
            return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
                "role": "assistant", "content": [{"type": "output_text", "text": "invoice_total is a function"}]}],
                "usage": {"input_tokens": 21, "output_tokens": 7}})

        f.checkpoint_check, f.http_handler = checkpoint, response
        f.gateway = f.make_gateway()
        f.prepared_step = f.gateway.register_step(f.identity, "parser-continuation-request", step, role="actor",
            expected_output_schema=role_output_schema("actor"), basis=f.basis,
            input_token_bound=prepared.measurement.input_tokens, counter_version=prepared.measurement.counter_version)
        async with open_checkpoint_store(f.root / "parser_continuation.sqlite3") as saver:
            f.saver = saver
            f.driver = f.make_driver()
            position = await f.driver.start({"identity": asdict(f.identity),
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
                "model_request": asdict(ModelRoleRequest(f.prepared_step.request_id, "actor", "parser-result"))})
            position = await f.driver.advance(position)
            self.assertTrue((await f.driver.stop_and_drain(timeout=5)).writers_stopped)
            f.driver = f.make_driver()
            self.assertEqual(await f.driver.inspect(), position)
            await f.driver.advance(position)
            snapshot = await f.driver.graph.aget_state(f.driver.config, subgraphs=True)
            outcome = ModelOutcome(**snapshot.tasks[0].state.values["model_outcome"])
            self.assertEqual(outcome.kind, "accepted", outcome.error_code)
            self.assertTrue((await f.driver.stop_and_drain(timeout=5)).writers_stopped)
        self.assertEqual(len(f.http_calls), 2)
        self.assertEqual(f.gateway.budget(f.run["id"])["consumed"]["tokens"], 48)
        after = p.facts()
        for table in tool_facts.keys() - {"model_attempts"}:
            self.assertEqual(after[table], tool_facts[table], table)
        self.assertEqual(len(after["model_attempts"]), 2)
        self.assertEqual((f.repo / "invoice.py").read_bytes(), p.source_bytes)

        # Reopening and serializing history never makes its original source irrevocable.
        original_source = replay.sources[0]
        with f.db.transaction() as tx:
            f.sources.invalidate(tx, run_id=f.run["id"], source_id=original_source.source_id,
                expected_validity_version=original_source.validity_version, status="stale",
                reason="original parser replay source withdrawn", actor="test", server_now=f.now)
            tx.commit()
        reopened = GenericContextSourceService(f.db, f.store, f.store, catalog=f.native.metadata)
        with self.assertRaises(AdmissionDenied):
            reopened.replay.acquire(f.identity, original_step.model_step_id, server_now=f.now)
        self.assertEqual(p.facts(), after)
        self.assertEqual(len(f.http_calls), 2)


if __name__ == "__main__":
    unittest.main()
