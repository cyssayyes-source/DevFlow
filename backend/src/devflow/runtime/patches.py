"""Exact approved patch plans and durable per-file writes for the common Gateway."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import PureWindowsPath
import sqlite3
from typing import Any, Literal, cast
from uuid import uuid4

from contracts.execution_v2 import execution_from_wire, execution_to_wire, validate_file_write_binding
from contracts.tools import validate_tool_arguments
from contracts.validation import ContractError, loads, validate
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.human import HumanWaitService
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import WaitRequest
from devflow.runtime.ports.artifacts import ArtifactError, ArtifactRecord, ArtifactRef
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.ports.tools import AdapterResult, ArtifactRef as WireRef, ToolRef
from devflow.runtime.ports.workspace import FileIdentity, FileSnapshot, FileWritePlan, FileWriteResult, WorkspaceError
from devflow.runtime.runs import RunService
from devflow.runtime.run_limits import read_run_limits
from devflow.runtime.scheduler import RunScheduler, _event, _stamp
from devflow.workspaces.policy import is_permitted_workspace_path
from devflow.tools.executor import ExecutionControl
from devflow.tools.patch import PatchPreflight
from devflow.tools.text_write import TextWritePreflight
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes, digest, validate_harness


@dataclass(frozen=True, slots=True)
class NativePatchBinding:
    tool: bytes
    handler_key: str
    implementation_digest: str
    operation: Literal["apply_patch", "write_file", "edit_file"] = "apply_patch"

    def __post_init__(self) -> None:
        if type(self.tool) is not bytes:
            raise TypeError("An immutable exact patch ToolRef is required")
        tool = loads(self.tool)
        validate_harness("ToolRef", tool)
        if (canonical_bytes(tool) != self.tool or self.operation not in {"apply_patch", "write_file", "edit_file"}
                or self.operation != "apply_patch" and tool["tool_id"] != "native." + self.operation):
            raise ValueError("An exact named patch binding is required")
        validate("common.schema.json", self.implementation_digest, "Hash", version=2)
        validate("common.schema.json", self.handler_key, "Id", version=2)


def _wire(record: ArtifactRecord) -> WireRef:
    return cast(WireRef, asdict(record.reference))


def _record(value: dict[str, Any]) -> ArtifactRecord:
    return ArtifactRecord(value["run_id"], ArtifactRef(**value["reference"]))


def _plan(value: dict[str, Any]) -> FileWritePlan:
    decoded = execution_from_wire("FileWritePlan", value)
    expected = decoded["expected"]
    expected["root_identity"] = FileIdentity(**expected["root_identity"])
    expected["parent_identity"] = FileIdentity(**expected["parent_identity"])
    if expected["identity"] is not None:
        expected["identity"] = FileIdentity(**expected["identity"])
    return FileWritePlan(FileSnapshot(**expected), decoded["after_sha256"], decoded["after_size"])


def retire_patch_plan(tx: SqliteUnitOfWork, call_id: str, *, now: str) -> None:
    """Join terminal call disposition; no synthetic adapter fact or artifact I/O."""
    call = tx.execute("SELECT operation FROM tool_calls WHERE id=?", (call_id,)).fetchone()
    if call is None or call["operation"] != "apply_patch":
        return
    row = tx.execute("SELECT c.*,s.id AS change_set_id,s.status AS change_status FROM tool_calls c "
                     "JOIN change_sets s ON s.call_id=c.id WHERE c.id=?", (call_id,)).fetchone()
    if row is None or row["change_status"] != "planned":
        return
    result = loads(row["result"]) if row["result"] is not None else None
    if row["status"] not in ("cancelled", "denied") or result is None:
        raise AdmissionDenied("PATCH_NOT_STARTED_UNVERIFIED")
    evidence = None
    input_id = None
    if result["kind"] == "not_started":
        evidence = result["evidence_ref"]["artifact_id"]
        code = result["reason_code"]
    else:
        invalidation = tx.execute("SELECT input_id FROM tool_call_input_invalidations WHERE call_id=?", (call_id,)).fetchone()
        if row["reservation_id"] is not None or invalidation is None:
            raise AdmissionDenied("PATCH_NOT_STARTED_UNVERIFIED")
        input_id = invalidation[0]
        code = "CONTEXT_SUPERSEDED"
    for item in tx.execute("SELECT id FROM file_changes WHERE change_set_id=? AND status='planned' ORDER BY ordinal",
                           (row["change_set_id"],)).fetchall():
        tx.execute("UPDATE file_changes SET status='not_applied',evidence_ref=?,error_code=?,not_dispatched_input_id=?,finished_at=? WHERE id=?",
                   (evidence, code, input_id, now, item["id"]))
        _event(tx, row["run_id"], "file_change.updated", {"file_change_id": item["id"],
               "change_set_id": row["change_set_id"], "status": "not_applied"}, now)
    tx.execute("UPDATE change_sets SET status='failed',finished_at=? WHERE id=?", (now, row["change_set_id"]))
    _event(tx, row["run_id"], "change_set.updated", {"change_set_id": row["change_set_id"], "call_id": call_id, "status": "failed"}, now)


class PatchJournal:
    """Injected only by trusted composition; never an HTTP execution capability.

    The common Gateway owns call/reservation/outcome and worker draining. This
    extension adds file evidence, consumed-approval validation and ordered writes.
    """

    def __init__(self, scheduler: RunScheduler, runs: RunService, metadata: SqliteToolMetadata,
                 store: LocalArtifactStore, *, binding: NativePatchBinding,
                 additional_bindings: tuple[NativePatchBinding, ...] = ()) -> None:
        self.scheduler, self.runs, self.metadata, self.store = scheduler, runs, metadata, store
        self.database = scheduler.database
        self.registry = SqliteArtifactRegistry(self.database)
        self.binding = binding
        if (type(additional_bindings) is not tuple or len(additional_bindings) > 127
                or any(type(item) is not NativePatchBinding for item in (binding, *additional_bindings))):
            raise ValueError("Bounded trusted patch bindings are required")
        self.bindings = (binding, *additional_bindings)
        self.protection = scheduler.protection
        self._bindings = {item.tool: item for item in self.bindings}
        if len(self._bindings) != len(self.bindings):
            raise ValueError("Duplicate patch bindings")

    def accepts(self, tool: ToolRef) -> bool:
        return canonical_bytes(tool) in self._bindings

    def prepare(self, identity: GraphIdentity, call_id: str, tool: ToolRef, arguments: dict[str, Any], *,
                based_input_seq: int, context_revision: int, source_ref: WireRef) -> dict[str, Any]:
        validate("common.schema.json", call_id, "Id", version=2)
        validate_harness("ToolRef", tool)
        validate_harness("ArtifactRef", source_ref)
        binding = self._bindings.get(canonical_bytes(tool))
        if binding is None:
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        for counter in (based_input_seq, context_revision):
            if type(counter) is not int or not 0 <= counter <= 9007199254740991:
                raise ValueError("Patch basis requires integer counters")
        arguments = loads(canonical_bytes(arguments, 1048576))
        if binding.operation == "apply_patch":
            validate_tool_arguments("apply_patch", 1, arguments)
        if "reverts_change_set_id" in arguments:
            raise AdmissionDenied("PATCH_REVERT_UNAVAILABLE")
        config = self.runs.configuration(identity.run_id)
        if (config["permission_preset"] != "ask" or config["execution_policy"]["rule_version"] not in {"approved-patch-v1", "approved-process-v1"}
                or config["execution_policy"]["side_effects"] != "approval_required"
                or "workspace_write" not in config["capabilities"]):
            raise AdmissionDenied("POLICY_CHANGED")
        registry = ToolRegistry(self.metadata.read_artifact, self.metadata.availability)
        registry.register(tool)
        definition = registry.resolve(config["catalog"], tool)
        if (definition["recovery_class"] != "verifiable_write" or definition["cancellation"] != "cooperative"
                or definition["origin"] != {"kind": "native", "handler_key": binding.handler_key,
                                            "implementation_digest": binding.implementation_digest}):
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        registry.schemas.validate(definition["input_schema"], arguments, definition["limits"]["max_argument_bytes"])
        paths = ([item["path"] for item in arguments["operations"]] if binding.operation == "apply_patch"
                 else [arguments["path"]])
        if any(not is_permitted_workspace_path(path) for path in paths):
            raise AdmissionDenied("FILE_ACCESS_DENIED")
        if len(paths) > definition["limits"]["max_items"]:
            raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
        root, data = PureWindowsPath(config["canonical_root"]), PureWindowsPath(self.database.path.parent)
        if root == data or root in data.parents or data in root.parents:
            raise AdmissionDenied("CONTROL_DATA_WORKSPACE_OVERLAP")
        self.store.read_internal(ArtifactRef(**source_ref), run_id=identity.run_id)
        if source_ref["classification"] != "restricted_raw":
            raise AdmissionDenied("TOOL_SOURCE_INVALID")
        request = {"identity": asdict(identity), "call_id": call_id, "tool": tool, "arguments": arguments,
                   "operation": "apply_patch", "based_input_seq": based_input_seq,
                   "context_revision": context_revision, "source_ref": source_ref}
        if binding.operation != "apply_patch":
            request["patch_operation"] = binding.operation
            request["patch_profile"] = "exact-text-images-v1"
        with self.database.snapshot() as connection:
            prior = connection.execute("SELECT request FROM tool_calls WHERE id=?", (call_id,)).fetchone()
        if prior is not None:
            stored = loads(prior["request"])
            if {key: value for key, value in stored.items() if key != "patch_manifest"} != request:
                raise IdempotencyConflict("Patch call is bound to another plan")
            self.store.read_internal(ArtifactRef(**stored["patch_manifest"]), run_id=identity.run_id)
            return {"request": stored, "definition": definition, "config": config}
        self.scheduler._ready()
        with self.database.transaction() as tx:
            self.scheduler._admit(tx, identity)
        workspace = WindowsWorkspace(config["canonical_root"])
        if f"{workspace.root_identity.volume}:{workspace.root_identity.file_id}" != config["root_identity"]:
            raise AdmissionDenied("WORKSPACE_IDENTITY_CHANGED")
        maximum = min(8 * 1024 * 1024, definition["limits"]["max_artifact_bytes"])
        if binding.operation == "apply_patch":
            prepared = PatchPreflight(workspace, lambda path, operation: path in paths and is_permitted_workspace_path(path),
                self.scheduler._ready, max_file_bytes=maximum).prepare(arguments)
        else:
            preflight = TextWritePreflight(workspace, lambda path, operation: path in paths and is_permitted_workspace_path(path),
                self.scheduler._ready, max_file_bytes=maximum, max_total_image_bytes=maximum * 2)
            prepared = (preflight.write_file(arguments) if binding.operation == "write_file"
                        else preflight.edit_file(arguments))
        records: list[tuple[ArtifactRecord, str]] = []
        files = []
        for item in prepared.files:
            before = None if item.before.content is None else self.store.publish_raw(identity.run_id, item.before.content)
            after = None if item.after is None else self.store.publish_raw(identity.run_id, item.after)
            if before is not None:
                records.append((before, "file_before_image"))
            if after is not None:
                records.append((after, "file_after_image"))
            files.append({"id": "file_change_" + uuid4().hex, "operation": item.operation,
                          "plan": execution_to_wire("FileWritePlan", item.plan),
                          "before_ref": None if before is None else _wire(before),
                          "after_ref": None if after is None else _wire(after)})
        manifest = {"change_set_id": "change_set_" + uuid4().hex, "call_id": call_id,
                    "identity": asdict(identity), "arguments_hash": digest(arguments),
                    "root_identity": config["root_identity"], "execution_policy_digest": config["execution_policy_digest"],
                    "coverage": {"scope": "patch_targets", "repository_complete": False, "git": "not_observed"},
                    "files": files}
        if binding.operation != "apply_patch":
            manifest["preflight"] = {"operation": binding.operation, "profile": "exact-text-images-v1",
                "schema_version": 1,
                "expected_matches": arguments.get("expected_matches", 1) if binding.operation == "edit_file" else None}
        publication = self.store.publish_raw(identity.run_id, canonical_bytes(manifest))
        records.append((publication, "patch_manifest"))
        request["patch_manifest"] = _wire(publication)
        return {"request": request, "definition": definition, "config": config,
                "patch_publications": [{"record": asdict(record), "kind": kind} for record, kind in records],
                "patch_manifest": manifest}

    def register_plan(self, tx: SqliteUnitOfWork, doc: dict[str, Any]) -> None:
        request = doc["request"]
        existing = tx.execute("SELECT manifest_ref FROM change_sets WHERE call_id=?", (request["call_id"],)).fetchone()
        if existing is not None:
            if existing[0] != request["patch_manifest"]["artifact_id"]:
                raise AdmissionDenied("PATCH_PLAN_CONFLICT")
            return
        manifest = doc["patch_manifest"]
        if digest(manifest) != request["patch_manifest"]["sha256"]:
            raise AdmissionDenied("PATCH_PLAN_CONFLICT")
        now = _stamp(self.scheduler.clock())
        for publication in doc["patch_publications"]:
            self.registry.register(tx, _record(publication["record"]), kind=publication["kind"], created_at=now)
        change_set = manifest["change_set_id"]
        tx.execute("INSERT INTO change_sets VALUES (?,?,?,?,?,'planned',?,NULL)",
                   (change_set, request["call_id"], request["identity"]["run_id"], request["patch_manifest"]["artifact_id"],
                    request["patch_manifest"]["sha256"], now))
        for ordinal, item in enumerate(manifest["files"]):
            tx.execute("INSERT INTO file_changes (id,change_set_id,ordinal,path,operation,plan,before_ref,after_ref,status) "
                       "VALUES (?,?,?,?,?,?,?,?,'planned')", (item["id"], change_set, ordinal,
                        item["plan"]["expected"]["path"], item["operation"], canonical_bytes(item["plan"]).decode(),
                        None if item["before_ref"] is None else item["before_ref"]["artifact_id"],
                        None if item["after_ref"] is None else item["after_ref"]["artifact_id"]))
        _event(tx, request["identity"]["run_id"], "change_set.updated",
               {"change_set_id": change_set, "call_id": request["call_id"], "status": "planned"}, now)

    def stage_approval(self, human: HumanWaitService, identity: GraphIdentity, call_id: str, *,
                       request_id: str, review: dict[str, Any], expires_at: str | None = None) -> WaitRequest:
        with self.database.snapshot() as connection:
            call = connection.execute("SELECT c.* FROM tool_calls c JOIN change_sets s ON s.call_id=c.id WHERE c.id=?", (call_id,)).fetchone()
        if call is None or call["status"] != "planned" or loads(call["request"])["identity"] != asdict(identity):
            raise AdmissionDenied("PATCH_PLAN_REQUIRED")
        arguments = self.registry.get_artifact(call["arguments_artifact_id"])
        if arguments is None:
            raise AdmissionDenied("PATCH_PLAN_REQUIRED")
        request = loads(call["request"])
        self._review(review, request, self.runs.configuration(identity.run_id))
        return human.stage_approval(identity, request_id=request_id, call_id=call_id,
            arguments_ref=arguments.reference, review=review, based_input_seq=call["based_input_seq"],
            context_revision=call["context_revision"], expires_at=expires_at)

    @staticmethod
    def approval_details(request: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
        """Named operation and exact paths for the original approval producer."""
        operation = request.get("patch_operation", "apply_patch")
        if operation not in {"apply_patch", "write_file", "edit_file"} or request["operation"] != "apply_patch":
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        arguments = request["arguments"]
        paths = tuple(item["path"] for item in arguments["operations"]) if operation == "apply_patch" else (arguments["path"],)
        return operation, paths

    @staticmethod
    def _review(review: dict[str, Any], request: dict[str, Any], config: dict[str, Any]) -> None:
        validate("../approval-v2/approval.schema.json", review, "ApprovalReview", version=2)
        operation, paths = PatchJournal.approval_details(request)
        version = 1 if "patch_operation" not in request else request["tool"]["version"]
        if (review["tool_name"] != operation or review["tool_version"] != version or review["cwd"] != "."
                or review["arguments_hash"] != digest(request["arguments"])
                or review["execution_policy_digest"] != config["execution_policy_digest"]
                or len(review["permissions"]) != 1 or review["permissions"][0]["capability"] != "filesystem_write"
                or review["permissions"][0]["scope"] != "paths" or review["permissions"][0]["paths"] != list(paths)):
            raise AdmissionDenied("APPROVAL_REVIEW_MISMATCH")

    def require_approval(self, tx: SqliteUnitOfWork, doc: dict[str, Any]) -> None:
        request = doc["request"]
        row = tx.execute("SELECT a.*,p.arguments_ref,p.review,p.request,p.binding_hash,p.expires_at,"
                         "i.id AS intent_id,i.kind AS intent_kind,i.status AS intent_status,i.payload,i.dispatch_segment_id,"
                         "g.status AS segment_status,g.operation AS segment_operation "
                         "FROM approvals a JOIN human_proposals p USING(request_id) "
                         "LEFT JOIN human_resume_intents i ON i.approval_id=a.id LEFT JOIN graph_segments g ON g.id=i.dispatch_segment_id "
                         "WHERE a.call_id=? AND a.run_id=? ORDER BY a.revision DESC LIMIT 1",
                         (request["call_id"], request["identity"]["run_id"])).fetchone()
        call = tx.execute("SELECT * FROM tool_calls WHERE id=?", (request["call_id"],)).fetchone()
        if (row is None or call is None or row["execution_epoch"] != request["identity"]["execution_epoch"]
                or row["status"] != "approved" or row["decision"] != "approve" or row["settled"] != 1
                or row["intent_kind"] != "decision" or row["intent_status"] != "settled"
                or row["segment_status"] != "settled" or row["segment_operation"] != "resume"
                or row["confirmed_segment_id"] != row["dispatch_segment_id"]
                or row["arguments_ref"] != call["arguments_artifact_id"]
                or loads(row["payload"]) != {"decision": "approve", "binding_hash": row["binding_hash"]}
                or row["expires_at"] is not None and self.scheduler.clock() >= datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))):
            raise AdmissionDenied("PATCH_APPROVAL_NOT_CONSUMED")
        original = loads(row["request"])
        if (original["based_input_seq"], original["context_revision"]) != (request["based_input_seq"], request["context_revision"]):
            raise AdmissionDenied("CONTEXT_SUPERSEDED")
        self._review(loads(row["review"]), request, doc["config"])
        tx.execute("INSERT INTO patch_authorizations VALUES (?,?,?,?,?,?)",
                   (request["call_id"], row["id"], row["revision"], row["binding_hash"], row["intent_id"], _stamp(self.scheduler.clock())))

    def _running(self, tx: SqliteUnitOfWork, doc: dict[str, Any]) -> sqlite3.Row:
        request, config = doc["request"], doc["config"]
        self.scheduler.lease.require_held()
        if self.scheduler.health.snapshot().status != "healthy":
            raise AdmissionDenied("BACKEND_NOT_READY")
        row = tx.execute("SELECT c.*,r.status AS run_status,r.worker_id AS current_worker,r.execution_epoch AS current_epoch,"
                         "r.cancel_requested_at,r.stop_reason FROM tool_calls c JOIN runs r ON r.id=c.run_id WHERE c.id=?",
                         (request["call_id"],)).fetchone()
        if (row is None or row["status"] != "started" or row["reservation_id"] is None
                or row["request_hash"] != digest(request) or row["current_epoch"] != request["identity"]["execution_epoch"]
                or row["current_worker"] != self.scheduler.worker_id or row["run_status"] != "running"
                or row["cancel_requested_at"] is not None or row["stop_reason"] is not None
                or not tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                                  (row["run_id"], config["workspace_id"])).fetchone()):
            raise AdmissionDenied("RUN_STOPPING")
        try:
            read_run_limits(tx, row["run_id"]).require_time(self.scheduler.clock())
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("PATCH_STORAGE_UNAVAILABLE")
            raise
        return cast(sqlite3.Row, row)

    def _event(self, tx: SqliteUnitOfWork, doc: dict[str, Any], item: dict[str, Any], status: str) -> None:
        payload = {"file_change_id": item["id"], "change_set_id": item["change_set_id"], "status": status}
        run_id = doc["request"]["identity"]["run_id"]
        tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (run_id,))
        _event(tx, run_id, "file_change.updated", payload, _stamp(self.scheduler.clock()))

    def _begin(self, doc: dict[str, Any], item: dict[str, Any], control: ExecutionControl) -> None:
        control.check()
        with self.database.transaction() as tx:
            self._running(tx, doc)
            changed = tx.execute("UPDATE file_changes SET status='started',started_at=? WHERE id=? AND status='planned'",
                                 (_stamp(self.scheduler.clock()), item["id"]))
            if changed.rowcount != 1:
                raise AdmissionDenied("FILE_STEP_UNSETTLED")
            self._event(tx, doc, item, "started")
            tx.commit()

    def _finish_file(self, doc: dict[str, Any], item: dict[str, Any], *, status: str,
                     result: FileWriteResult | None, code: str | None) -> None:
        run_id = doc["request"]["identity"]["run_id"]
        value = {"file_change_id": item["id"], "status": status, "error_code": code,
                 "result": None if result is None else execution_to_wire("FileWriteResult", result),
                 "reason": ("adapter_observation" if result is not None else
                            "runtime_not_dispatched" if status == "not_applied" else "adapter_result_unverified")}
        evidence = self.store.publish_raw(run_id, canonical_bytes(value))
        with self.database.transaction() as tx:
            self.scheduler.lease.require_held()
            call = tx.execute("SELECT request_hash,status FROM tool_calls WHERE id=?", (doc["request"]["call_id"],)).fetchone()
            if call is None or call["request_hash"] != digest(doc["request"]) or call["status"] != "started":
                raise AdmissionDenied("TOOL_CALL_CONFLICT")
            self.registry.register(tx, evidence, kind="file_write_evidence", created_at=_stamp(self.scheduler.clock()))
            changed = tx.execute("UPDATE file_changes SET status=?,evidence_ref=?,error_code=?,finished_at=? "
                                 "WHERE id=? AND status=?", (status, evidence.reference.artifact_id, code,
                                  _stamp(self.scheduler.clock()), item["id"], item["status"]))
            if changed.rowcount != 1:
                raise AdmissionDenied("FILE_STEP_CONFLICT")
            self._event(tx, doc, item, status)
            tx.commit()

    def execute(self, doc: dict[str, Any], control: ExecutionControl,
                put: Callable[[bytes, str], WireRef]) -> AdapterResult:
        if self.protection is not None:
            request = doc["request"]
            paths = tuple(item["path"] for item in request["arguments"]["operations"]) if request.get(
                "patch_operation", "apply_patch") == "apply_patch" else (request["arguments"]["path"],)
            self.protection.before(request["identity"]["run_id"], request["call_id"], paths)
        try:
            result = self._execute(doc, control, put)
            return result
        except (sqlite3.DatabaseError, ArtifactError):
            self.scheduler.health.storage_fault("PATCH_STORAGE_UNAVAILABLE")
            raise
        finally:
            if self.protection is not None:
                self.protection.after(doc["request"]["identity"]["run_id"], doc["request"]["call_id"])

    def _execute(self, doc: dict[str, Any], control: ExecutionControl,
                 put: Callable[[bytes, str], WireRef]) -> AdapterResult:
        request = doc["request"]
        manifest = loads(self.store.read_internal(ArtifactRef(**request["patch_manifest"]), run_id=request["identity"]["run_id"]))
        with self.database.transaction() as tx:
            self._running(tx, doc)
            changed = tx.execute("UPDATE change_sets SET status='applying' WHERE call_id=? AND status='planned'",
                                 (request["call_id"],))
            if changed.rowcount != 1:
                raise AdmissionDenied("PATCH_CALL_UNSETTLED")
            _event(tx, request["identity"]["run_id"], "change_set.updated", {"change_set_id": manifest["change_set_id"],
                   "call_id": request["call_id"], "status": "applying"}, _stamp(self.scheduler.clock()))
            tx.commit()
        stop_code: str | None = None
        for file in manifest["files"]:
            with self.database.snapshot() as connection:
                stored = connection.execute("SELECT * FROM file_changes WHERE id=?", (file["id"],)).fetchone()
            if stored is None or stored["status"] != "planned":
                raise AdmissionDenied("FILE_STEP_UNSETTLED")
            item = dict(stored)
            if stop_code is not None:
                self._finish_file(doc, item, status="not_applied", result=None, code=stop_code)
                continue
            plan = _plan(file["plan"])
            if file["before_ref"] is not None:
                self.store.read_internal(ArtifactRef(**file["before_ref"]), run_id=request["identity"]["run_id"])
            after = None if file["after_ref"] is None else self.store.read_internal(
                ArtifactRef(**file["after_ref"]), run_id=request["identity"]["run_id"])
            try:
                self._begin(doc, item, control)
            except (AdmissionDenied, ContractError) as error:
                stop_code = error.code
                self._finish_file(doc, item, status="not_applied", result=None, code=stop_code)
                continue
            item["status"] = "started"
            owner = self

            class Guard:
                used = False

                def verify(self, candidate: FileWritePlan) -> None:
                    if self.used or candidate != plan:
                        raise AdmissionDenied("FILE_WRITE_PLAN_CONFLICT")
                    control.check()
                    with owner.database.transaction() as tx:
                        owner._running(tx, doc)
                        row = tx.execute("SELECT status,plan FROM file_changes WHERE id=?", (item["id"],)).fetchone()
                        if row is None or row["status"] != "started" or loads(row["plan"]) != file["plan"]:
                            raise AdmissionDenied("FILE_INTENT_REQUIRED")
                    self.used = True

            try:
                workspace = WindowsWorkspace(doc["config"]["canonical_root"], write_guard=Guard())
                if workspace.root_identity != plan.expected.root_identity:
                    raise AdmissionDenied("WORKSPACE_IDENTITY_CHANGED")
                result = workspace.write_file(plan.expected, after)
            except (AdmissionDenied, ContractError, WorkspaceError) as error:
                # Known guard failures occur before write_file enters mutation.
                if isinstance(error, (AdmissionDenied, WorkspaceError)) or error.code in ("TOOL_CANCELLED", "TOOL_TIMEOUT"):
                    status, stop_code = "not_applied", error.code
                else:
                    status, stop_code = "unknown", "FILE_RESULT_UNVERIFIED"
                self._finish_file(doc, item, status=status, result=None, code=stop_code)
                continue
            try:
                validate_file_write_binding(file["plan"], execution_to_wire("FileWriteResult", result))
            except ContractError:
                stop_code = "FILE_RESULT_UNVERIFIED"
                self._finish_file(doc, item, status="unknown", result=None, code=stop_code)
                continue
            status = result.status
            self._finish_file(doc, item, status=status, result=result, code=result.error_code)
            if status != "applied":
                stop_code = result.error_code or "PATCH_INCOMPLETE"
        with self.database.snapshot() as connection:
            rows = connection.execute("SELECT id,path,status,evidence_ref,error_code FROM file_changes WHERE change_set_id=? ORDER BY ordinal",
                                      (manifest["change_set_id"],)).fetchall()
        statuses = [row["status"] for row in rows]
        set_status = ("unknown" if "unknown" in statuses else "applied" if all(value == "applied" for value in statuses)
                  else "partial" if "applied" in statuses else "failed")
        with self.database.transaction() as tx:
            tx.execute("UPDATE change_sets SET status=?,finished_at=? WHERE id=? AND status='applying'",
                       (set_status, _stamp(self.scheduler.clock()), manifest["change_set_id"]))
            _event(tx, request["identity"]["run_id"], "change_set.updated", {"change_set_id": manifest["change_set_id"],
                   "call_id": request["call_id"], "status": set_status}, _stamp(self.scheduler.clock()))
            tx.commit()
        summary = {"change_set_id": manifest["change_set_id"], "status": set_status, "files": [dict(row) for row in rows]}
        evidence = put(canonical_bytes(summary), "patch_result_evidence")
        if set_status == "unknown":
            return {"kind": "unknown", "call_id": request["call_id"], "tool": request["tool"],
                    "evidence_ref": evidence, "reason_code": stop_code or "FILE_WRITE_UNKNOWN"}
        outcome = "succeeded" if set_status == "applied" else "cancelled" if stop_code == "TOOL_CANCELLED" else "failed"
        data = put(canonical_bytes({"data": summary, "error_code": stop_code}), "patch_result_data")
        return cast(AdapterResult, {"kind": "completed", "call_id": request["call_id"], "tool": request["tool"],
                    "outcome": outcome, "data_ref": data, "evidence_ref": evidence,
                    "error_code": stop_code, "truncated": False})
