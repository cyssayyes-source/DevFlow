"""Trusted role preparation and explicit composition over the business services."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import sqlite3
from typing import Any, Literal, Mapping, cast

from contracts.logical_run_v1 import CONTRACT_VERSION as LOGICAL_RUN_CONTRACT
from contracts.validation import loads, validate
from devflow.agent.documents.agent import decode_agent_document, encode_agent_document
from devflow.agent.decisions import (
    AcceptStep, DecisionBasis, FinalReport, LoopPolicy,
    LoopState, LoopUpdate, PlanDocument, PlanProposal, PlanRequirements,
    QuestionProposal, ReplanDecision, ReplanRequest, RoleDecision,
)
from devflow.agent.documents.graph import decode_graph_document
from devflow.agent.role_instructions import role_instruction
from devflow.agent.role_output import question_comparison_digest
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.context.documents_v2 import decode_context_document
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.agent_ledger import AgentLedger
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.compaction_fallback_records import load_original_fallback
from devflow.runtime.inputs import InputService
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, measure_dispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.runtime.model_retry import ModelRetryService
from devflow.runtime.replay_sources import AcquiredReplay
from devflow.runtime.replay_catalog import replay_candidates
from devflow.runtime.compaction_reuse import find_segments, segment_unit
from devflow.runtime.role_selection import RoleSelection, plan_selection
from devflow.application.runs.history import ACTIVE_SELECTION
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import (
    AcceptanceEvidence, ModelOutcome, ModelRoleRequest, ObservationProgress,
    PlanSnapshot, PreparedModelStep, ToolCallState, ToolGroup, ToolObservation,
    WaitConsumption, WaitEntry, WaitRequest, WaitRoute,
)
from devflow.application.common.artifacts import ArtifactRef, ArtifactRegistrar
from devflow.context.ports import CapacityPolicy, InputMeasurement, PreparedContext, Role, ToolExposureSnapshot
from devflow.agent.state.ports import GraphIdentity, GraphPosition, WaitBinding
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.agent.state.compaction_link import PreparedCompactionLink
from devflow.agent.state.compaction_fallback import PreparedCompactionFallback
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.runs import RunCreationError, RunService
from devflow.infrastructure.sqlite.repositories import agent_roles, context_v2, graph_segments, model_steps
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.runtime.sources import AcquiredSource
from devflow.runtime.tool_cycle import ToolCycleService
from devflow.tools.validation import canonical_bytes
from devflow.context.meter import ByteEstimatePolicy
from devflow.skills.context import catalog_unit
from devflow.skills.run_catalog import RunSkillCatalog


_ROLES: tuple[Role, ...] = ("planner", "actor", "evaluator", "reporter")
_REFRESH_CODES = frozenset({"AGENT_CONTEXT_REQUIRED", "CONTEXT_SOURCE_INVALIDATED",
    "CONTEXT_SOURCE_CHANGED", "CONTEXT_SOURCE_EXPIRED", "CONTEXT_BASIS_SUPERSEDED",
    "CONTEXT_SUPERSEDED", "AGENT_CONTEXT_SUPERSEDED"})


class _Meter:
    # measure_dispatch is restricted to the built-in generic and attempt
    # providers, all with independent history items and a fixed byte policy.
    supports_monotone_trimming = True

    def __init__(self, spec: FrozenModelDispatchSpec, material: Mapping[str, bytes],
                 replay: Mapping[str, bytes]) -> None:
        self.spec, self.material, self.replay = spec, material, replay

    def measure(self, bundle: Mapping[str, Any], exposure: ToolExposureSnapshot) -> InputMeasurement:
        return measure_dispatch(self.spec, dict(bundle), self.material, replay_artifacts=self.replay)


class AgentRuntimeService:
    """One serial RunGraph uses one exact family of runtime services.

    Graph scheduling and terminal safety remain outside this facade. The model
    Gateway's checkpoint verifier must be supplied by the actual graph owner.
    """

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 sources: AgentSourceService, gateway: ModelGateway, tools: ToolCycleService,
                 inputs: InputService | None = None,
                 retry_checkpoint_check: Callable[[GraphIdentity, PreparedModelStep, ModelOutcome], Awaitable[GraphPosition]] | None = None,
                 compaction_retry_check: Callable[[GraphIdentity, CompactionRequest, PreparedModelStep, ModelOutcome], Awaitable[GraphPosition]] | None = None,
                 successor_retry_check: Callable[[GraphIdentity, PreparedCompactionLink, ModelOutcome], Awaitable[GraphPosition]] | None = None,
                 fallback_retry_check: Callable[[GraphIdentity, PreparedCompactionFallback, ModelOutcome], Awaitable[GraphPosition]] | None = None) -> None:
        roles = tools.roles
        if (sources.scheduler is not scheduler or sources.store is not store
                or gateway.scheduler is not scheduler
                or gateway.protocol not in (ModelProtocol.GENERIC_V2, ModelProtocol.ATTEMPT_V1)
                or gateway.source_check != sources.source_check or gateway.tool_check != sources.tool_check
                or tools.scheduler is not scheduler or tools.store is not store
                or roles.context != sources.role_context or roles.source_check != sources.source_check
                or roles.question_source_check != sources.question_source_check
                or tools.verifier.source_check != sources.source_check
                or tools.human.question_source_check != roles.question_check
                or inputs is not None and (inputs.scheduler is not scheduler or inputs.store is not store
                                           or inputs.human is not tools.human)):
            raise ValueError("Agent runtime requires the actual shared source, model and tool services")
        self.scheduler, self.database, self.store = scheduler, scheduler.database, store
        self.sources, self.gateway, self.tools, self.roles = sources, gateway, tools, roles
        self.model_retries = ModelRetryService(gateway, sources, checkpoint_check=retry_checkpoint_check,
            compaction_checkpoint_check=compaction_retry_check, successor_checkpoint_check=successor_retry_check,
            fallback_checkpoint_check=fallback_retry_check)
        self.registry = cast(ArtifactRegistrar, store.registry)
        self.inputs = inputs if inputs is not None else InputService(scheduler, store, tools.human)
        self.ledger = AgentLedger(scheduler, store, current_basis=sources.latest_basis,
            source_check=sources.ledger_source_check, decision_check=roles.decision_check,
            acceptance_check=sources.acceptance_check, tool_progress_check=tools.progress_check,
            tool_progress_prepare=tools.progress_prepare,
            question_comparison_check=self._question_comparison_tx)

    def configure(self, identity: GraphIdentity, *, requirements: PlanRequirements,
                  loop_policy: LoopPolicy | None, dispatches: tuple[FrozenModelDispatchSpec, ...]) -> None:
        with self._configuration_operation():
            self._configure(identity, requirements=requirements, loop_policy=loop_policy, dispatches=dispatches)

    @contextmanager
    def _configuration_operation(self) -> Iterator[None]:
        with self.scheduler.health.lifecycle.operation():
            try:
                self.scheduler.require_ready()
                yield
            except (IdempotencyConflict, RunCreationError):
                raise
            except (sqlite3.DatabaseError, StorageError, ArtifactError):
                self.scheduler.health.storage_fault("AGENT_CONFIGURATION_STORAGE_FAILED")
                raise

    def _configure(self, identity: GraphIdentity, *, requirements: PlanRequirements,
                   loop_policy: LoopPolicy | None, dispatches: tuple[FrozenModelDispatchSpec, ...]) -> None:
        specs = {cast(Role, item.document()["role"]): item for item in dispatches}
        if len(dispatches) != 4 or set(specs) != set(_ROLES):
            raise AdmissionDenied("AGENT_ROLE_CONFIGURATION_REQUIRED")
        with self.database.transaction() as tx:
            self.ledger.require_ledger_run(tx, identity)
            self._profile_configuration(tx, identity, requirements, loop_policy, specs)
        self.ledger.configure(identity, requirements, loop_policy)
        with self.database.snapshot() as connection:
            existing = agent_roles.configured_roles(connection, identity.run_id)
        publications = {role: self.store.publish_raw(identity.run_id, role_instruction(role).content)
                        for role in _ROLES if role not in existing}
        with self.database.transaction() as tx:
            self.ledger.require_ledger_run(tx, identity)
            self.scheduler.require_ready()
            self.scheduler.admit(tx, identity)
            run = self.sources.require_source_run(tx, identity.run_id)
            self._profile_configuration(tx, identity, requirements, loop_policy, specs)
            now = utc_timestamp(self.scheduler.clock())
            for role in _ROLES:
                spec, instruction = specs[role], role_instruction(role)
                self.sources._dispatch_facts(tx, run, spec)
                exposure = self.sources._exposure(tx, run, spec.document()["tool_exposure_ref"])
                if exposure["role"] != role or role not in {"planner", "actor"} and exposure["entries"]:
                    raise AdmissionDenied("AGENT_ROLE_TOOL_EXPOSURE")
                values = (spec.content.decode(), spec.sha256, instruction.sha256, instruction.version, instruction.expected_schema)
                prior = agent_roles.configuration(tx, identity.run_id, role)
                if prior is not None:
                    if (prior["dispatch_spec"], prior["dispatch_hash"], prior["instruction_hash"],
                            prior["instruction_version"], prior["expected_output_schema"]) != values:
                        raise IdempotencyConflict("Run role configuration is already fixed")
                    self._settings(tx, identity, role)
                    continue
                publication = publications[role]
                self.registry.register(tx, publication, kind="context_instruction", created_at=now)
                agent_roles.configure(tx, identity.run_id, role, values, publication.reference.artifact_id, now)
            self.scheduler.require_ready()
            tx.commit()

    def _profile_configuration(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                               requirements: PlanRequirements, policy: LoopPolicy | None,
                               specs: Mapping[Role, FrozenModelDispatchSpec]) -> None:
        from devflow.application.runs.profiles import FrozenRunProfile

        run = self.sources.require_source_run(tx, identity.run_id)
        config = loads(run["config_snapshot"])
        if "runtime_profile" not in config:
            if policy is None:
                raise AdmissionDenied("RUN_PROFILE_REQUIRED")
            return
        profile = FrozenRunProfile(canonical_bytes(config["runtime_profile"]))
        value = profile.document()
        profile.require_current_instructions()
        logical = value["version"] in {2, 3}
        profile.check_request(config | ({"contract_version": LOGICAL_RUN_CONTRACT} if logical else {}))
        if logical:
            limits = read_run_limits(tx, identity.run_id)
            if policy is not None or limits.mode != "loop_only.v1" or self.gateway.protocol != ModelProtocol.ATTEMPT_V1:
                raise AdmissionDenied("AGENT_RUN_PROFILE_MISMATCH")
        elif (self.gateway.protocol != ModelProtocol.GENERIC_V2 or policy is None
              or loads(encode_agent_document(policy)) != value["loop_policy"]):
            raise AdmissionDenied("AGENT_RUN_PROFILE_MISMATCH")
        if (profile.sha256 != config.get("runtime_profile_hash")
                or value["provider_binding"] != config["provider_binding"]
                or value["tool_catalog"] != config["catalog"]
                or value["capabilities"] != config["capabilities"]
                or identity.graph_version != value["graph_version"]
                or identity.state_schema_version != value["state_schema_version"]
                or loads(encode_agent_document(requirements)) != value["requirements"]):
            raise AdmissionDenied("AGENT_RUN_PROFILE_MISMATCH")
        for role, spec in specs.items():
            self.sources._dispatch_facts(tx, run, spec)
            document = spec.document()
            if any(document[key] != value[key] for key in (
                    "provider_binding", "model_binding", "tool_catalog", "max_output_tokens",
                    "timeout_seconds", "streaming", "capacity", "estimate_policy")):
                raise AdmissionDenied("AGENT_RUN_PROFILE_MISMATCH")
            exposure = self.sources._exposure(tx, run, document["tool_exposure_ref"])
            actual = [{"provider_name": item["provider_name"], "tool": item["tool"]}
                      for item in exposure["entries"]]
            if exposure["role"] != role or actual != (value["actor_tools"] if role in {"planner", "actor"} else []):
                raise AdmissionDenied("AGENT_RUN_PROFILE_MISMATCH")

    def configure_from_run(self, identity: GraphIdentity, runs: RunService) -> None:
        """Rebuild only the original queued configuration, before any graph write."""
        if runs.database is not self.database or runs.health is not self.scheduler.health:
            raise ValueError("Profile configuration requires the original stores and health gate")
        with self._configuration_operation():
            self._configure_from_run(identity, runs)

    def _configure_from_run(self, identity: GraphIdentity, runs: RunService) -> None:
        profile = runs.runtime_profile(identity.run_id)
        profile.require_current_instructions()
        value = profile.document()
        if (identity.graph_version, identity.state_schema_version) != (value["graph_version"], value["state_schema_version"]):
            raise AdmissionDenied("AGENT_RUN_PROFILE_MISMATCH")
        expected_protocol = ModelProtocol.ATTEMPT_V1 if value["version"] in {2, 3} else ModelProtocol.GENERIC_V2
        if self.gateway.protocol != expected_protocol:
            raise AdmissionDenied("AGENT_RUN_PROFILE_MISMATCH")
        model = ModelBinding(**value["model_binding"])
        with self.database.transaction() as tx:
            self.ledger.require_ledger_run(tx, identity)
            self.scheduler.require_ready()
            self.scheduler.admit(tx, identity)
            existing = {row["role"]: FrozenModelDispatchSpec(row["dispatch_spec"].encode())
                for row in agent_roles.dispatches(tx, identity.run_id)}
            if existing and set(existing) != set(_ROLES):
                raise AdmissionDenied("AGENT_ROLE_CONFIGURATION_REQUIRED")
            if not existing and graph_segments.latest_segment_id(tx, identity.run_id) is not None:
                raise AdmissionDenied("AGENT_CONFIGURATION_TOO_LATE")
            # A failed configuration attempt may already have registered exposures.
            # Reuse their original references instead of minting new dispatch specs.
            exposures = agent_roles.exposures(tx, identity.run_id) if not existing else []
        specs: list[FrozenModelDispatchSpec] = []
        for role in _ROLES:
            if existing:
                specs.append(existing[role])
                continue
            expected = value["actor_tools"] if role in {"planner", "actor"} else []
            reference = None
            for row in exposures:
                exposure = loads(row["exposure"])
                if (loads(row["profile"]) == model.profile and exposure["role"] == role
                        and [{"provider_name": entry["provider_name"], "tool": entry["tool"]}
                             for entry in exposure["entries"]] == expected):
                    with self.database.transaction() as tx:
                        run = self.sources.require_source_run(tx, identity.run_id)
                        reference = asdict(self.sources._reference(tx, row["exposure_id"], identity.run_id, "restricted_raw"))
                        self.sources._exposure(tx, run, reference)
                    break
            if reference is None:
                publication = self.sources.prepare_exposure(identity.run_id, model_profile=model.profile, role=role,
                    tools=tuple((item["provider_name"], item["tool"]) for item in expected))
                with self.database.transaction() as tx:
                    self.scheduler.require_ready()
                    self.scheduler.admit(tx, identity)
                    registered = self.sources.register_exposure(tx, identity, publication, server_now=self.scheduler.clock())
                    self.scheduler.require_ready()
                    tx.commit()
                    reference = asdict(registered.reference)
            specs.append(FrozenModelDispatchSpec.create(run_id=identity.run_id,
                provider_binding=ProviderBinding(**value["provider_binding"]), model_binding=model, role=role,
                tool_catalog=value["tool_catalog"], tool_exposure_ref=reference,
                max_output_tokens=value["max_output_tokens"], timeout_seconds=value["timeout_seconds"],
                streaming=value["streaming"], capacity=CapacityPolicy(**value["capacity"]),
                estimate_policy=ByteEstimatePolicy(**value["estimate_policy"])))
        requirements = cast(PlanRequirements, decode_agent_document(canonical_bytes(value["requirements"]), expected_type=PlanRequirements))
        policy = (None if value["version"] in {2, 3} else
                  cast(LoopPolicy, decode_agent_document(canonical_bytes(value["loop_policy"]), expected_type=LoopPolicy)))
        self._configure(identity, requirements=requirements, loop_policy=policy, dispatches=tuple(specs))

    def _settings(self, tx: SqliteUnitOfWork, identity: GraphIdentity, role: Role) -> tuple[FrozenModelDispatchSpec, ArtifactRef]:
        self.ledger.require_ledger_run(tx, identity)
        row = agent_roles.configuration(tx, identity.run_id, role)
        if row is None:
            raise AdmissionDenied("AGENT_ROLE_CONFIGURATION_REQUIRED")
        spec = FrozenModelDispatchSpec(row["dispatch_spec"].encode())
        instruction = role_instruction(role)
        if (spec.sha256, instruction.sha256, instruction.version, instruction.expected_schema) != (
                row["dispatch_hash"], row["instruction_hash"], row["instruction_version"], row["expected_output_schema"]):
            raise AdmissionDenied("AGENT_ROLE_CONFIGURATION_CHANGED")
        reference = self.sources._reference(tx, row["instruction_ref"], identity.run_id, "restricted_raw")
        if reference.sha256 != instruction.sha256:
            raise AdmissionDenied("AGENT_ROLE_INSTRUCTION_MISMATCH")
        return spec, reference

    def _origin(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> str:
        rows = agent_roles.reserved(tx, identity.run_id, identity.execution_epoch, self.scheduler.worker_id)
        if len(rows) != 1 or rows[0]["operation"] != "advance":
            raise AdmissionDenied("AGENT_ROLE_GRAPH_ORIGIN_REQUIRED")
        request = loads(rows[0]["request"])
        position = decode_graph_document(canonical_bytes(request["expected"]), expected_type=GraphPosition)
        if (position.identity != identity or position.next_nodes != ("prepare_role",)
                or position.kind != "boundary" or position.waits):
            raise AdmissionDenied("AGENT_ROLE_GRAPH_ORIGIN_REQUIRED")
        return canonical_bytes(request["expected"]).decode()

    def _purpose(self, tx: SqliteUnitOfWork, identity: GraphIdentity, trigger_ref: str) -> None:
        if not agent_roles.has_purpose(tx, identity.run_id, trigger_ref):
            raise AdmissionDenied("AGENT_ROLE_PURPOSE_REQUIRED")

    async def prepare_role_request(self, identity: GraphIdentity, role: Role,
                                   trigger_ref: str, step_id: str | None) -> ModelRoleRequest:
        if role not in _ROLES:
            raise AdmissionDenied("AGENT_ROLE_UNAVAILABLE")
        validate("common.schema.json", trigger_ref, "Id", version=2)
        if step_id is not None:
            validate("common.schema.json", step_id, "Id", version=2)
        with self.database.transaction() as tx:
            self._settings(tx, identity, role)
            origin = self._origin(tx, identity)
            prior = agent_roles.by_origin(tx, identity.run_id, origin)
            if prior is not None:
                if (prior["role"], prior["purpose_ref"], prior["plan_step_id"], prior["identity"]) != (
                        role, trigger_ref, step_id, canonical_bytes(asdict(identity)).decode()):
                    raise IdempotencyConflict("Original graph position already has a different role request")
                return ModelRoleRequest(prior["id"], role, trigger_ref)
            self._purpose(tx, identity, trigger_ref)
            run = self.sources.require_source_run(tx, identity.run_id)
            document = {"identity": asdict(identity), "origin": loads(origin), "role": role,
                "purpose_ref": trigger_ref, "step_id": step_id,
                "based_input_seq": run["applied_input_seq"], "context_revision": run["context_revision"]}
            request_id = "role_" + sha256(canonical_bytes(document)).hexdigest()
            self.scheduler.require_ready()
            self.scheduler.admit(tx, identity)
            self.sources._state(tx, identity, request_id, role, step_id, self.scheduler.clock())
            agent_roles.insert_request(
                tx, request_id, identity.run_id, role, canonical_bytes(asdict(identity)).decode(), origin,
                trigger_ref, step_id, document["based_input_seq"], document["context_revision"], utc_timestamp(self.scheduler.clock()),
            )
            tx.commit()
            return ModelRoleRequest(request_id, role, trigger_ref)

    def require_role_request(
        self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest,
    ) -> sqlite3.Row:
        """Verify the ledger owner and the persisted role request before using its evidence."""
        self.ledger.require_ledger_run(tx, identity)
        row = agent_roles.role_request(tx, identity.run_id, request.request_id)
        if row is None or (row["role"], row["purpose_ref"], row["identity"]) != (
                request.role, request.purpose_ref, canonical_bytes(asdict(identity)).decode()):
            raise AdmissionDenied("AGENT_ROLE_REQUEST_MISMATCH")
        return row

    def _read_step(self, tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest,
                   spec: FrozenModelDispatchSpec) -> PreparedModelStep | None:
        row = agent_roles.model_request(tx, identity.run_id, request.request_id)
        if row is None:
            return None
        if row["id"] != request.request_id or row["role"] != request.role:
            raise AdmissionDenied("AGENT_ROLE_MODEL_MISMATCH")
        spec.check_step(loads(row["request"]))
        return self.gateway.prepared(row)

    def _acquired(self, identity: GraphIdentity, request: sqlite3.Row, instruction: ArtifactRef,
                  now: datetime, *, capacity: CapacityPolicy, tokens_per_byte: int,
                  preparation_check: Callable[[SqliteUnitOfWork, GraphIdentity], None] | None = None,
                  ) -> tuple[tuple[AcquiredSource, ...], RoleSelection | None]:
        with self.database.transaction() as tx:
            run = self.sources.require_source_run(tx, identity.run_id)
            if (run["received_input_seq"], run["applied_input_seq"], run["context_revision"]) != (
                    request["based_input_seq"], request["based_input_seq"], request["context_revision"]):
                raise AdmissionDenied("AGENT_CONTEXT_SUPERSEDED")
            trigger = agent_roles.trigger(tx, identity.run_id)
            inputs = agent_roles.applied_inputs(tx, identity.run_id, request["based_input_seq"])
            policy = loads(run["config_snapshot"]).get("context_selection")
            history = (agent_roles.history_catalog(tx, identity.run_id, run["session_id"])
                       if policy else agent_roles.history(tx, identity.run_id))
            if policy:
                self.ledger.require_ledger_run(tx, identity)
                catalog = replay_candidates(tx, identity, request["purpose_ref"])
                segments = find_segments(tx, run, history) if policy == ACTIVE_SELECTION else ()
                frozen = self.sources._history_selection(tx, identity.run_id)
                if len(frozen.entries) != len(history) or frozen.include_applied != (policy == ACTIVE_SELECTION):
                    raise AdmissionDenied("CONTEXT_HISTORY_SELECTION_CHANGED")
        if trigger is None or 3 + len(inputs) + (0 if policy else len(history)) > 128:
            raise AdmissionDenied("AGENT_CONTEXT_SOURCE_LIMIT")
        instruction_source = self.sources.acquire(identity.run_id, instruction.artifact_id, kind="artifact", server_now=now)
        current = [self.sources.acquire(identity.run_id, trigger[0], kind="trigger", server_now=now)]
        current.extend(self.sources.acquire(identity.run_id, row[0], kind="input", server_now=now) for row in inputs)
        current.append(self.sources.prepare_role_state(identity, request["id"], role=request["role"],
            step_id=request["plan_step_id"], preparation_check=preparation_check))
        selection = None
        if policy:
            selection = plan_selection(policy, history, catalog, (instruction_source, *current), capacity, tokens_per_byte, segments)
            admitted = {sid for group in selection.admitted("history") for sid in group.source_ids}
            history = [row for row in history if row["source_message_id"] in admitted]
        prior = self.sources.acquire_many(identity.run_id, tuple((row["source_message_id"],
            "historical_user" if row["role"] == "user" else "formal_result") for row in history), server_now=now)
        if selection is not None:
            selection, prior = selection.check_projections(prior)
        return (instruction_source, *prior, *current), selection

    def _replays(self, identity: GraphIdentity, now: datetime,
                 selection: RoleSelection | None = None) -> tuple[AcquiredReplay, ...]:
        if selection is not None:
            admitted = selection.admitted("replay")
            acquired = tuple(self.sources.replay.acquire(identity, item.group_id, server_now=now) for item in admitted)
            for group, replay in zip(admitted, acquired):
                if group.source_ids != tuple(source.source_id for source in replay.sources):
                    raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
            return acquired
        with self.database.transaction() as tx:
            self.ledger.require_ledger_run(tx, identity)
            rows = agent_roles.adopted_steps(tx, identity.run_id, identity.execution_epoch)
        if len(rows) > 128:
            raise AdmissionDenied("AGENT_CONTEXT_SOURCE_LIMIT")
        return tuple(self.sources.replay.acquire(identity, row["id"], server_now=now) for row in rows)

    def _build(self, identity: GraphIdentity, request: sqlite3.Row, spec: FrozenModelDispatchSpec,
               instruction: ArtifactRef, *,
               preparation_check: Callable[[SqliteUnitOfWork, GraphIdentity], None] | None = None) -> None:
        now, value = self.scheduler.clock(), spec.document()
        capacity = CapacityPolicy(**value["capacity"])
        acquired, selection = self._acquired(identity, request, instruction, now,
            capacity=capacity, tokens_per_byte=value["estimate_policy"]["tokens_per_byte"],
            preparation_check=preparation_check)
        replays = self._replays(identity, now, selection)
        source_versions = tuple(item.source for item in acquired) + tuple(source for item in replays for source in item.sources)
        if len(source_versions) > 128:
            raise AdmissionDenied("AGENT_CONTEXT_SOURCE_LIMIT")
        experiences = (self.sources.recall_experiences(next(item for item in acquired if item.kind == "trigger"),
            available=128 - len(source_versions), now=now) if request["role"] == "planner" else ())
        source_versions += tuple(item.reference_version() for item in experiences)
        workspace = self.sources.prepare_workspace_context(identity, request, server_now=now) if len(source_versions) < 128 else None
        if workspace is not None:
            source_versions += (workspace.source,)
        skill_catalog = (self.sources.prepare_run_skill_catalog(identity, server_now=now)
            if len(source_versions) < 128 else None)
        skill_projection = None if skill_catalog is None else RunSkillCatalog.decode(skill_catalog.content).project()
        if skill_catalog is not None and skill_projection is not None and skill_projection.available_count:
            source_versions += (skill_catalog.source,)
        units = [self.sources.prepare_unit(acquired[0], unit_id="unit_0", ordinal=0, mandatory=True, server_now=now)]
        if workspace is not None:
            units.append(self.sources.prepare_unit(workspace, unit_id="unit_1", ordinal=1, server_now=now))
        if skill_catalog is not None and skill_projection is not None and skill_projection.available_count:
            units.append(catalog_unit(skill_projection, source_id=skill_catalog.source.source_id,
                unit_id="unit_" + str(len(units)), ordinal=len(units)))
        for experience in reversed(experiences):
            # With equal optional priority, drop the weaker experience first,
            # before formal history or any current input.
            units.append(self.sources.experience_unit(experience, unit_id="unit_" + str(len(units)), ordinal=len(units)))
        reused = {sid: segment for segment in selection.segments for sid in segment.source_ids} if selection else {}
        for source in acquired[1:-1]:
            segment = reused.get(source.source.source_id)
            if segment is None:
                units.append(self.sources.prepare_unit(source, unit_id="unit_" + str(len(units)), ordinal=len(units),
                    mandatory=source.kind not in {"formal_result", "historical_user"}, server_now=now))
            elif segment.source_ids[0] == source.source.source_id:
                with self.database.transaction() as tx:
                    run = self.sources.require_source_run(tx, identity.run_id)
                    units.append(segment_unit(self.sources, tx, run, segment, unit_id="unit_" + str(len(units)),
                                              ordinal=len(units), now=now))
        for item in replays:
            mandatory = any(source.source_id == request["purpose_ref"] for source in item.sources)
            units.append(item.unit(unit_id="unit_" + str(len(units)), ordinal=len(units), mandatory=mandatory))
        units.append(self.sources.prepare_unit(acquired[-1], unit_id="unit_" + str(len(units)),
            ordinal=len(units), mandatory=True, server_now=now))
        with self.database.transaction() as tx:
            run = self.sources.require_source_run(tx, identity.run_id)
            exposure = self.sources._exposure(tx, run, value["tool_exposure_ref"])
            context = {"run_id": identity.run_id, "workspace_id": run["workspace_id"],
                "execution_epoch": identity.execution_epoch, "based_input_seq": request["based_input_seq"],
                "context_revision": request["context_revision"]}
        def build(material: Mapping[str, bytes], replay: Mapping[str, bytes]) -> PreparedContext:
            return GenericContextBuilder(_Meter(spec, material, replay), tool_exposure_ref=value["tool_exposure_ref"],
                selection=selection.manifest() if selection else None).build(
                assembly_id=request["id"], context=context, model_profile=value["model_binding"]["profile"],
                role=request["role"], units=selection.rank(units) if selection else tuple(units), sources=source_versions,
                exposure=ToolExposureSnapshot(canonical_bytes(exposure), value["tool_exposure_ref"]["sha256"]),
                capacity=capacity, server_now=now)

        publication = self.sources.build_context(identity.run_id, dispatch=spec,
            response_refs=tuple(item.response_ref for item in replays), build=build, server_now=now,
            clock=self.scheduler.clock)
        with self.database.transaction() as tx:
            self.sources.register_context(tx, identity, publication, server_now=self.scheduler.clock())
            tx.commit()

    async def prepare_model_step(self, identity: GraphIdentity, request: ModelRoleRequest) -> PreparedModelStep:
        return cast(PreparedModelStep, self._prepare_model_step(identity, request, logical=False))

    async def prepare_logical_model_step(self, identity: GraphIdentity,
                                         request: ModelRoleRequest) -> PreparedLogicalModel | ModelLoopLimit:
        retained = False

        def preparation_check(tx: SqliteUnitOfWork, expected: GraphIdentity) -> None:
            if not retained or expected != identity:
                raise AdmissionDenied("MODEL_PREPARATION_NOT_OWNED")
            self.scheduler.admit(tx, identity, finishing_preparation=True)

        async def prepare() -> PreparedModelStep | PreparedLogicalModel | ModelLoopLimit:
            def prepare_on_thread() -> PreparedModelStep | PreparedLogicalModel | ModelLoopLimit:
                with self.database.read_session(), self.database.write_session():
                    return self._prepare_model_step(identity, request, logical=True,
                        preparation_check=preparation_check if retained else None)

            work = asyncio.create_task(asyncio.to_thread(prepare_on_thread))
            cancelled: asyncio.CancelledError | None = None
            while not work.done():
                try:
                    await asyncio.shield(work)
                except asyncio.CancelledError as error:
                    cancelled = error
            result = work.result()
            if cancelled is not None:
                raise cancelled
            return result

        with self.scheduler.health.lifecycle.operation():
            try:
                # Reserve before yielding. Existing receipts still replay under
                # their original checks; only new preparation needs admission.
                with self.database.transaction() as tx:
                    self.require_role_request(tx, identity, request)
                    if not agent_roles.has_logical_step(tx, identity.run_id, request.request_id):
                        self.gateway.require_open(identity)
                        self.scheduler.require_ready()
                        self.scheduler.admit(tx, identity)
                        retained = True
                worker = self.scheduler.health.lifecycle.spawn(prepare)
                self.gateway.track(worker, identity)
                cancelled: asyncio.CancelledError | None = None
                # Keep the graph and model owners busy until the actual worker
                # closes its transactions, even if the caller is cancelled again.
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError as error:
                        cancelled = error
                result = worker.result()
                if cancelled is not None:
                    raise cancelled
                return cast(PreparedLogicalModel | ModelLoopLimit, result)
            except IdempotencyConflict:
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                if self.scheduler.health.snapshot().status != "storage_fault":
                    self.scheduler.health.storage_fault("LOGICAL_MODEL_STORAGE_FAILED")
                raise
            finally:
                retained = False

    def _prepare_model_step(self, identity: GraphIdentity, request: ModelRoleRequest, *,
                            logical: bool,
                            preparation_check: Callable[[SqliteUnitOfWork, GraphIdentity], None] | None = None,
                            ) -> PreparedModelStep | PreparedLogicalModel | ModelLoopLimit:
        with self.database.transaction() as tx:
            original = self.require_role_request(tx, identity, request)
            spec, instruction = self._settings(tx, identity, request.role)
            if logical:
                if load_original_fallback(tx, identity, request) is not None:
                    raise AdmissionDenied("COMPACTION_FALLBACK_PREPARATION_REQUIRED")
                prior = self.gateway.logical_steps.prior(tx, identity, request)
                if prior is not None:
                    if isinstance(prior, PreparedLogicalModel) and self._read_step(tx, identity, request, spec) != prior.step:
                        raise StorageError("LOGICAL_MODEL_RECEIPT_CORRUPT")
                    return prior
                self.gateway.require_open(identity)
                self.sources._dispatch_facts(tx, self.sources.require_source_run(tx, identity.run_id), spec)
                state = self.sources._state(tx, identity, request.request_id, request.role,
                    original["plan_step_id"], self.scheduler.clock(), preparation_check=preparation_check)
                if (state["based_input_seq"], state["context_revision"]) != (
                        original["based_input_seq"], original["context_revision"]):
                    raise AdmissionDenied("AGENT_CONTEXT_SUPERSEDED")
                limited = self.gateway.logical_steps.limit(tx, identity, request)
                if limited is not None:
                    tx.commit()
                    return limited
            else:
                if read_run_limits(tx, identity.run_id).max_loops is not None:
                    raise AdmissionDenied("LOGICAL_MODEL_PREPARATION_REQUIRED")
                known = self._read_step(tx, identity, request, spec)
                if known is not None:
                    return known
            assembly = context_v2.assembly(tx, request.request_id, identity.run_id)
        if assembly is None:
            self._build(identity, original, spec, instruction, preparation_check=preparation_check)
        with self.database.transaction() as tx:
            self.require_role_request(tx, identity, request)
            basis = self.sources.basis_for(tx, request.request_id, identity)
            row = context_v2.assembly(tx, request.request_id, identity.run_id)
            if row is None or row["dispatch_spec"].encode() != spec.content:
                raise AdmissionDenied("AGENT_ROLE_ASSEMBLY_MISMATCH")
            registered = self.sources._registered(tx, row)
            manifest = decode_context_document("ContextManifest", row["manifest"].encode())
            context = loads(row["context"])
        value = spec.document()
        step = {"contract_version": "model.v2", "context": context,
            "model_profile": value["model_binding"]["profile"], "role": request.role,
            "tool_catalog": value["tool_catalog"], "tool_exposure_ref": value["tool_exposure_ref"],
            "tool_exposure_digest": value["tool_exposure_ref"]["sha256"],
            "model_step_id": request.request_id, "expected_step_version": 1,
            "input_ref": asdict(registered.input_ref), "input_hash": registered.input_ref.sha256,
            "max_output_tokens": value["max_output_tokens"], "timeout_seconds": value["timeout_seconds"]}
        measurement = manifest["measurement"]
        if logical:
            return self.gateway.register_logical_step(identity, request, step,
                expected_output_schema=role_instruction(request.role).expected_schema, basis=basis,
                input_token_bound=measurement["input_tokens"], counter_version=measurement["counter_version"],
                preparation_check=preparation_check)
        return self.gateway.register_step(identity, request.request_id, step, role=request.role,
            expected_output_schema=role_instruction(request.role).expected_schema, basis=basis,
            input_token_bound=measurement["input_tokens"], counter_version=measurement["counter_version"])

    async def request_model_once(self, identity: GraphIdentity, step: PreparedModelStep) -> ModelOutcome:
        return await self.gateway.request_once(identity, step)

    async def model_retry_ready(self, identity: GraphIdentity, step: PreparedModelStep, outcome: ModelOutcome) -> bool:
        return self.gateway.retry_ready(identity, step, outcome)

    async def load_role_decision(self, identity: GraphIdentity, outcome: ModelOutcome) -> RoleDecision:
        async def load_and_register() -> RoleDecision:
            def work() -> RoleDecision:
                with self.database.read_session(), self.database.write_session():
                    decision = self.roles.load_role_decision_sync(identity, outcome)
                    with self.database.transaction() as tx:
                        row = model_steps.find(tx, identity.run_id, outcome.model_step_id)
                        if row is None:
                            raise AdmissionDenied("AGENT_ROLE_MODEL_MISMATCH")
                    self.ledger.register_decision(identity, decision, role=row["role"])
                    return decision

            return await asyncio.to_thread(work)

        task = self.scheduler.health.lifecycle.spawn(load_and_register)
        cancelled: asyncio.CancelledError | None = None
        # Caller cancellation must not release the graph while the worker can write.
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as error:
                cancelled = error
        decision = task.result()
        if cancelled is not None:
            raise cancelled
        return decision

    async def current_decision_basis(self, identity: GraphIdentity, step: PreparedModelStep) -> DecisionBasis:
        return await self.sources.current_decision_basis(identity, step)

    def refresh_control(self, identity: GraphIdentity) -> DecisionBasis:
        with self.database.transaction() as tx:
            spec, _ = self._settings(tx, identity, "planner")
            try:
                current = self.sources.current_basis(tx, identity)
            except AdmissionDenied as error:
                if error.code not in _REFRESH_CODES:
                    raise
            else:
                return current
            state = self.sources._state(tx, identity, "control_seed", "planner", None, self.scheduler.clock())
            versions = [list(row) for row in agent_roles.source_versions(tx, identity.run_id)]
            request_id = "selection_" + sha256(canonical_bytes([state, versions])).hexdigest()
        return self.sources.refresh_control_context(identity, request_id, dispatch=spec)

    async def require_confirmed_inputs(self, identity: GraphIdentity, cursor: dict[str, int],
                                       batch: dict[str, Any] | None) -> Literal["ready", "pending", "paused", "stopping", "recovery_required"]:
        result = await self.inputs.require_confirmed_inputs(identity, cursor, batch)
        if result == "ready":
            self.refresh_control(identity)
        return result

    async def plan_snapshot(self, identity: GraphIdentity) -> PlanSnapshot:
        self.refresh_control(identity)
        return await self.ledger.plan_snapshot(identity)

    async def load_plan_proposal(self, identity: GraphIdentity, decision: PlanProposal) -> PlanDocument:
        return await self.ledger.load_plan_proposal(identity, decision)

    async def accept_plan(self, identity: GraphIdentity, decision: PlanProposal, plan: PlanDocument) -> str:
        return await self.ledger.accept_plan(identity, decision, plan)

    async def prepare_question(self, identity: GraphIdentity, decision: QuestionProposal) -> WaitRequest:
        with self.database.transaction() as tx:
            content = self.roles.question_content(tx, identity, decision)
        request_id = "question_request_" + sha256(canonical_bytes([asdict(identity),
            decision.source.model_step_id, decision.source.attempt_id,
            decision.proposal_ref, decision.question_key])).hexdigest()
        return self.tools.human.stage_question(identity, request_id=request_id,
            question_key=decision.question_key, prompt=content["prompt"],
            response_schema=content["response_schema"], allow_skip=content["allow_skip"],
            based_input_seq=decision.source.basis.applied_input_seq,
            context_revision=decision.source.basis.context_revision, source=decision)

    def _question_comparison_tx(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                                decision: QuestionProposal) -> str:
        content = self.roles.question_content(tx, identity, decision)
        return question_comparison_digest(content)

    async def question_comparison_digest(self, identity: GraphIdentity, decision: QuestionProposal) -> str:
        """Compare the immutable registered question content, excluding its IDs."""
        with self.database.transaction() as tx:
            digest = self._question_comparison_tx(tx, identity, decision)
            tx.commit()
            return digest

    async def acceptance_evidence(self, identity: GraphIdentity, decision: AcceptStep) -> tuple[AcceptanceEvidence, ...]:
        return await self.ledger.acceptance_evidence(identity, decision)

    async def accept_step(self, identity: GraphIdentity, decision: AcceptStep) -> str:
        return await self.ledger.accept_step(identity, decision)

    async def record_replan(self, identity: GraphIdentity, decision: ReplanDecision | ReplanRequest) -> str:
        return await self.ledger.record_replan(identity, decision)

    async def committed_replan(self, identity: GraphIdentity, step: PreparedModelStep,
                               decision: ReplanDecision | ReplanRequest) -> str | None:
        return await self.ledger.committed_replan(identity, step, decision)

    async def completion_ready(self, identity: GraphIdentity) -> bool:
        return await self.ledger.completion_ready(identity)

    async def stage_completion(self, identity: GraphIdentity, decision: FinalReport) -> str:
        return await self.ledger.stage_completion(identity, decision)

    async def loop_snapshot(self, identity: GraphIdentity) -> tuple[LoopState, LoopPolicy]:
        return await self.ledger.loop_snapshot(identity)

    async def persist_loop_update(self, identity: GraphIdentity, previous: LoopState, update: LoopUpdate) -> None:
        await self.ledger.persist_loop_update(identity, previous, update)

    async def observation_progress(self, identity: GraphIdentity, group_ref: str, evidence_ref: str) -> ObservationProgress:
        return await self.ledger.observation_progress(identity, group_ref, evidence_ref)

    async def load_tool_group(self, identity: GraphIdentity, group_ref: str) -> ToolGroup:
        return await self.tools.load_tool_group(identity, group_ref)

    async def inspect_tool_call(self, identity: GraphIdentity, group: ToolGroup, call_id: str) -> ToolCallState:
        return await self.tools.inspect_tool_call(identity, group, call_id)

    async def execute_tool_once(self, identity: GraphIdentity, group: ToolGroup, call: ToolCallState) -> ToolObservation:
        return await self.tools.execute_tool_once(identity, group, call)

    async def record_tool_denied(self, identity: GraphIdentity, group: ToolGroup, call: ToolCallState) -> ToolObservation:
        return await self.tools.record_tool_denied(identity, group, call)

    async def close_tool_group(self, identity: GraphIdentity, group: ToolGroup) -> None:
        await self.tools.close_tool_group(identity, group)

    async def verify_tool_group(self, identity: GraphIdentity, group: ToolGroup) -> str:
        return await self.tools.verify_tool_group(identity, group)

    async def prepare_wait(self, identity: GraphIdentity, request: WaitRequest) -> WaitBinding:
        return await self.tools.prepare_wait(identity, request)

    async def recheck_wait_entry(self, identity: GraphIdentity, request: WaitRequest, binding: WaitBinding,
                                 position: GraphPosition) -> WaitEntry:
        return await self.tools.recheck_wait_entry(identity, request, binding, position)

    async def inspect_wait_entry(self, identity: GraphIdentity, entry: WaitEntry, position: GraphPosition) -> WaitEntry:
        return await self.tools.inspect_wait_entry(identity, entry, position)

    async def settle_unentered_wait(self, identity: GraphIdentity, entry: WaitEntry) -> None:
        await self.tools.settle_unentered_wait(identity, entry)

    async def after_wait(self, identity: GraphIdentity, request: WaitRequest,
                         consumption: WaitConsumption | None, entry: WaitEntry) -> WaitRoute:
        return await self.tools.after_wait(identity, request, consumption, entry)
