"""Native context, persisted dispatch and Gateway adoption over offline SDK HTTP.

The graph root is a test composition. No tool execution or full AgentRuntime/G3
task acceptance is claimed by this focused model boundary integration.
"""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import unittest
from unittest.mock import patch

import httpx
from langgraph.types import StateSnapshot

from contracts.validation import loads
from devflow.agent.decisions import DecisionBasis
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.model_call import compile_model_call_graph
from devflow.agent.role_output import role_output_schema
from devflow.agent.role_output_v2 import decode_tool_candidate, prepare_generic_role_output
from devflow.context.builder import ContextError, canonical_bytes
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.meter import ByteEstimatePolicy
from devflow.context.meter_v2 import GenericRequestMeter
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models.generic_providers import GenericDeepSeekProvider, GenericOpenAIProvider
from devflow.infrastructure.models.request_projection import project_wire_request
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.infrastructure.models.sdk_transport import OpenAISDKTransport
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, GenericModelDispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ModelRoleRequest
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.workspaces.models import FileIdentity
from devflow.runtime.runs import RunService
from devflow.runtime.sources import EMPTY_EVIDENCE_DIGEST
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.tools.readonly import ReadOnlyTools
from devflow.workspaces.models import WorkspaceRoot
from tests.models.generic_fixtures import tool_response
from tests.models.streaming_fixtures import WireStream, event
from tests.agent.test_workflows import compile_workflow_root
from tests.runtime.support import RuntimeFixture


