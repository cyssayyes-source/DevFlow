"""Original model call groups over the durable Gateway and human wait ledger."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
from datetime import datetime
import base64
from hashlib import sha256
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import DecisionBasis, ToolDecision
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalDisplayService
from devflow.runtime.human import HumanWaitService
from devflow.runtime.local_index_progress import build_progress
from devflow.runtime.patches import PatchJournal, retire_patch_plan
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.ports import ObservationProgress, ToolCallState, ToolGroup, ToolObservation, WaitRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.ports import GraphIdentity, GraphPosition, WaitBinding
from devflow.agent.ports import WaitConsumption, WaitEntry, WaitRoute
from devflow.tools.types import ArtifactRef as WireRef
from devflow.runtime.role_candidates import RoleCandidateService, ToolCallMapping
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import PreparedToolCall, ReadOnlyToolGateway
from devflow.runtime.validation_tool_calls import ValidationToolCalls
from devflow.tools.validation import canonical_bytes


SourceCheck = Callable[[SqliteUnitOfWork, DecisionBasis, datetime], None]
_STALE_SOURCE_CODES = frozenset({
    "CONTEXT_SOURCE_INVALIDATED", "CONTEXT_SOURCE_CHANGED", "CONTEXT_SOURCE_STALE", "CONTEXT_SOURCE_EXPIRED",
    "CONTEXT_BASIS_SUPERSEDED", "CONTEXT_SUPERSEDED", "CONTEXT_TOOL_AVAILABILITY_CHANGED",
    "AGENT_CONTEXT_SUPERSEDED", "AGENT_PLAN_SUPERSEDED", "AGENT_EVIDENCE_SUPERSEDED",
    "PROVIDER_BINDING_REVOKED", "TOOL_AVAILABILITY_CHANGED",
})


class ToolCallVerifier:
    """DB-only identity and source checks used inside the Gateway's transaction."""

    def __init__(self, roles: RoleCandidateService, source_check: SourceCheck) -> None:
        self.roles, self.source_check = roles, source_check
        self.validation: ValidationToolCalls | None = None

    def mappings(self, tx: SqliteUnitOfWork, identity: GraphIdentity, group: ToolGroup) -> tuple[ToolCallMapping, ...]:
        return self.roles.original_group(tx, identity, group)

    def __call__(self, tx: SqliteUnitOfWork, doc: dict[str, Any], reserved: bool) -> None:
        request = doc["request"]
        identity = GraphIdentity(**request["identity"])
        if tx.execute("SELECT 1 FROM tool_group_closures WHERE call_id=? AND run_id=?",
                      (request["call_id"], identity.run_id)).fetchone():
            raise AdmissionDenied("TOOL_CALL_CLOSED")
        row = tx.execute("SELECT g.document,g.group_ref FROM role_tool_groups g JOIN role_tool_mappings m "
                         "USING(group_ref) WHERE m.call_id=? AND m.run_id=?", (request["call_id"], identity.run_id)).fetchone()
        if row is None:
            raise AdmissionDenied("TOOL_ORIGINAL_MAPPING_REQUIRED")
        group = ToolGroup(row["group_ref"], tuple(item["call_id"] for item in loads(row["document"])["calls"]))
        mapping = next((item for item in self.mappings(tx, identity, group) if item.call_id == request["call_id"]), None)
        artifact = tx.execute("SELECT content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                              (group.group_ref, identity.run_id)).fetchone()
        matches = mapping is not None and (mapping.invocation == {"tool": request["tool"], "arguments": request["arguments"]}
            or self.validation is not None and self.validation.verify(tx, doc, mapping))
        if (mapping is None or artifact is None or request["source_ref"] != asdict(ArtifactRef(group.group_ref, *artifact))
                or not matches
                or mapping.scope["tool_catalog"] != doc["config"]["catalog"]
                or (request["based_input_seq"], request["context_revision"]) != (
                    mapping.source.basis.applied_input_seq, mapping.source.basis.context_revision)):
            raise AdmissionDenied("TOOL_ORIGINAL_MAPPING_MISMATCH")
        if not reserved:
            self.source_check(tx, mapping.source.basis, self.roles.scheduler.clock())


class ToolCycleService:
    """Trusted composition; stored decisions never grant fresh execution authority."""

    def __init__(self, scheduler: RunScheduler, roles: RoleCandidateService,
                 gateway: ReadOnlyToolGateway, human: HumanWaitService, store: LocalArtifactStore,
                 *, verifier: ToolCallVerifier, display: ApprovalDisplayService,
                 patch: PatchJournal | None = None) -> None:
        if verifier.roles is not roles or gateway._call_check is not verifier:
            raise ValueError("ToolCycle requires its verifier inside the actual Gateway")
        self.scheduler, self.database, self.roles = scheduler, scheduler.database, roles
        self.gateway, self.human, self.store = gateway, human, store
        self.verifier, self.display, self.patch = verifier, display, patch
        self.registry = SqliteArtifactRegistry(self.database)
        self._progress_material: ContextVar[dict[str, bytes] | None] = ContextVar("tool_progress_material", default=None)

    def _mapping(self, tx: SqliteUnitOfWork, identity: GraphIdentity, group: ToolGroup, call_id: str) -> ToolCallMapping:
        mapping = next((item for item in self.verifier.mappings(tx, identity, group) if item.call_id == call_id), None)
        if mapping is None:
            raise AdmissionDenied("TOOL_ORIGINAL_MAPPING_MISMATCH")
        return mapping

    def _fresh(self, tx: SqliteUnitOfWork, mapping: ToolCallMapping) -> None:
        self.verifier.source_check(tx, mapping.source.basis, self.scheduler.clock())

    def _current(self, tx: SqliteUnitOfWork, mapping: ToolCallMapping) -> bool:
        try:
            self._fresh(tx, mapping)
        except AdmissionDenied as error:
            if error.code not in _STALE_SOURCE_CODES:
                raise
            return False
        return True

    async def load_tool_group(self, identity: GraphIdentity, group_ref: str) -> ToolGroup:
        return await self.roles.load_tool_group(identity, group_ref)

    def _result(self, identity: GraphIdentity, group: ToolGroup, call_id: str) -> ToolObservation | None:
        with self.database.transaction() as tx:
            mapping = self._mapping(tx, identity, group, call_id)
            closed = tx.execute("SELECT reason,evidence_ref FROM tool_group_closures WHERE call_id=?", (call_id,)).fetchone()
        if closed is not None:
            self._release_unstarted(identity, call_id)
            return ToolObservation(call_id, "known" if closed["reason"] == "denied" else "stale", closed["evidence_ref"])
        try:
            result = self.gateway.result(identity, call_id)
        except AdmissionDenied as error:
            if error.code != "TOOL_CALL_UNSETTLED":
                raise
            return ToolObservation(call_id, "unknown", group.group_ref)
        if result is None:
            return None
        self._release_unstarted(identity, call_id)
        evidence = result.projection_ref or group.group_ref
        if result.status == "unknown":
            return ToolObservation(call_id, "unknown", evidence)
        if result.status == "succeeded" and not result.adopted:
            return ToolObservation(call_id, "stale", evidence)
        with self.database.transaction() as tx:
            self._mapping(tx, identity, group, call_id)
            if not self._current(tx, mapping):
                return ToolObservation(call_id, "stale", evidence)
        return ToolObservation(call_id, "known", evidence)

    async def _prepare(self, identity: GraphIdentity, mapping: ToolCallMapping) -> PreparedToolCall:
        artifact = self.registry.get_artifact(mapping.group_ref)
        if artifact is None or artifact.run_id != identity.run_id:
            raise AdmissionDenied("TOOL_ORIGINAL_MAPPING_REQUIRED")
        invocation = mapping.invocation
        source = cast(WireRef, asdict(artifact.reference))
        if self.verifier.validation is not None:
            prepared = await self.verifier.validation.prepare_async(identity, mapping, source)
            if prepared is not None:
                return prepared
        return self.gateway.prepare(identity, mapping.call_id, invocation["tool"], invocation["arguments"],
            based_input_seq=mapping.source.basis.applied_input_seq,
            context_revision=mapping.source.basis.context_revision, source_ref=source)

    def _approval(self, identity: GraphIdentity, mapping: ToolCallMapping, prepared: PreparedToolCall) -> WaitRequest:
        with self.database.transaction() as tx:
            prior = tx.execute("SELECT request FROM human_proposals WHERE run_id=? AND call_id=? ORDER BY rowid DESC LIMIT 1",
                               (identity.run_id, mapping.call_id)).fetchone()
            if prior is not None:
                return WaitRequest(**loads(prior["request"]))
        arguments = self.gateway.plan(prepared)
        doc = self.gateway._document(prepared)
        if doc["request"]["operation"] == "execute_process":
            if self.gateway._process is None:
                raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
            return self.gateway._process.stage_approval(self.human, self.display, identity,
                mapping.call_id, request_id="approve_" + mapping.call_id)
        if doc["request"]["operation"] != "apply_patch" or self.patch is None:
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        publication = self.display.prepare(identity.run_id, arguments.reference)
        with self.database.transaction() as tx:
            rendered = self.display.register(tx, publication, created_at=utc_timestamp(self.scheduler.clock()))
            tx.commit()
        operation, paths = self.patch.approval_details(doc["request"])
        review_version = 1 if "patch_operation" not in doc["request"] else mapping.invocation["tool"]["version"]
        review = {"tool_name": operation, "tool_version": review_version, "arguments_hash": arguments.reference.sha256,
            "arguments_display": rendered, "cwd": ".", "execution_policy_digest": doc["config"]["execution_policy_digest"],
            "policy_summary": "Write only the reviewed patch targets after original approval consumption.",
            "permissions": [{"capability": "filesystem_write", "scope": "paths",
                "paths": list(paths),
                "description": "Exact patch targets"}], "redaction_policy_version": publication.redaction_policy_version}
        return self.patch.stage_approval(self.human, identity, mapping.call_id,
            request_id="approve_" + mapping.call_id, review=review)

    async def inspect_tool_call(self, identity: GraphIdentity, group: ToolGroup, call_id: str) -> ToolCallState:
        known = self._result(identity, group, call_id)
        if known is not None:
            return ToolCallState(call_id, known.kind, known.evidence_ref)
        with self.database.transaction() as tx:
            mapping = self._mapping(tx, identity, group, call_id)
            if not self._current(tx, mapping):
                return ToolCallState(call_id, "stale", group.group_ref)
            approval = tx.execute("SELECT status,decision,settled FROM approvals WHERE run_id=? AND call_id=? "
                                  "ORDER BY revision DESC LIMIT 1", (identity.run_id, call_id)).fetchone()
        if approval is not None:
            if approval["status"] in {"withdrawn", "expired"}:
                return ToolCallState(call_id, "stale", group.group_ref)
            if approval["status"] == "denied" and approval["settled"] == 1:
                return ToolCallState(call_id, "denied", group.group_ref)
            if tuple(approval) == ("approved", "approve", 1):
                return ToolCallState(call_id, "execute", group.group_ref)
        prepared = await self._prepare(identity, mapping)
        operation = self.gateway._document(prepared)["request"]["operation"]
        if operation in {"apply_patch", "execute_process"}:
            request = self._approval(identity, mapping, prepared)
            return ToolCallState(call_id, "approval", request.proposal_ref, request)
        return ToolCallState(call_id, "execute", group.group_ref)

    async def execute_tool_once(self, identity: GraphIdentity, group: ToolGroup, call: ToolCallState) -> ToolObservation:
        known = self._result(identity, group, call.call_id)
        if known is not None:
            return known
        if call.kind != "execute":
            raise AdmissionDenied("TOOL_EXECUTION_DISPOSITION_REQUIRED")
        with self.database.transaction() as tx:
            mapping = self._mapping(tx, identity, group, call.call_id)
            if not self._current(tx, mapping):
                return ToolObservation(call.call_id, "stale", group.group_ref)
        try:
            await self.gateway.execute(await self._prepare(identity, mapping))
        except AdmissionDenied as error:
            if error.code not in _STALE_SOURCE_CODES:
                raise
            known = self._result(identity, group, call.call_id)
            if known is not None:
                return known
            with self.database.transaction() as tx:
                mapping = self._mapping(tx, identity, group, call.call_id)
                row = tx.execute("SELECT status,reservation_id FROM tool_calls WHERE id=?", (call.call_id,)).fetchone()
                if row is not None and (row["status"] != "planned" or row["reservation_id"] is not None):
                    return ToolObservation(call.call_id, "unknown", group.group_ref)
                if self._current(tx, mapping):
                    raise
            return ToolObservation(call.call_id, "stale", group.group_ref)
        result = self._result(identity, group, call.call_id)
        if result is None:
            raise AdmissionDenied("TOOL_RESULT_UNVERIFIED")
        return result

    def _release_unstarted(self, identity: GraphIdentity, call_id: str) -> None:
        if self.gateway._process is None:
            return
        with self.database.snapshot() as db:
            row = db.execute("SELECT operation,status,reservation_id FROM tool_calls WHERE id=? AND run_id=?",
                             (call_id, identity.run_id)).fetchone()
        if row is not None and row["operation"] == "execute_process" and row["status"] in {"denied", "cancelled"} and row["reservation_id"] is None:
            self.gateway._process.release_unstarted(identity, call_id)

    def _close(self, identity: GraphIdentity, group: ToolGroup, call_id: str, reason: str) -> None:
        self._close_record(identity, group, call_id, reason)
        self._release_unstarted(identity, call_id)

    def _close_record(self, identity: GraphIdentity, group: ToolGroup, call_id: str, reason: str) -> None:
        with self.database.transaction() as tx:
            self._mapping(tx, identity, group, call_id)
            if tx.execute("SELECT 1 FROM tool_group_closures WHERE call_id=?", (call_id,)).fetchone():
                return
            call = tx.execute("SELECT status FROM tool_calls WHERE id=?", (call_id,)).fetchone()
            if call is not None and call["status"] in {"started", "unknown"}:
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            if call is not None and call["status"] != "planned":
                return
        evidence = self.store.publish_raw(identity.run_id, canonical_bytes({"group_ref": group.group_ref,
            "call_id": call_id, "reason": reason, "not_executed": True}))
        with self.database.transaction() as tx:
            self._mapping(tx, identity, group, call_id)
            self.registry.register(tx, evidence, kind="tool_group_closure", created_at=utc_timestamp(self.scheduler.clock()))
            tx.commit()
        projection = self.store.publish_projection(identity.run_id, canonical_bytes({
            "call_id": call_id, "not_executed": True, "reason": reason}),
            projection_rule_version=1, source_artifact_id=evidence.reference.artifact_id)
        with self.database.transaction() as tx:
            mapping = self._mapping(tx, identity, group, call_id)
            if tx.execute("SELECT 1 FROM tool_group_closures WHERE call_id=?", (call_id,)).fetchone():
                return
            row = tx.execute("SELECT * FROM tool_calls WHERE id=?", (call_id,)).fetchone()
            if row is not None and row["status"] in {"started", "unknown"}:
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            if row is not None and row["status"] != "planned":
                return
            if reason == "denied":
                approval = tx.execute("SELECT status,settled FROM approvals WHERE run_id=? AND call_id=? ORDER BY revision DESC LIMIT 1",
                                      (identity.run_id, call_id)).fetchone()
                if approval is None or tuple(approval) != ("denied", 1):
                    raise AdmissionDenied("TOOL_DENIAL_NOT_CONSUMED")
            else:
                if self._current(tx, mapping):
                    invalidated = tx.execute("SELECT 1 FROM approvals a JOIN role_tool_mappings m ON m.call_id=a.call_id "
                        "AND m.run_id=a.run_id WHERE m.group_ref=? AND a.run_id=? "
                        "AND a.status IN ('withdrawn','expired') AND a.revision=(SELECT max(newer.revision) "
                        "FROM approvals newer WHERE newer.run_id=a.run_id AND newer.call_id=a.call_id)",
                        (group.group_ref, identity.run_id)).fetchone()
                    if invalidated is None:
                        raise AdmissionDenied("TOOL_GROUP_STILL_CURRENT")
            now = utc_timestamp(self.scheduler.clock())
            tx.execute("INSERT INTO tool_group_closures VALUES (?,?,?,?,?,?)",
                       (call_id, group.group_ref, identity.run_id, reason, evidence.reference.artifact_id, now))
            if row is not None:
                status = "denied" if reason == "denied" else "cancelled"
                result = {"kind": "not_started", "call_id": call_id, "tool": mapping.invocation["tool"],
                    "status": status, "reason_code": "APPROVAL_DENIED" if reason == "denied" else "CONTEXT_SUPERSEDED",
                    "evidence_ref": asdict(evidence.reference)}
                self.registry.register(tx, projection, kind="tool_result_projection", created_at=now)
                tx.execute("UPDATE tool_calls SET status=?,result=?,result_projection_id=?,finished_at=? "
                           "WHERE id=? AND status='planned'",
                           (status, canonical_bytes(result).decode(), projection.reference.artifact_id, now, call_id))
                if row["operation"] == "apply_patch":
                    retire_patch_plan(tx, call_id, now=now)
                tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (identity.run_id,))
                append_run_event(tx, identity.run_id, "tool.completed", {"call_id": call_id, "status": status,
                    "result_ref": projection.reference.artifact_id, "error_code": "TOOL_NOT_EXECUTED"}, now)
            tx.commit()

    async def record_tool_denied(self, identity: GraphIdentity, group: ToolGroup, call: ToolCallState) -> ToolObservation:
        if call.kind != "denied":
            raise AdmissionDenied("TOOL_DENIAL_NOT_CONSUMED")
        self._close(identity, group, call.call_id, "denied")
        result = self._result(identity, group, call.call_id)
        if result is None or result.kind != "known":
            raise AdmissionDenied("TOOL_DENIAL_NOT_CONSUMED")
        return result

    async def close_tool_group(self, identity: GraphIdentity, group: ToolGroup) -> None:
        with self.database.transaction() as tx:
            self.verifier.mappings(tx, identity, group)
        for call_id in group.call_ids:
            self._close(identity, group, call_id, "superseded")

    def _group_document(self, tx: SqliteUnitOfWork, identity: GraphIdentity, group: ToolGroup) -> bytes:
        calls = []
        for mapping in self.verifier.mappings(tx, identity, group):
            closure = tx.execute("SELECT reason,evidence_ref FROM tool_group_closures WHERE call_id=?", (mapping.call_id,)).fetchone()
            row = tx.execute("SELECT status,result,adopted FROM tool_calls WHERE id=? AND run_id=?",
                             (mapping.call_id, identity.run_id)).fetchone()
            if closure is not None:
                value = {"kind": "not_executed", "reason": closure["reason"], "evidence_ref": closure["evidence_ref"]}
            elif row is None or row["status"] in {"planned", "started", "unknown"}:
                raise AdmissionDenied("TOOL_GROUP_RESULT_INCOMPLETE")
            else:
                value = {"kind": "result", "status": row["status"], "adopted": bool(row["adopted"]), "result": loads(row["result"])}
            calls.append({"call_id": mapping.call_id, "provider_call_id": mapping.provider_call_id,
                          "ordinal": mapping.ordinal, "value": value})
        return canonical_bytes({"format": "devflow.tool-group-results.v1", "group_ref": group.group_ref,
                                "run_id": identity.run_id, "calls": calls})

    async def verify_tool_group(self, identity: GraphIdentity, group: ToolGroup) -> str:
        with self.database.transaction() as tx:
            content = self._group_document(tx, identity, group)
            prior = tx.execute("SELECT evidence_ref,document FROM tool_group_results WHERE group_ref=?", (group.group_ref,)).fetchone()
            if prior is not None:
                if prior["document"].encode() != content:
                    raise AdmissionDenied("TOOL_GROUP_RESULT_CONFLICT")
                return cast(str, prior["evidence_ref"])
        evidence = self.store.publish_raw(identity.run_id, content)
        with self.database.transaction() as tx:
            if self._group_document(tx, identity, group) != content:
                raise AdmissionDenied("TOOL_GROUP_RESULT_CONFLICT")
            prior = tx.execute("SELECT evidence_ref,document FROM tool_group_results WHERE group_ref=?", (group.group_ref,)).fetchone()
            if prior is not None:
                if prior["document"].encode() != content:
                    raise AdmissionDenied("TOOL_GROUP_RESULT_CONFLICT")
                return cast(str, prior["evidence_ref"])
            now = utc_timestamp(self.scheduler.clock())
            self.registry.register(tx, evidence, kind="tool_group_result", created_at=now)
            tx.execute("INSERT INTO tool_group_results VALUES (?,?,?,?,?)",
                       (group.group_ref, identity.run_id, evidence.reference.artifact_id, content.decode(), now))
            tx.commit()
        return evidence.reference.artifact_id

    def progress_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity, group_ref: str,
                       evidence_ref: str) -> tuple[str, ObservationProgress]:
        """Recheck original complete facts and current authority in the caller's UoW."""
        row = tx.execute("SELECT g.model_step_id,g.document,d.document AS decision FROM role_tool_groups g "
                         "JOIN agent_decisions d ON d.model_step_id=g.model_step_id AND d.run_id=g.run_id "
                         "WHERE g.group_ref=? AND g.run_id=?", (group_ref, identity.run_id)).fetchone()
        if row is None:
            raise AdmissionDenied("AGENT_REGISTERED_DECISION_REQUIRED")
        decision = decode_agent_document(row["decision"].encode())
        if not isinstance(decision, ToolDecision) or decision.group_ref != group_ref:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        group = ToolGroup(group_ref, tuple(call["call_id"] for call in loads(row["document"])["calls"]))
        mappings = self.verifier.mappings(tx, identity, group)
        if not mappings or any(mapping.source != decision.source for mapping in mappings):
            raise AdmissionDenied("TOOL_ORIGINAL_MAPPING_MISMATCH")
        # original_group already verifies the adopted candidate, retirement and
        # exact mappings. This is completed-result accounting, not a new action.
        self._fresh(tx, mappings[0])
        content = self._group_document(tx, identity, group)
        registered = tx.execute("SELECT r.document,a.kind,a.content_hash,a.size,a.classification "
            "FROM tool_group_results r JOIN artifacts a ON a.id=r.evidence_ref AND a.run_id=r.run_id "
            "WHERE r.group_ref=? AND r.run_id=? AND r.evidence_ref=?",
            (group_ref, identity.run_id, evidence_ref)).fetchone()
        digest = sha256(content).hexdigest()
        if registered is None:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_REQUIRED")
        if tuple(registered) != (content.decode(), "tool_group_result", digest, len(content), "restricted_raw"):
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        calls = loads(content)["calls"]
        for call in calls:
            value = call["value"]
            if (value["kind"] == "not_executed" and value["reason"] != "denied"
                    or value["kind"] == "result" and value["status"] == "succeeded" and not value["adopted"]):
                raise AdmissionDenied("AGENT_TOOL_GROUP_NOT_CURRENT")
        results = [self._semantic_result(tx, identity, mapping, call["value"])
                   for mapping, call in zip(mappings, calls, strict=True)]
        config = tx.execute("SELECT config_snapshot,execution_policy_digest FROM run_configurations WHERE run_id=?",
                            (identity.run_id,)).fetchone()
        if config is None:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        snapshot, basis = loads(config["config_snapshot"]), decision.source.basis
        preconditions = {"workspace_id": snapshot["workspace_id"], "root_identity": snapshot["root_identity"],
            "execution_policy_digest": config["execution_policy_digest"], "execution_epoch": basis.execution_epoch,
            "applied_input_seq": basis.applied_input_seq, "context_revision": basis.context_revision}
        actions = [self._semantic_action(tx, mapping) for mapping in mappings]
        progress = ObservationProgress(sha256(canonical_bytes(actions)).hexdigest(),
            sha256(canonical_bytes(preconditions)).hexdigest(), sha256(canonical_bytes(results)).hexdigest())
        return cast(str, row["model_step_id"]), progress

    @contextmanager
    def progress_prepare(self, identity: GraphIdentity, group_ref: str, evidence_ref: str) -> Iterator[None]:
        """Read bounded immutable bodies before the caller opens its counting UoW."""
        references: dict[str, dict[str, Any]] = {}
        with self.database.transaction() as tx:
            row = tx.execute("SELECT document FROM role_tool_groups WHERE group_ref=? AND run_id=?",
                             (group_ref, identity.run_id)).fetchone()
            if row is None:
                raise AdmissionDenied("ROLE_REGISTERED_GROUP_REQUIRED")
            group = ToolGroup(group_ref, tuple(call["call_id"] for call in loads(row["document"])["calls"]))
            content = loads(self._group_document(tx, identity, group))
            for call in content["calls"]:
                value = call["value"]
                ids = [value["evidence_ref"]] if value["kind"] == "not_executed" else [
                    value["result"][name]["artifact_id"] for name in ("data_ref", "evidence_ref") if name in value["result"]]
                files = tx.execute("SELECT f.evidence_ref FROM file_changes f JOIN change_sets c ON c.id=f.change_set_id "
                    "WHERE c.call_id=? AND f.evidence_ref IS NOT NULL", (call["call_id"],)).fetchall()
                ids.extend(item[0] for item in files)
                for reference_id in ids:
                    artifact = tx.execute("SELECT id,content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                                          (reference_id, identity.run_id)).fetchone()
                    if artifact is None:
                        raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
                    references[reference_id] = dict(zip(("artifact_id", "sha256", "size_bytes", "classification"), artifact, strict=True))
        if len(references) > 512 or sum(item["size_bytes"] for item in references.values()) > 32 * 1024 * 1024:
            raise AdmissionDenied("AGENT_TOOL_PROGRESS_LIMIT")
        material = {key: self.store.read_internal(ArtifactRef(**reference), run_id=identity.run_id)
                    for key, reference in references.items()}
        for call in content["calls"]:
            value = call["value"]
            if (value["kind"] != "result" or value["result"]["kind"] != "completed"
                    or value["result"]["outcome"] != "succeeded"
                    or value["result"]["tool"]["tool_id"] != "native.build_index"):
                continue
            observations = self.gateway._observations
            if observations is None or observations._binding(value["result"]["tool"]).profile_id != "local-index-build-v1":
                continue
            body = loads(material[value["result"]["data_ref"]["artifact_id"]])
            reference = body["data"]["index"]["manifest_ref"]
            artifact = ArtifactRef(**reference)
            if artifact.size_bytes > 1024 * 1024:
                raise AdmissionDenied("AGENT_TOOL_PROGRESS_LIMIT")
            references[artifact.artifact_id] = reference
            if len(references) > 512 or sum(item["size_bytes"] for item in references.values()) > 32 * 1024 * 1024:
                raise AdmissionDenied("AGENT_TOOL_PROGRESS_LIMIT")
            material[artifact.artifact_id] = self.store.read_internal(artifact, run_id=identity.run_id)
        token = self._progress_material.set(material)
        try:
            yield
        finally:
            self._progress_material.reset(token)

    def _body(self, tx: SqliteUnitOfWork, run_id: str, reference: dict[str, Any]) -> Any:
        artifact = tx.execute("SELECT content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                              (reference["artifact_id"], run_id)).fetchone()
        material = self._progress_material.get()
        raw = None if material is None else material.get(reference["artifact_id"])
        if (artifact is None or tuple(artifact) != (reference["sha256"], reference["size_bytes"], "restricted_raw")
                or reference["classification"] != "restricted_raw" or raw is None
                or len(raw) != reference["size_bytes"] or sha256(raw).hexdigest() != reference["sha256"]):
            raise AdmissionDenied("AGENT_TOOL_PROGRESS_MATERIAL_REQUIRED")
        return loads(raw)

    @staticmethod
    def _descriptor(tx: SqliteUnitOfWork, run_id: str, reference_id: str) -> dict[str, Any]:
        row = tx.execute("SELECT content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                         (reference_id, run_id)).fetchone()
        if row is None or row["classification"] != "restricted_raw":
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        return {"sha256": row["content_hash"], "size_bytes": row["size"], "classification": row["classification"]}

    @staticmethod
    def _cursor_facts(cursor: str) -> dict[str, Any]:
        try:
            decoded = loads(base64.b64decode(cursor, altchars=b"-_", validate=True)[32:])
            if (type(decoded) is not dict or set(decoded) != {"scope", "digest", "offset"}
                    or type(decoded["offset"]) is not int or decoded["offset"] < 1
                    or any(type(decoded[key]) is not str or len(decoded[key]) != 64
                           or any(char not in "0123456789abcdef" for char in decoded[key]) for key in ("scope", "digest"))):
                raise ValueError("Invalid cursor shape")
        except (ValueError, TypeError) as error:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT") from error
        return cast(dict[str, Any], decoded)

    def _semantic_action(self, tx: SqliteUnitOfWork, mapping: ToolCallMapping) -> dict[str, Any]:
        invocation = mapping.invocation
        row = tx.execute("SELECT operation FROM tool_calls WHERE id=?", (mapping.call_id,)).fetchone()
        arguments = invocation["arguments"]
        cursor = "cursor" if row is not None and row["operation"] == "list_files" else None
        if row is not None and row["operation"] == "observe":
            observations = self.gateway._observations
            if observations is None:
                raise AdmissionDenied("AGENT_TOOL_PROGRESS_UNSUPPORTED")
            binding = observations._binding(invocation["tool"])
            cursor = binding.argument_cursor
            if binding.profile_id == "local-semantic-v1":
                arguments = {key: item for key, item in arguments.items() if key != "index_revision"}
        if cursor is not None and arguments.get(cursor) is not None:
            arguments = {**arguments, cursor: self._cursor_facts(arguments[cursor])}
        return {"tool_id": invocation["tool"]["tool_id"], "version": invocation["tool"]["version"],
            "definition_digest": invocation["tool"]["definition_digest"], "arguments": arguments}

    def _semantic_result(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                         mapping: ToolCallMapping, value: dict[str, Any]) -> dict[str, Any]:
        if value["kind"] == "not_executed":
            return {"kind": "not_executed", "reason": value["reason"]}
        result = value["result"]
        common = {"kind": result["kind"], "status": value["status"], "adopted": value["adopted"]}
        if result["kind"] == "not_started":
            return {**common, "reason_code": result["reason_code"]}
        if result["kind"] != "completed":
            raise AdmissionDenied("AGENT_TOOL_GROUP_NOT_CURRENT")
        row = tx.execute("SELECT operation FROM tool_calls WHERE id=? AND run_id=?",
                         (mapping.call_id, identity.run_id)).fetchone()
        if row is None:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        operation = row["operation"]
        data = self._body(tx, identity.run_id, result["data_ref"])
        evidence = self._body(tx, identity.run_id, result["evidence_ref"])
        if operation in {"read_file", "search_text", "list_files"}:
            if result["outcome"] != "succeeded":
                if evidence != {"call_id": mapping.call_id, "error_code": result["error_code"], "read_only": True}:
                    raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
                evidence = {"error_code": result["error_code"], "read_only": True}
            elif operation == "list_files" and data["data"]["next_cursor"] is not None:
                data = {**data, "data": {**data["data"], "next_cursor": self._cursor_facts(data["data"]["next_cursor"])}}
        elif operation == "apply_patch":
            data, evidence = self._patch_progress(tx, identity, mapping.call_id, data, evidence)
        elif operation == "execute_process":
            data, evidence = self._process_progress(tx, identity, mapping.call_id, data, evidence)
        elif operation == "observe":
            observations = self.gateway._observations
            if observations is None:
                raise AdmissionDenied("AGENT_TOOL_PROGRESS_UNSUPPORTED")
            binding = observations._binding(mapping.invocation["tool"])
            if result["outcome"] != "succeeded":
                if evidence != {"call_id": mapping.call_id, "error_code": result["error_code"], "read_only": True}:
                    raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
                evidence = {"error_code": result["error_code"], "read_only": True}
            elif binding.profile_id == "local-index-build-v1":
                data, evidence = build_progress(identity, mapping.call_id, data, evidence,
                    read=lambda reference: self._body(tx, identity.run_id, reference))
            elif binding.profile_id == "local-semantic-v1":
                data = {**data, "data": {key: item for key, item in data["data"].items() if key != "index_revision"}}
            elif binding.result_cursor is not None and data["data"].get(binding.result_cursor) is not None:
                cursor = binding.result_cursor
                data = {**data, "data": {**data["data"], cursor: self._cursor_facts(data["data"][cursor])}}
        else:
            raise AdmissionDenied("AGENT_TOOL_PROGRESS_UNSUPPORTED")
        return {**common, "outcome": result["outcome"], "error_code": result["error_code"],
                "truncated": result["truncated"], "data": data, "evidence": evidence}

    def _patch_progress(self, tx: SqliteUnitOfWork, identity: GraphIdentity, call_id: str,
                        data: dict[str, Any], evidence: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        change = tx.execute("SELECT id,status FROM change_sets WHERE call_id=? AND run_id=?", (call_id, identity.run_id)).fetchone()
        if change is None:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        rows = tx.execute("SELECT * FROM file_changes WHERE change_set_id=? ORDER BY ordinal", (change["id"],)).fetchall()
        expected = {"change_set_id": change["id"], "status": change["status"], "files": [
            {key: row[key] for key in ("id", "path", "status", "evidence_ref", "error_code")} for row in rows]}
        if data["data"] != expected or evidence != expected:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        files = []
        for row in rows:
            item = {key: row[key] for key in ("path", "operation", "status", "error_code")}
            item["plan"] = loads(row["plan"])
            item["content"] = {key: None if row[key] is None else self._descriptor(tx, identity.run_id, row[key])
                               for key in ("before_ref", "after_ref")}
            if row["evidence_ref"] is None:
                raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
            descriptor = self._descriptor(tx, identity.run_id, row["evidence_ref"])
            original = self._body(tx, identity.run_id, {"artifact_id": row["evidence_ref"], **descriptor})
            if set(original) != {"file_change_id", "status", "error_code", "result", "reason"} or original["file_change_id"] != row["id"]:
                raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
            item["evidence"] = {key: original[key] for key in ("status", "error_code", "result", "reason")}
            files.append(item)
        semantic = {"status": change["status"], "files": files}
        return {**data, "data": semantic}, semantic

    @classmethod
    def _process_progress(cls, tx: SqliteUnitOfWork, identity: GraphIdentity, call_id: str,
                          data: dict[str, Any], evidence: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        row = tx.execute("SELECT p.spec,p.workspace,p.environment_digest,p.spec_digest,r.* FROM process_plans p "
            "JOIN process_results r USING(call_id) WHERE p.call_id=? AND p.run_id=?", (call_id, identity.run_id)).fetchone()
        if row is None or row["observation"] is None:
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        observation, spec, workspace = loads(row["observation"]), loads(row["spec"]), loads(row["workspace"])
        if (set(evidence) != {"outcome", "observation", "spec_digest", "environment_digest", "stdout_ref", "stderr_ref",
                              "truncated", "error_code", "disposed", "observed_at"}
                or evidence["observation"] != observation or evidence["outcome"] != row["outcome"]
                or evidence["observed_at"] != row["observed_at"] or evidence["spec_digest"] != row["spec_digest"]
                or evidence["environment_digest"] != row["environment_digest"] or evidence["disposed"] != bool(row["disposed"])
                or evidence["stdout_ref"]["artifact_id"] != row["stdout_ref"]
                or evidence["stderr_ref"]["artifact_id"] != row["stderr_ref"]
                or set(data) != {"data", "error_code"} or set(data["data"]) != {"exit_code", "tree_stopped", "writers_drained",
                    "disposed", "stdout_ref", "stderr_ref", "spec_digest", "environment_digest"}
                or data["data"]["stdout_ref"] != evidence["stdout_ref"] or data["data"]["stderr_ref"] != evidence["stderr_ref"]
                or data["data"]["spec_digest"] != row["spec_digest"] or data["data"]["environment_digest"] != row["environment_digest"]):
            raise AdmissionDenied("AGENT_TOOL_GROUP_RESULT_CONFLICT")
        output = {key: cls._descriptor(tx, identity.run_id, row[key]) for key in ("stdout_ref", "stderr_ref")}
        semantic_spec = {key: spec[key] for key in ("argv", "cwd", "timeout_seconds", "max_output_bytes",
                                                   "environment_profile_ref", "execution_policy_digest")}
        semantic_observation = {key: observation[key] for key in ("state", "tree_stopped", "writers_drained",
                                                                 "exit_code", "stop_reason", "active_processes")}
        semantic_observation["backend_id"] = observation["identity"]["backend_id"]
        environment = {key: workspace[key] for key in ("root", "root_identity", "execution_policy_digest", "environment_digest")}
        return ({"error_code": data["error_code"], "data": {key: data["data"][key] for key in (
                    "exit_code", "tree_stopped", "writers_drained", "disposed")}, "output": output,
                    "spec": semantic_spec, "environment": environment},
                {"outcome": evidence["outcome"], "observation": semantic_observation, "output": output,
                 "truncated": evidence["truncated"], "error_code": evidence["error_code"], "disposed": evidence["disposed"]})

    async def prepare_wait(self, identity: GraphIdentity, request: WaitRequest) -> WaitBinding:
        return await self.human.prepare_wait(identity, request)

    async def recheck_wait_entry(self, identity: GraphIdentity, request: WaitRequest, binding: WaitBinding,
                                 position: GraphPosition) -> WaitEntry:
        return await self.human.recheck_wait_entry(identity, request, binding, position)

    async def inspect_wait_entry(self, identity: GraphIdentity, entry: WaitEntry, position: GraphPosition) -> WaitEntry:
        return await self.human.inspect_wait_entry(identity, entry, position)

    async def settle_unentered_wait(self, identity: GraphIdentity, entry: WaitEntry) -> None:
        await self.human.settle_unentered_wait(identity, entry)

    async def after_wait(self, identity: GraphIdentity, request: WaitRequest,
                         consumption: WaitConsumption | None, entry: WaitEntry) -> WaitRoute:
        return await self.human.after_wait(identity, request, consumption, entry)
