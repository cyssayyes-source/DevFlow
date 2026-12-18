"""Opt-in bounded DeepSeek task over actual runtime services and native reads.

The isolated composition root and synthetic task are probe configuration. This
does not activate public scheduling, desktop control, machine acceptance or A6.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

import httpx

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.run_graph import compile_run_graph
from devflow.context.meter import ByteEstimatePolicy
from devflow.application.conversations.service import ConversationService
from devflow.infrastructure.sqlite.repositories.conversations import SqliteConversationStore
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.finalization import RunFinalizer
from devflow.runtime.health import HealthGate
from devflow.runtime.human import HumanWaitService
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, GenericModelDispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.artifacts import ArtifactRef
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.runtime.role_candidates import RoleCandidateService
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tool_cycle import ToolCallVerifier, ToolCycleService
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes
from devflow.application.workspaces.registration import WorkspaceRegistrationService
from devflow.infrastructure.sqlite.repositories.workspace_registration import SqliteWorkspaceRegistrationStore
from devflow.workspaces.models import WorkspaceRoot
from tests.models.live_probe import read_probe_secret


class ProbeRuntime:
    def __init__(self, directory, *, model_id, secret, report, http_transport_factory):
        self.directory, self.report = directory, report
        self._secret, self._http_factory = secret, http_transport_factory
        self.data, self.workspace = directory / "data", directory / "workspace"
        self.data.mkdir()
        self.workspace.mkdir()
        (self.data / "artifacts").mkdir()
        self.marker = "DEVFLOW_" + uuid4().hex
        (self.workspace / "marker.txt").write_bytes((self.marker + "\n").encode())
        self.profile = {"provider_id": "deepseek", "model_id": model_id,
            "api_profile": "deepseek.chat-completions.v1", "config_version": 1,
            "adapter_version": "runtime-probe-v1", "capability_version": "native-read-v1"}
        self.binding = ProviderBinding("probe_provider", 1, "deepseek", self.profile["api_profile"],
                                       "https://api.deepseek.com", "probe_credential")
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile, thinking=False)
        self.drivers, self.serial = [], 0

    def configure(self, lease):
        now = datetime.now(timezone.utc).isoformat()
        self.db = SqliteDatabase(self.data / "business.sqlite3")
        self.db.initialize()
        self.registry = SqliteArtifactRegistry(self.db)
        self.store = LocalArtifactStore(self.data / "artifacts", self.registry,
            catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        native = NativeReadCatalog(self.db, self.store)
        installed = native.install(created_at=now)
        with self.db.transaction() as tx:
            for tool in installed.tools.values():
                native.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=installed.snapshot["manifest_ref"], occurred_at=now)
            tx.commit()
        configurations = SqliteProviderConfigurations(self.db)
        configurations.register(self.binding, expected_version=None)
        self.credentials_resolver = PersistentCredentialResolver(configurations, secret_reader=lambda _: self._secret)
        def observe(path):
            return WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspaces = WorkspaceRegistrationService(
            SqliteWorkspaceRegistrationStore(self.db), observe_root=observe,
        )
        workspace = workspaces.create(name="Runtime probe", root=str(self.workspace))
        conversations = ConversationService(SqliteConversationStore(self.db))
        session = conversations.create_session(workspace_id=workspace["id"], title="Read marker")
        service = RunService(self.db, native.metadata, observe_root=observe)
        creation = {"text": (
            "Read marker.txt in this workspace using the available native read tool. "
            "Return the exact marker in the final report. Do not guess its contents. "
            "A single plan step is sufficient. Do not modify files or run commands."
        ), "execution_mode": "controlled_local",
            "model": {key: self.profile[key] for key in ("provider_id", "model_id", "api_profile")},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 1, "max_total_tokens": 2000000,
                "max_output_tokens_per_attempt": 2048, "max_active_seconds": 600,
                "deadline_seconds": 900, "max_graph_steps": 80}}
        prepared = service.prepare(session["id"], creation, binding=self.binding, catalog=installed.snapshot,
            graph_version="b-runtime-probe-v2", state_schema_version=3, capabilities=frozenset({"workspace_read"}))
        self.run = service.create(session["id"], creation, idempotency_key="probe", prepared=prepared)
        health = HealthGate()
        if not health.finish_reconcile(0):
            raise RuntimeError("Fresh probe directory was not reconciled")
        self.scheduler = RunScheduler(self.db, health, lease, worker_id="probe_worker")
        self.identity = self.scheduler.schedule(self.run["id"])
        self.sources = AgentSourceService(self.scheduler, self.store,
            skill_sources=skill_registry(self.scheduler.database), catalog=native.metadata)
        roles = RoleCandidateService(self.scheduler, self.store, context=self.sources.role_context,
            source_check=self.sources.source_check, question_source_check=self.sources.question_source_check)
        verifier = ToolCallVerifier(roles, self.sources.source_check)
        self.tool_gateway = ReadOnlyToolGateway(self.scheduler, service, native.metadata, self.store,
            bindings=installed.bindings, call_check=verifier)
        self.human = HumanWaitService(self.scheduler, self.store, question_source_check=roles.question_check)
        self.projection_policy = ApprovalRedactionPolicy("runtime-probe-v1", 1, known_secrets=(self._secret,))
        tools = ToolCycleService(self.scheduler, roles, self.tool_gateway, self.human, self.store,
            verifier=verifier, display=ApprovalDisplayService(self.db, self.store, self.store, policy=self.projection_policy))
        dispatch = GenericModelDispatch(self.sources, artifacts_factory=self.artifacts,
            credentials_factory=self.credentials, http_transport_factory=self.transport)
        self.gateway = ModelGateway(self.db, self.scheduler, self.store, dispatch.factory,
            protocol=ModelProtocol.GENERIC_V2, source_check=self.sources.source_check,
            tool_check=self.sources.tool_check, provider_check=dispatch.check, checkpoint_check=self.checkpoint)
        self.runtime = AgentRuntimeService(self.scheduler, self.store, sources=self.sources, gateway=self.gateway, tools=tools)
        capacity = CapacityPolicy(150000, 145000, 2048, 1024)
        policy = ByteEstimatePolicy(sha256(canonical_bytes(self.profile)).hexdigest(), "probe-byte-v1", 1, 1024, 32, 64)
        specs = []
        for role in ("planner", "actor", "evaluator", "reporter"):
            publication = self.sources.prepare_exposure(self.identity.run_id, model_profile=self.profile, role=role,
                tools=(("read_marker_file", installed.tools["read_file"]),) if role == "actor" else ())
            with self.db.transaction() as tx:
                exposure = self.sources.register_exposure(tx, self.identity, publication,
                    server_now=datetime.now(timezone.utc))
                tx.commit()
            specs.append(FrozenModelDispatchSpec.create(run_id=self.identity.run_id,
                provider_binding=self.binding, model_binding=self.model, role=role, tool_catalog=installed.snapshot,
                tool_exposure_ref=asdict(exposure.reference), max_output_tokens=2048, timeout_seconds=60,
                streaming=False, capacity=capacity, estimate_policy=policy))
        self.runtime.configure(self.identity, requirements=PlanRequirements(frozenset({"read_marker"}),
            (AcceptanceCriterion("marker_observed", "semantic", "original_request"),),
            frozenset(), frozenset({"workspace_read"}), 3),
            loop_policy=LoopPolicy("probe-loop-v1", 1, 24, 5, 2, 2, 2, 2, 2), dispatches=tuple(specs))
        self.report.update(run_id=self.identity.run_id, graph_version=self.identity.graph_version)

    async def register_artifact(self, record):
        with self.db.transaction() as tx:
            self.registry.register(tx, record, kind="model", created_at=datetime.now(timezone.utc).isoformat())
            tx.commit()

    def artifacts(self, spec):
        return RunModelArtifacts(spec.document()["run_id"], reader=self.store, writer=self.store, register=self.register_artifact)

    def credentials(self, spec):
        return BoundModelCredentials(self.binding, ModelBinding(**spec.document()["model_binding"]), self.credentials_resolver)

    def transport(self, spec):
        probe = self
        inner = httpx.AsyncHTTPTransport(retries=0) if self._http_factory is None else self._http_factory(spec)

        class RecordedTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                body = await request.aread()
                probe.report["physical_requests"].append({"role": spec.document()["role"],
                    "request_bytes": len(body), "request_sha256": sha256(body).hexdigest()})
                return await inner.handle_async_request(request)

            async def aclose(self):
                await inner.aclose()

        return RecordedTransport()

    async def checkpoint(self, identity, step):
        await self.driver.verify_prepared_step(identity, step)

    def driver_factory(self, identity):
        self.driver = DurableGraphAdapter(compile_run_graph(self.runtime, self.saver, max_tool_calls=4), self.saver, identity)
        self.drivers.append(self.driver)
        return self.driver

    def segment(self):
        self.serial += 1
        return "probe_segment_" + str(self.serial)

    async def execute(self):
        async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
            self.saver = saver
            coordinator = GraphCoordinator(self.scheduler, self.driver_factory, human=self.human, inputs=self.runtime.inputs)
            try:
                with self.db.snapshot() as db:
                    trigger = db.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (self.identity.run_id,)).fetchone()[0]
                position = await coordinator.start(self.identity, self.segment(), {"identity": asdict(self.identity),
                    "trigger_ref": trigger, "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
                for _ in range(70):
                    if position.kind == "completion_candidate":
                        break
                    state = (await self.driver.graph.aget_state(self.driver.config)).values
                    if position.waits or position.next_nodes == ("control_boundary",):
                        self.report.update(failure="CONTROL_REQUIRED", control_reason=state.get("control_reason"))
                        return
                    self.last_segment = self.segment()
                    position = await coordinator.advance(position, self.last_segment)
                else:
                    self.report["failure"] = "SEGMENT_LIMIT"
                    return
                values = (await self.driver.graph.aget_state(self.driver.config)).values
                finalizer = RunFinalizer(self.scheduler, self.runtime.ledger, self.store,
                    verify_completion=self.driver.verify_completion_candidate, projection_policy=self.projection_policy)
                outcome = await finalizer.complete(self.identity, segment_id=self.last_segment, candidate_id=values["completion"])
                with self.db.snapshot() as db:
                    message = db.execute("SELECT content_ref FROM messages WHERE id=?", (outcome["result_message_id"],)).fetchone()
                    calls = db.execute("SELECT request,result,status,adopted FROM tool_calls WHERE run_id=?", (self.identity.run_id,)).fetchall()
                content = self.store.read_projection(message[0], run_id=self.identity.run_id).decode()
                observed = False
                for call in calls:
                    request, result = loads(call["request"]), loads(call["result"]) if call["result"] else {}
                    if (call["status"] == "succeeded" and call["adopted"] == 1
                            and request["operation"] == "read_file"
                            and request["arguments"]["path"] == "marker.txt" and result.get("kind") == "completed"):
                        data = loads(self.store.read_internal(ArtifactRef(**result["data_ref"]), run_id=self.identity.run_id))
                        observed |= self.marker in data["data"]["lines"]
                self.report.update(outcome=outcome, marker_in_result=self.marker in content,
                    marker_observed=observed, final_result=content,
                    status="passed" if self.marker in content and observed else "failed")
                if self.report["status"] != "passed":
                    self.report["failure"] = "INDEPENDENT_MARKER_CHECK_FAILED"
            finally:
                self.report["graph_drained"] = await coordinator.drain_cleanup()
                for driver in self.drivers:
                    drain = await driver.stop_and_drain(timeout=10)
                    self.report["graph_drained"] &= drain.driver_stopped and drain.writers_stopped and drain.write_failures == 0

    def facts(self):
        with self.db.snapshot() as db:
            self.report["attempts"] = [{**dict(row), "usage": loads(row["usage"]) if row["usage"] else None}
                for row in db.execute("SELECT id,model_step_id,status,charged_tokens,measurement_quality,usage,error_code,"
                    "local_retirement_ref FROM model_attempts WHERE run_id=? ORDER BY rowid", (self.identity.run_id,))]
            self.report["run_status"] = db.execute("SELECT status FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()[0]
            self.report["claim_retained"] = db.execute("SELECT 1 FROM workspace_claims WHERE run_id=?", (self.identity.run_id,)).fetchone() is not None
            self.report["tool_calls"] = [dict(row) for row in db.execute("SELECT id,status,adopted FROM tool_calls WHERE run_id=?", (self.identity.run_id,))]


async def run_probe(args, *, http_transport_factory=None):
    if os.name != "nt":
        raise ValueError("Actual Windows workspace support is required")
    secret = read_probe_secret(args.credential_file, "deepseek")
    directory = Path(tempfile.mkdtemp(prefix="devflow-b-runtime-probe-"))
    report = {"scope": "isolated_runtime_read_task", "provider": "deepseek", "model": args.model,
        "started_at": datetime.now(timezone.utc).isoformat(), "directory": str(directory),
        "status": "failed", "physical_requests": [], "monetary_cost": "unknown"}
    probe = ProbeRuntime(directory, model_id=args.model, secret=secret, report=report,
                         http_transport_factory=http_transport_factory)
    with DataDirectoryLease(probe.data) as lease:
        try:
            probe.configure(lease)
            await probe.execute()
        except Exception as error:
            report["failure"] = type(error).__name__
            code = getattr(error, "code", None)
            if isinstance(code, str) and code.isascii() and len(code) <= 128:
                report["error_code"] = code
        finally:
            if hasattr(probe, "gateway"):
                report["models_drained"] = await probe.gateway.drain(timeout=10)
            if hasattr(probe, "tool_gateway"):
                report["tools_drained"] = await probe.tool_gateway.drain()
            if hasattr(probe, "identity"):
                probe.facts()
    if any(report.get(name) is not True for name in ("models_drained", "graph_drained", "tools_drained")):
        report.update(status="failed", failure=report.get("failure", "DRAIN_UNVERIFIED"))
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    (directory / "report.json").write_bytes(canonical_bytes(report))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--credential-file", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if not args.live:
        parser.error("--live explicitly enables paid requests")
    report = asyncio.run(run_probe(args))
    print(json.dumps(report, ensure_ascii=True, indent=2))
    raise SystemExit(0 if report["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