class GenericSourceSDKChecks(RuntimeFixture):
    provider_id = "openai"
    provider_name = "read_workspace_exact"
    provider_call_id = "provider_native_read_1"
    arguments = {"path": "README.md", "start_line": 1, "max_lines": 20}

    def setUp(self):
        self.setup_runtime()
        self.now = datetime.now(timezone.utc)
        self.http_calls, self.secret_reads, self.http_transports = [], [], []
        self.streaming = False
        self.read_file = self.enterContext(patch.object(
            ReadOnlyTools, "read_file", side_effect=AssertionError("Tool execution is outside this test"),
        ))
        self.native = NativeReadCatalog(self.db, self.store)
        installed = self.native.install(created_at=self.now.isoformat())
        self.catalog, self.tool = installed.snapshot, installed.tools["read_file"]
        with self.db.transaction() as tx:
            for tool in installed.tools.values():
                self.native.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.catalog["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        self.profile = {
            "provider_id": self.provider_id, "model_id": "offline", "config_version": 1,
            "adapter_version": "native-source-sdk-v1", "capability_version": "native-read-v1",
            "api_profile": "openai.responses.v1" if self.provider_id == "openai" else "deepseek.chat-completions.v1",
        }
        self.binding = ProviderBinding("native-source-sdk", 1, self.provider_id, self.profile["api_profile"],
                                       "https://provider.test/v1", "offline-secret-ref")
        self.configurations = SqliteProviderConfigurations(self.db)
        self.configurations.register(self.binding, expected_version=None)
        self.service = RunService(self.db, self.native.metadata, observe_root=lambda path: WorkspaceRoot(
            path, FileIdentity(1, 10 if path == "C:/one" else 20)))
        creation = {
            "text": "Inspect workspace", "execution_mode": "controlled_local",
            "model": {key: self.profile[key] for key in ("provider_id", "model_id", "api_profile")},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                       "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                       "deadline_seconds": 600, "max_graph_steps": 30},
        }
        prepared_run = self.service.prepare("first", creation, binding=self.binding, catalog=self.catalog,
            graph_version="native-source-sdk-v1", state_schema_version=1, capabilities=frozenset({"workspace_read"}))
        self.run = self.service.create("first", creation, idempotency_key="native-source-sdk", prepared=prepared_run)
        self.identity = self.scheduler.schedule(self.run["id"])
        self.context = {"run_id": self.run["id"], "workspace_id": self.run["workspace_id"],
                        "execution_epoch": self.identity.execution_epoch, "context_revision": 0, "based_input_seq": 0}
        self.sources = GenericContextSourceService(self.db, self.store, self.store, catalog=self.native.metadata)
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile,
                                  thinking=self.provider_id == "deepseek")
        self.capacity = CapacityPolicy(20000, 19000, 1000, 0)
        self.estimate_policy = ByteEstimatePolicy(sha256(canonical_bytes(self.profile)).hexdigest(),
                                                  "native-source-sdk-v1", 1, 1024, 32, 64)

        def read_secret(reference):
            self.secret_reads.append(reference)
            return "offline-fixture-secret"

        self.resolver = PersistentCredentialResolver(self.configurations, secret_reader=read_secret)
        self.credentials = BoundModelCredentials(self.binding, self.model, self.resolver)
        self.artifacts = RunModelArtifacts(self.run["id"], reader=self.store, writer=self.store,
                                          register=self.register_artifact)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def register_artifact(self, record):
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, record, kind="model", created_at=self.now.isoformat())
            tx.commit()

    async def http_handler(self, request):
        self.http_calls.append(request)
        expected_path = "/v1/responses" if self.provider_id == "openai" else "/v1/chat/completions"
        self.assertEqual((request.method, request.url.host, request.url.path), ("POST", "provider.test", expected_path))
        response = tool_response(self.provider_id, name=self.provider_name,
                                 arguments=self.arguments, call_id=self.provider_call_id)
        if not self.streaming:
            return httpx.Response(200, json=response)
        identity = {"id": "response_native_source", "model": self.profile["model_id"]}
        if self.provider_id == "openai":
            final = {**identity, **response}
            frames = [event({"type": "response.created", "sequence_number": 0,
                             "response": {**identity, "status": "in_progress", "output": []}}, "response.created"),
                      event({"type": "response.completed", "sequence_number": 1, "response": final}, "response.completed")]
        else:
            message = response["choices"][0]["message"]
            message["tool_calls"][0]["index"] = 0
            base = {**identity, "object": "chat.completion.chunk"}
            frames = [event({**base, "choices": [{"index": 0, "delta": message, "finish_reason": None}]}),
                      event({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}),
                      event({**base, "choices": [], "usage": response["usage"]}), event("[DONE]")]
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(frames))

    async def build_context(self):
        publication = self.sources.prepare_exposure(self.run["id"], model_profile=self.profile,
            role="actor", tools=((self.provider_name, self.tool),))
        with self.db.transaction() as tx:
            exposure = self.sources.register_exposure(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        material = self.sources.load_tool_material(self.run["id"], exposure.reference)
        implementation = GenericOpenAIProvider if self.provider_id == "openai" else GenericDeepSeekProvider
        provider = implementation(self.model, artifacts=self.artifacts, credentials=self.credentials,
            tool_artifacts=material, transport=OpenAISDKTransport(http_transport=httpx.MockTransport(self.http_handler)))
        self.addAsyncCleanup(provider.aclose)
        with self.db.snapshot() as db:
            trigger = db.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()[0]
        acquired = self.sources.acquire(self.run["id"], trigger, kind="trigger", server_now=self.now)
        unit = self.sources.prepare_unit(acquired, unit_id="trigger", ordinal=0, mandatory=True, server_now=self.now)
        meter = GenericRequestMeter(provider, model_profile=self.profile, role="actor", tool_catalog=self.catalog,
            tool_exposure_ref=asdict(exposure.reference), tool_exposure_digest=exposure.snapshot.sha256,
            max_output_tokens=100, thinking=self.model.thinking, streaming=self.streaming, artifacts={},
            policy=self.estimate_policy)
        prepared = GenericContextBuilder(meter, tool_exposure_ref=asdict(exposure.reference)).build(
            assembly_id="native-source-sdk", context=self.context, model_profile=self.profile, role="actor",
            units=(unit,), sources=(acquired.source,), exposure=exposure.snapshot,
            capacity=self.capacity, server_now=self.now)
        return provider, prepared, exposure, material

    def dispatch_spec(self, exposure, **changes):
        options = dict(run_id=self.run["id"], provider_binding=self.binding, model_binding=self.model,
            role="actor", tool_catalog=self.catalog, tool_exposure_ref=asdict(exposure.reference),
            max_output_tokens=100, timeout_seconds=10, streaming=self.streaming,
            capacity=self.capacity, estimate_policy=self.estimate_policy)
        options.update(changes)
        return FrozenModelDispatchSpec.create(**options)

    async def prepare_request(self):
        provider, prepared, exposure, material = await self.build_context()
        self.spec = self.dispatch_spec(exposure)
        publication = self.sources.prepare_context(self.run["id"], prepared, dispatch=self.spec)
        with self.db.transaction() as tx:
            registered = self.sources.register_context(tx, self.identity, publication, server_now=self.now)
            tx.commit()
        self.basis = DecisionBasis(self.run["id"], self.identity.execution_epoch, 0, 0,
                                   prepared.source_guard, EMPTY_EVIDENCE_DIGEST)
        bundle = loads(prepared.input_bytes)
        step = {key: deepcopy(bundle[key]) for key in ("contract_version", "context", "model_profile", "role",
                                                      "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")}
        step.update(model_step_id="native-source-step", expected_step_version=1, input_ref=asdict(registered.input_ref),
                    input_hash=registered.input_ref.sha256, max_output_tokens=100, timeout_seconds=10)
        with self.db.transaction() as tx:
            self.sources.check_request(tx, self.basis, step, role="actor", input_token_bound=prepared.measurement.input_tokens,
                counter_version=prepared.measurement.counter_version, server_now=self.now)
            self.sources.tool_check(tx, step, self.service.configuration(self.run["id"]))
        self.step_request, self.prepared_context = step, prepared
        self.gateway = self.make_gateway()
        self.assertFalse(self.http_calls)
        self.assertFalse(self.secret_reads)
        return provider, prepared, exposure, material

    def artifacts_factory(self, spec):
        self.assertEqual(spec, self.spec)
        return RunModelArtifacts(spec.document()["run_id"], reader=self.store, writer=self.store,
                                 register=self.register_artifact)

    def credentials_factory(self, spec):
        self.assertEqual(spec, self.spec)
        document = spec.document()
        return BoundModelCredentials(ProviderBinding(**document["provider_binding"]),
                                     ModelBinding(**document["model_binding"]), self.resolver)

    def http_transport_factory(self, spec):
        self.assertEqual(spec, self.spec)
        transport = httpx.MockTransport(self.http_handler)
        self.http_transports.append(transport)
        return transport

    def make_gateway(self):
        self.dispatch = GenericModelDispatch(self.sources, artifacts_factory=self.artifacts_factory,
            credentials_factory=self.credentials_factory, http_transport_factory=self.http_transport_factory)
        gateway = ModelGateway(self.db, self.scheduler, self.store, self.dispatch.factory,
            protocol=ModelProtocol.GENERIC_V2, source_check=self.sources.source_check,
            tool_check=self.sources.tool_check, provider_check=self.dispatch.check,
            checkpoint_check=self.checkpoint_check, clock=lambda: self.now, jitter=lambda: 0)
        self.addAsyncCleanup(self.drain_gateway, gateway)
        return gateway

    async def drain_gateway(self, gateway):
        self.assertTrue(await gateway.drain(timeout=5))

    def register_step(self, request=None):
        return self.gateway.register_step(self.identity, "native-source-request", request or self.step_request,
            role="actor", expected_output_schema=role_output_schema("actor"), basis=self.basis,
            input_token_bound=self.prepared_context.measurement.input_tokens,
            counter_version=self.prepared_context.measurement.counter_version)

    def make_driver(self):
        graph = compile_workflow_root(self.saver, compile_model_call_graph(self),
                                     ("identity", "model_request"), ("model_step", "model_outcome"))
        driver = DurableGraphAdapter(graph, self.saver, self.identity)
        self.addAsyncCleanup(self.stop_driver, driver)
        return driver

    async def stop_driver(self, driver):
        self.assertTrue((await driver.stop_and_drain(timeout=5)).driver_stopped)

    async def checkpoint_check(self, identity, prepared):
        snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
        pending = [snapshot]
        while pending:
            current = pending.pop()
            if current.values.get("identity") == asdict(identity) and current.values.get("model_step") == asdict(prepared):
                return
            pending.extend(task.state for task in current.tasks if isinstance(task.state, StateSnapshot))
        raise AdmissionDenied("MODEL_CHECKPOINT_NOT_PREPARED")

    async def prepare_model_step(self, identity, request):
        self.assertEqual((identity, request.request_id, request.role),
                         (self.identity, self.prepared_step.request_id, "actor"))
        return self.prepared_step

    async def request_model_once(self, identity, step):
        return await self.gateway.request_once(identity, step)

    async def model_retry_ready(self, identity, step, outcome):
        return self.gateway.retry_ready(identity, step, outcome)

    def assert_unsent(self, *, steps=0):
        self.assertEqual((self.http_calls, self.secret_reads, self.http_transports), ([], [], []))
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM model_steps").fetchone()[0], steps)
        self.read_file.assert_not_called()

    async def test_registered_native_tool_survives_actual_sdk_and_role_preparation(self):
        await self.assert_native_tool_adoption()

    async def test_streaming_native_tool_uses_persisted_dispatch_and_terminal_evidence(self):
        self.streaming = True
        await self.assert_native_tool_adoption()

    async def assert_native_tool_adoption(self):
        provider, prepared, exposure, material = await self.prepare_request()
        self.prepared_step = self.register_step()
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.driver = self.make_driver()
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_CHECKPOINT_NOT_PREPARED"):
            await self.gateway.request_once(self.identity, self.prepared_step)
        self.assert_unsent(steps=1)
        position = await self.driver.start({"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "model_request": asdict(ModelRoleRequest(self.prepared_step.request_id, "actor", "native-sdk-test"))})
        position = await self.driver.advance(position)
        await self.checkpoint_check(self.identity, self.prepared_step)
        self.assert_unsent(steps=1)
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).driver_stopped)
        self.sources = GenericContextSourceService(self.db, self.store, self.store, catalog=self.native.metadata)
        self.gateway = self.make_gateway()
        self.driver = self.make_driver()
        self.assertEqual(await self.driver.inspect(), position)
        position = await self.driver.advance(position)
        outcome = await self.gateway.request_once(self.identity, self.prepared_step)
        self.assertEqual(outcome.kind, "accepted", outcome.error_code)
        with self.db.snapshot() as db:
            attempt = db.execute("SELECT * FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone()
            self.assertIsNotNone(attempt["local_retirement_ref"])
            request = loads(attempt["request"])
            result = loads(attempt["result"])
            accepted = db.execute("SELECT accepted_attempt_id FROM model_steps WHERE id=?",
                                  (self.prepared_step.model_step_id,)).fetchone()[0]
        self.assertEqual(accepted, outcome.attempt_id)
        self.assertEqual((result["status"], result["finish_reason"]), ("completed", "tool_calls"))
        self.assertEqual(len(self.http_calls), 1)
        self.assertEqual(self.secret_reads, [self.binding.credential_ref])
        self.assertEqual(len(self.http_calls[0].content), prepared.measurement.request_bytes)
        wire = loads(self.http_calls[0].content)
        projected = project_wire_request(provider.project_request(loads(prepared.input_bytes), artifacts={},
            max_output_tokens=100), streaming=self.streaming)
        self.assertEqual(wire, projected)
        history = wire["input"] if self.provider_id == "openai" else wire["messages"]
        self.assertIn("Inspect workspace", canonical_bytes(history).decode())

        entry = loads(exposure.snapshot.document_bytes)["entries"][0]
        schema = loads(material[entry["provider_schema_ref"]["artifact_id"]])
        self.assertEqual(wire["tools"], [schema])
        function = schema if self.provider_id == "openai" else schema["function"]
        self.assertEqual(function["name"], self.provider_name)
        definition = loads(material[self.tool["definition_ref"]["artifact_id"]])
        parameters = loads(material[definition["input_schema"]["document_ref"]["artifact_id"]])
        parameters.pop("$id")
        self.assertEqual(function["parameters"], parameters)
        self.assertEqual(parameters["properties"]["max_lines"]["maximum"], 2000)
        self.assertEqual(parameters["required"], ["path", "start_line", "max_lines"])
        self.assertIn("expected_sha256", parameters["properties"])
        self.assertFalse(parameters["additionalProperties"])

        response_bytes = await self.artifacts.read(result["response_ref"])
        role, expected_schema, source = self.gateway.decision_source(self.identity, outcome)
        candidate = prepare_generic_role_output(role=role, expected_schema=expected_schema,
            source=source, current_basis=self.basis, request=request, response_ref=result["response_ref"],
            response_bytes=response_bytes, known_evidence_ids=frozenset())
        output = decode_tool_candidate(candidate.content)["model_output"]
        self.assertEqual(output, loads(response_bytes))
        self.assertEqual(output["message"]["message"]["tool_calls"], [{
            "provider_call_id": self.provider_call_id, "provider_name": self.provider_name,
            "invocation": {"tool": self.tool, "arguments": self.arguments},
        }])
        for document in (request["step"], result, output, output["message"]["continuation_ref"]):
            self.assertEqual(document["tool_catalog"], self.catalog)
            self.assertEqual(document["tool_exposure_ref"], asdict(exposure.reference))
            self.assertEqual(document["tool_exposure_digest"], exposure.snapshot.sha256)
        self.assertEqual(candidate.response_sha256, sha256(response_bytes).hexdigest())
        continuation = loads(await self.artifacts.read(result["continuation_ref"]["artifact"]))
        self.assertEqual("transport" in continuation, self.streaming)
        if self.streaming:
            self.assertTrue(continuation["transport"]["terminal_seen"])
            self.assertFalse(continuation["transport"]["truncated"])
            self.assertIsNone(continuation["transport"]["error_code"])
            if self.provider_id == "deepseek":
                self.assertTrue(continuation["transport"]["done_seen"])
            self.assertTrue(await self.artifacts.read(continuation["transport"]["raw_ref"]))
        self.read_file.assert_not_called()
        await provider.aclose()
        self.assertEqual(self.gateway.budget(self.run["id"])["consumed"]["tokens"], 20)
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).driver_stopped)
        self.assertTrue(await self.gateway.drain(timeout=5))
        self.sources = GenericContextSourceService(self.db, self.store, self.store, catalog=self.native.metadata)
        self.gateway = self.make_gateway()
        self.driver = self.make_driver()
        self.assertEqual(await self.driver.inspect(), position)
        self.assertEqual(self.register_step(), self.prepared_step)
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared_step), outcome)
        self.assertEqual(self.gateway.decision_source(self.identity, outcome), (role, expected_schema, source))
        self.assertEqual((len(self.http_calls), len(self.secret_reads), len(self.http_transports)), (1, 1, 1))
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)

    async def test_changed_output_limit_and_timeout_reject_before_attempt_or_send(self):
        await self.prepare_request()
        for field, value in (("max_output_tokens", 101), ("timeout_seconds", 11)):
            changed = deepcopy(self.step_request)
            changed[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(AdmissionDenied, "MODEL_DISPATCH_SPEC_MISMATCH"):
                self.register_step(changed)
            self.assert_unsent()
        self.register_step()
        self.assert_unsent(steps=1)

    async def test_meter_and_dispatch_settings_must_match_before_context_registration(self):
        _, prepared, exposure, _ = await self.build_context()
        changes = [{"streaming": True}, {"max_output_tokens": 101}]
        if self.provider_id == "deepseek":
            changes.append({"model_binding": replace(self.model, thinking=False)})
        for change in changes:
            spec = self.dispatch_spec(exposure, **change)
            with self.subTest(setting=tuple(change)), self.assertRaisesRegex(
                    AdmissionDenied, "MODEL_DISPATCH_MEASUREMENT_MISMATCH"):
                self.sources.prepare_context(self.run["id"], prepared, dispatch=spec)
            self.assert_unsent()
            with self.db.snapshot() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM generic_context_assemblies").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM artifacts WHERE kind LIKE 'generic_context_%'").fetchone()[0], 0)

    async def test_native_exposure_is_limited_to_entry_roles_before_registration_or_dispatch(self):
        tools = ((self.provider_name, self.tool),)
        planner = self.sources.prepare_exposure(self.run["id"], model_profile=self.profile, role="planner", tools=tools)
        self.assertEqual(loads(planner.snapshot.document_bytes)["role"], "planner")
        for role in ("evaluator", "reporter", "compactor"):
            with self.subTest(role=role):
                with self.assertRaises(ContextError) as rejected:
                    self.sources.prepare_exposure(self.run["id"], model_profile=self.profile, role=role, tools=tools)
                self.assertEqual(rejected.exception.code, "CONTEXT_EXPOSURE_INVALID")
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM context_tool_exposures").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts").fetchone()[0], 0)
        self.assertFalse(self.http_calls)
        self.assertFalse(self.secret_reads)
        self.read_file.assert_not_called()


class OpenAIGenericSourceSDKTests(GenericSourceSDKChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


class DeepSeekGenericSourceSDKTests(GenericSourceSDKChecks, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


if __name__ == "__main__":
    unittest.main()
