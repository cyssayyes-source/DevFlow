"""Exact approved foreground process specs over the common tool call ledger."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import PureWindowsPath
import sqlite3
import threading
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from contracts.execution_v2 import execution_from_wire, execution_to_wire
from contracts.tools import validate_tool_arguments
from contracts.validation import loads, validate
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.execution.windows import execution_spec_digest
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.approval_display import ApprovalDisplayService
from devflow.runtime.human import HumanWaitService
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import WaitRequest
from devflow.runtime.ports.artifacts import ArtifactError, ArtifactRecord, ArtifactRef
from devflow.runtime.ports.execution import ExecutionBackend, ExecutionError, ExecutionReservation, ExecutionSpec, ExecutionWorkspace, ReservationVerifier
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.ports.tools import AdapterResult, ArtifactRef as WireRef, ToolRef
from devflow.runtime.runs import RunService
from devflow.runtime.run_limits import read_run_limits
from devflow.runtime.scheduler import RunScheduler, _stamp
from devflow.workspaces.policy import is_permitted_workspace_path
from devflow.tools.executor import ExecutionControl
from devflow.tools.process import ForegroundProcessTool
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes, digest, validate_harness

if TYPE_CHECKING:
    from devflow.runtime.validation_records import ValidationJournal


_CAPABILITIES = ("process_tree", "timeout", "bounded_output", "environment_allowlist")


@dataclass(frozen=True, slots=True)
class NativeProcessBinding:
    tool: bytes
    handler_key: str
    implementation_digest: str

    def __post_init__(self) -> None:
        validate_harness("ToolRef", loads(self.tool))
        validate("common.schema.json", self.handler_key, "Id", version=2)
        validate("common.schema.json", self.implementation_digest, "Hash", version=2)


def _wire(record: ArtifactRecord) -> WireRef:
    return cast(WireRef, asdict(record.reference))


def _spec(value: dict[str, Any]) -> ExecutionSpec:
    return ExecutionSpec(**execution_from_wire("ExecutionSpec", value))


class ProcessJournal:
    """The backend factory receives the mandatory committed-reservation verifier.

    This extension owns no second call ledger. The common Gateway owns dispatch,
    active slots and terminal facts; this records the exact process evidence.
    """

    def __init__(self, scheduler: RunScheduler, runs: RunService, metadata: SqliteToolMetadata,
                 store: LocalArtifactStore, *, binding: NativeProcessBinding,
                 backend_factory: Callable[[ReservationVerifier], ExecutionBackend],
                 validation: ValidationJournal | None = None) -> None:
        self.scheduler, self.runs, self.metadata, self.store = scheduler, runs, metadata, store
        self.database, self.binding = scheduler.database, binding
        self.registry = SqliteArtifactRegistry(self.database)
        self.validation = validation
        self.protection = scheduler.protection
        if validation is not None and (validation.scheduler is not scheduler or validation.store is not store):
            raise ValueError("Validation must use this process owner's storage and scheduler")
        self._lock = threading.RLock()
        self._planning_lock = threading.RLock()
        self._controls: dict[str, ExecutionControl] = {}
        self._checks: dict[str, Callable[[SqliteUnitOfWork], None]] = {}
        self._prepared: dict[str, ExecutionWorkspace] = {}
        self.backend = backend_factory(self.verify_reservation)
        self.process = ForegroundProcessTool(self.backend)
        self._environment_digest = self._environment()

    def accepts(self, tool: ToolRef) -> bool:
        return canonical_bytes(tool) == self.binding.tool

    def _environment(self, expected: str | None = None) -> str:
        actual = self.backend.capabilities()
        if (actual.execution_mode != "controlled_local" or not set(_CAPABILITIES) <= set(actual.supported)
                or expected is not None and actual.environment_digest != expected):
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        return actual.environment_digest

    def prepare(self, identity: GraphIdentity, call_id: str, tool: ToolRef, arguments: dict[str, Any], *,
                based_input_seq: int, context_revision: int, source_ref: WireRef,
                validation_request: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.accepts(tool):
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        validate_tool_arguments("execute_process", 1, arguments)
        if arguments["command"]["mode"] != "direct":
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        if not is_permitted_workspace_path(arguments["cwd"]):
            raise AdmissionDenied("FILE_ACCESS_DENIED")
        for name in ("timeout_seconds", "max_output_bytes"):
            if type(arguments[name]) is not int:
                raise AdmissionDenied("PROCESS_LIMIT_INVALID")
        config = self.runs.configuration(identity.run_id)
        policy = config["execution_policy"]
        if (config["permission_preset"] != "ask" or policy["rule_version"] != "approved-process-v1"
                or policy["side_effects"] != "approval_required" or policy["network"] != "unrestricted_local"
                or policy["environment"] != "minimal.v1" or tool not in config.get("process_tools", [])
                or "process_execute" not in config["capabilities"]):
            raise AdmissionDenied("POLICY_CHANGED")
        registry = ToolRegistry(self.metadata.read_artifact, self.metadata.availability)
        registry.register(tool)
        definition = registry.resolve(config["catalog"], tool)
        if (definition["recovery_class"] != "non_replayable" or definition["cancellation"] != "cooperative"
                or definition["origin"] != {"kind": "native", "handler_key": self.binding.handler_key,
                    "implementation_digest": self.binding.implementation_digest}):
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        registry.schemas.validate(definition["input_schema"], arguments, definition["limits"]["max_argument_bytes"])
        if (arguments["timeout_seconds"] * 1000 > definition["limits"]["timeout_ms"]
                or arguments["max_output_bytes"] > definition["limits"]["max_artifact_bytes"]):
            raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
        root, data = PureWindowsPath(config["canonical_root"]), PureWindowsPath(self.database.path.parent)
        if root == data or root in data.parents or data in root.parents:
            raise AdmissionDenied("CONTROL_DATA_WORKSPACE_OVERLAP")
        if source_ref["classification"] != "restricted_raw":
            raise AdmissionDenied("TOOL_SOURCE_INVALID")
        self.store.read_internal(ArtifactRef(**source_ref), run_id=identity.run_id)
        request = {"identity": asdict(identity), "call_id": call_id, "tool": tool, "arguments": arguments,
            "operation": "execute_process", "based_input_seq": based_input_seq,
            "context_revision": context_revision, "source_ref": source_ref}
        if validation_request is not None:
            if self.validation is None:
                raise AdmissionDenied("VALIDATION_CAPABILITY_UNAVAILABLE")
            request["validation_request_hash"] = digest(validation_request["document"])
        with self.database.snapshot() as connection:
            prior = connection.execute("SELECT request FROM tool_calls WHERE id=?", (call_id,)).fetchone()
        if prior is not None:
            stored = loads(prior["request"])
            if {key: value for key, value in stored.items() if key != "process_manifest"} != request:
                raise IdempotencyConflict("Process call is bound to another exact spec")
            manifest = loads(self.store.read_internal(ArtifactRef(**stored["process_manifest"]), run_id=identity.run_id))
            result = {"request": stored, "definition": definition, "config": config, "process_manifest": manifest}
            if validation_request is not None:
                result["validation_request"] = validation_request
            return result
        self.scheduler._ready()
        with self.database.transaction() as tx:
            self.scheduler._admit(tx, identity)
        observed = WindowsWorkspace(config["canonical_root"])
        if f"{observed.root_identity.volume}:{observed.root_identity.file_id}" != config["root_identity"]:
            raise AdmissionDenied("WORKSPACE_IDENTITY_CHANGED")
        environment = self._environment()
        workspace = self.backend.prepare(run_id=identity.run_id, workspace_id=config["workspace_id"],
            run_epoch=identity.execution_epoch, root=config["canonical_root"],
            execution_policy_digest=config["execution_policy_digest"], required_capabilities=_CAPABILITIES)
        try:
            if workspace.environment_digest != environment:
                raise AdmissionDenied("EXECUTION_ENVIRONMENT_CHANGED")
            spec = self.process.prepare(arguments, workspace, call_id=call_id,
                reservation_id="reservation_" + uuid4().hex, environment_profile_ref="minimal.v1")
            manifest = {"spec": execution_to_wire("ExecutionSpec", spec), "spec_digest": execution_spec_digest(spec),
                "workspace": execution_to_wire("ExecutionWorkspace", workspace), "root_identity": config["root_identity"],
                "arguments_hash": digest(arguments), "tool": tool, "environment_digest": environment}
            publication = self.store.publish_raw(identity.run_id, canonical_bytes(manifest))
        except BaseException:
            self.backend.dispose(workspace.execution_workspace_ref)
            raise
        with self._lock:
            self._prepared[workspace.execution_workspace_ref] = workspace
        request["process_manifest"] = _wire(publication)
        result = {"request": request, "definition": definition, "config": config, "process_manifest": manifest,
            "process_publication": asdict(publication)}
        if validation_request is not None:
            result["validation_request"] = validation_request
        return result

    def register_plan(self, tx: SqliteUnitOfWork, doc: dict[str, Any]) -> None:
        request, manifest = doc["request"], doc["process_manifest"]
        prior = tx.execute("SELECT manifest_hash FROM process_plans WHERE call_id=?", (request["call_id"],)).fetchone()
        if prior is not None:
            if prior[0] != request["process_manifest"]["sha256"]:
                raise IdempotencyConflict("Process plan changed")
            if self.validation is not None:
                self.validation.register_request(tx, doc)
            return
        publication = doc["process_publication"]
        record = ArtifactRecord(publication["run_id"], ArtifactRef(**publication["reference"]))
        self.registry.register(tx, record, kind="process_manifest", created_at=_stamp(self.scheduler.clock()))
        tx.execute("INSERT INTO process_plans VALUES (?,?,?,?,?,?,?,?,?,?)", (
            request["call_id"], request["identity"]["run_id"], record.reference.artifact_id, record.reference.sha256,
            manifest["spec"]["reservation_id"], canonical_bytes(manifest["spec"]).decode(), manifest["spec_digest"],
            canonical_bytes(manifest["workspace"]).decode(), manifest["environment_digest"], _stamp(self.scheduler.clock())))
        if self.validation is not None:
            self.validation.register_request(tx, doc)

    @contextmanager
    def planning(self, doc: dict[str, Any]) -> Iterator[None]:
        """Serialize local preparation adoption with failed-publication cleanup."""
        reference = doc["process_manifest"]["workspace"]["execution_workspace_ref"]
        with self._planning_lock:
            with self._lock:
                owned = reference in self._prepared
            if not owned and not self._published_preparation(reference):
                raise AdmissionDenied("PROCESS_PREPARATION_UNAVAILABLE")
            try:
                yield
            except BaseException:
                self.discard_unpublished(doc)
                raise

    def _published_preparation(self, reference: str) -> bool:
        with self.database.snapshot() as connection:
            return connection.execute("SELECT 1 FROM process_plans WHERE "
                "json_extract(workspace,'$.execution_workspace_ref')=?", (reference,)).fetchone() is not None

    def discard_unpublished(self, doc: dict[str, Any]) -> None:
        """Release only this exact local preparation before durable ownership."""
        reference = doc["process_manifest"]["workspace"]["execution_workspace_ref"]
        with self._planning_lock:
            with self._lock:
                owned = reference in self._prepared
            if owned and not self._published_preparation(reference):
                self.abandon_preparation(doc)

    @staticmethod
    def _summary(manifest: dict[str, Any]) -> str:
        environment = cast(str, manifest["environment_digest"])
        spec_digest = cast(str, manifest["spec_digest"])
        return ("Execute the exact foreground command in controlled local mode. Host files and network are not isolated. "
            "Environment minimal.v1 " + environment + "; spec " + spec_digest + ".")

    def stage_approval(self, human: HumanWaitService, display: ApprovalDisplayService, identity: GraphIdentity,
                       call_id: str, *, request_id: str, expires_at: str | None = None) -> WaitRequest:
        with self.database.snapshot() as connection:
            row = connection.execute("SELECT c.*,p.spec,p.workspace,p.environment_digest,p.spec_digest FROM tool_calls c "
                "JOIN process_plans p ON p.call_id=c.id WHERE c.id=?", (call_id,)).fetchone()
        if row is None or row["status"] != "planned" or loads(row["request"])["identity"] != asdict(identity):
            raise AdmissionDenied("PROCESS_PLAN_REQUIRED")
        arguments = self.registry.get_artifact(row["arguments_artifact_id"])
        if arguments is None:
            raise AdmissionDenied("PROCESS_PLAN_REQUIRED")
        prepared = display.prepare(identity.run_id, arguments.reference)
        with self.database.transaction() as tx:
            rendered = display.register(tx, prepared, created_at=_stamp(self.scheduler.clock()))
            tx.commit()
        request = loads(row["request"])
        manifest = {"spec_digest": row["spec_digest"], "environment_digest": row["environment_digest"]}
        review = {"tool_name": "execute_process", "tool_version": 1, "arguments_hash": arguments.reference.sha256,
            "arguments_display": rendered, "cwd": request["arguments"]["cwd"],
            "execution_policy_digest": self.runs.configuration(identity.run_id)["execution_policy_digest"],
            "policy_summary": self._summary(manifest), "redaction_policy_version": prepared.redaction_policy_version,
            "permissions": [{"capability": "process_execute", "scope": "process",
                "description": "Exact approved foreground command; host files and network are not isolated."}]}
        return human.stage_approval(identity, request_id=request_id, call_id=call_id, arguments_ref=arguments.reference,
            review=review, based_input_seq=row["based_input_seq"], context_revision=row["context_revision"], expires_at=expires_at)

    def require_approval(self, tx: SqliteUnitOfWork, doc: dict[str, Any]) -> None:
        request, manifest = doc["request"], doc["process_manifest"]
        self._environment(manifest["environment_digest"])
        with self._lock:
            if manifest["workspace"]["execution_workspace_ref"] not in self._prepared:
                raise AdmissionDenied("PROCESS_PREPARATION_UNAVAILABLE")
        row = tx.execute("SELECT a.*,p.arguments_ref,p.review,p.request,p.binding_hash,p.expires_at,"
            "i.id AS intent_id,i.kind AS intent_kind,i.status AS intent_status,i.payload,i.dispatch_segment_id,"
            "g.status AS segment_status,g.operation AS segment_operation FROM approvals a JOIN human_proposals p USING(request_id) "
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
            raise AdmissionDenied("PROCESS_APPROVAL_NOT_CONSUMED")
        original, review = loads(row["request"]), loads(row["review"])
        if (original["based_input_seq"], original["context_revision"]) != (request["based_input_seq"], request["context_revision"]):
            raise AdmissionDenied("CONTEXT_SUPERSEDED")
        validate("api.schema.json", review, "ApprovalReview", version=2)
        if (review["tool_name"] != "execute_process" or review["tool_version"] != 1
                or review["cwd"] != request["arguments"]["cwd"] or review["arguments_hash"] != digest(request["arguments"])
                or review["execution_policy_digest"] != doc["config"]["execution_policy_digest"]
                or review["policy_summary"] != self._summary(manifest) or len(review["permissions"]) != 1
                or review["permissions"][0]["capability"] != "process_execute" or review["permissions"][0]["scope"] != "process"):
            raise AdmissionDenied("APPROVAL_REVIEW_MISMATCH")
        tx.execute("INSERT INTO process_authorizations VALUES (?,?,?,?,?,?)", (
            request["call_id"], row["id"], row["revision"], row["binding_hash"], row["intent_id"], _stamp(self.scheduler.clock())))

    def verify_reservation(self, reservation: ExecutionReservation) -> bool:
        try:
            self.scheduler.lease.require_held()
            self.scheduler._ready()
            with self._lock:
                control = self._controls.get(reservation.reservation_id)
                check_current = self._checks.get(reservation.reservation_id)
            if control is None or check_current is None:
                return False
            control.check()
            with self.database.transaction() as tx:
                check_current(tx)
            with self.database.snapshot() as connection:
                if self.validation is not None and not self.validation.verify_reservation(connection, reservation):
                    return False
                if self.validation is None and connection.execute(
                    "SELECT 1 FROM validation_requests WHERE call_id=?", (reservation.call_id,)
                ).fetchone() is not None:
                    return False
                row = connection.execute("SELECT c.*,p.spec,p.spec_digest,p.environment_digest,p.workspace,"
                    "r.execution_epoch AS current_epoch,r.worker_id AS current_worker,r.status AS run_status,"
                    "r.cancel_requested_at,r.stop_reason,k.execution_policy_digest AS current_policy "
                    "FROM tool_calls c JOIN process_plans p ON p.call_id=c.id JOIN process_authorizations a ON a.call_id=c.id "
                    "JOIN runs r ON r.id=c.run_id JOIN run_configurations k ON k.run_id=c.run_id "
                    "JOIN workspace_claims w ON w.run_id=r.id AND w.workspace_id=r.workspace_id WHERE c.id=?", (reservation.call_id,)).fetchone()
                if row is not None:
                    read_run_limits(connection, reservation.run_id).require_time(self.scheduler.clock())
            if row is None:
                return False
            spec = _spec(loads(row["spec"]))
            exact = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
                spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
            return (reservation == exact and row["status"] == "started" and row["reservation_id"] == reservation.reservation_id
                and row["environment_digest"] == self._environment_digest
                and row["spec_digest"] == reservation.spec_digest and row["current_policy"] == reservation.execution_policy_digest
                and row["current_epoch"] == reservation.run_epoch and row["current_worker"] == self.scheduler.worker_id
                and row["run_status"] == "running" and row["cancel_requested_at"] is None and row["stop_reason"] is None)
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("PROCESS_STORAGE_UNAVAILABLE")
            return False
        except Exception:
            return False

    async def execute(self, doc: dict[str, Any], control: ExecutionControl,
                      put: Callable[[bytes, str], WireRef],
                      check_current: Callable[[SqliteUnitOfWork], None]) -> AdapterResult:
        request, manifest = doc["request"], doc["process_manifest"]
        self._environment(manifest["environment_digest"])
        spec = _spec(manifest["spec"])
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
            spec.reservation_id, spec.execution_policy_digest, manifest["spec_digest"])
        with self._lock:
            if spec.reservation_id in self._controls:
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            self._controls[spec.reservation_id] = control
            self._checks[spec.reservation_id] = check_current
        if self.protection is not None:
            try:
                self.protection.before(request["identity"]["run_id"], request["call_id"],
                                       (request["arguments"]["cwd"],))
            except BaseException:
                with self._lock:
                    self._controls.pop(spec.reservation_id, None)
                    self._checks.pop(spec.reservation_id, None)
                raise
        try:
            facts = await self.process.execute(spec, reservation, control)
            doc["_physical_facts"] = facts
        finally:
            with self._lock:
                self._controls.pop(spec.reservation_id, None)
                self._checks.pop(spec.reservation_id, None)
            if self.protection is not None:
                self.protection.after(request["identity"]["run_id"], request["call_id"])
        disposed = False
        if facts.outcome != "unknown":
            try:
                self.backend.dispose(spec.execution_workspace_ref)
                disposed = True
                with self._lock:
                    self._prepared.pop(spec.execution_workspace_ref, None)
            except ExecutionError:
                facts = replace(facts, outcome="unknown", error_code="PROCESS_DISPOSAL_UNVERIFIED")
        doc["_effective_facts"] = facts
        try:
            stdout = put(facts.stdout, "process_stdout")
            stderr = put(facts.stderr, "process_stderr")
            observation = None if facts.observation is None else execution_to_wire("ProcessObservation", facts.observation)
            evidence = put(canonical_bytes({"outcome": facts.outcome, "observation": observation,
                "spec_digest": facts.spec_digest, "environment_digest": manifest["environment_digest"],
                "stdout_ref": stdout, "stderr_ref": stderr, "truncated": facts.truncated,
                "error_code": facts.error_code, "disposed": disposed, "observed_at": facts.observed_at}), "process_evidence")
            doc["process_result"] = {"evidence": evidence, "stdout": stdout, "stderr": stderr,
                "observation": observation, "outcome": facts.outcome, "disposed": disposed, "observed_at": facts.observed_at}
            if facts.outcome == "unknown":
                return {"kind": "unknown", "call_id": request["call_id"], "tool": request["tool"],
                    "evidence_ref": evidence, "reason_code": facts.error_code or "EXECUTION_STOP_UNVERIFIED"}
            data = put(canonical_bytes({"data": {"exit_code": facts.observation.exit_code if facts.observation else None,
                "tree_stopped": True, "writers_drained": True, "disposed": True, "stdout_ref": stdout,
                "stderr_ref": stderr, "spec_digest": facts.spec_digest, "environment_digest": manifest["environment_digest"]},
                "error_code": facts.error_code}), "process_data")
            return {"kind": "completed", "call_id": request["call_id"], "tool": request["tool"],
                "outcome": facts.outcome, "data_ref": data, "evidence_ref": evidence,
                "error_code": facts.error_code, "truncated": facts.truncated}
        except (sqlite3.DatabaseError, ArtifactError):
            self.scheduler.health.storage_fault("PROCESS_STORAGE_UNAVAILABLE")
            raise

    def finish(self, tx: SqliteUnitOfWork, doc: dict[str, Any]) -> None:
        facts = doc.get("process_result")
        if facts is None:
            return
        tx.execute("INSERT INTO process_results VALUES (?,?,?,?,?,?,?,?)", (doc["request"]["call_id"],
            facts["evidence"]["artifact_id"], facts["stdout"]["artifact_id"], facts["stderr"]["artifact_id"],
            None if facts["observation"] is None else canonical_bytes(facts["observation"]).decode(),
            facts["outcome"], int(facts["disposed"]), facts["observed_at"]))

    def abandon_preparation(self, doc: dict[str, Any]) -> None:
        """Release an unstarted local workspace, never infer an external outcome."""
        reference = doc["process_manifest"]["workspace"]["execution_workspace_ref"]
        with self._lock:
            owned = reference in self._prepared
        if owned:
            self.backend.dispose(reference)
            with self._lock:
                self._prepared.pop(reference, None)

    def release_unstarted(self, identity: GraphIdentity, call_id: str) -> None:
        """Idempotent post-commit cleanup for denied or superseded planned calls."""
        with self.database.snapshot() as connection:
            row = connection.execute("SELECT c.request,c.status,c.reservation_id,p.workspace FROM tool_calls c "
                "JOIN process_plans p ON p.call_id=c.id WHERE c.id=? AND c.run_id=?",
                (call_id, identity.run_id)).fetchone()
        if (row is None or loads(row["request"])["identity"] != asdict(identity)
                or row["status"] not in {"denied", "cancelled"} or row["reservation_id"] is not None):
            raise AdmissionDenied("PROCESS_NOT_STARTED_UNVERIFIED")
        self.abandon_preparation({"process_manifest": {"workspace": loads(row["workspace"])}})

    def close(self) -> None:
        self.backend.close()
