"""Durable native calls over exact catalog bindings and C's executors."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
import hmac
import math
import secrets
import sqlite3
import threading
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Any, Literal, TypedDict, cast
from uuid import uuid4

from contracts.tools import validate_tool_arguments
from contracts.validation import ContractError, loads, validate
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.infrastructure.workspace.windows import WindowsWorkspace, validate_relative_path
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactError, ArtifactRecord, ArtifactRef
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.ports.tools import (
    AdapterResult, ArtifactRef as WireRef, HookView, ReservedInvocation,
    ToolCatalogSnapshot, ToolHookPort, ToolRef,
)
from devflow.runtime.ports.workspace import WorkspaceError
from devflow.runtime.runs import RunService
from devflow.runtime.run_limits import LimitsReader, RunLimits, read_run_limits
from devflow.runtime.scheduler import RunScheduler, _event, _stamp
from devflow.tools.executor import ExecutionControl, ToolExecutor
from devflow.tools.native_types import NativeObservation
from devflow.tools.readonly import ReadOnlyLimits, ReadOnlyTools
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes, digest, validate_harness

if TYPE_CHECKING:
    from devflow.runtime.observation_gateway import ObservationGateway
    from devflow.runtime.patches import PatchJournal
    from devflow.runtime.processes import ProcessJournal
    from devflow.runtime.validation_records import ValidationRequest


ReadOperation = Literal["list_files", "read_file", "search_text"]
_TERMINAL = frozenset({"succeeded", "failed", "cancelled", "denied", "unknown"})
_FORBIDDEN_PARTS = frozenset({".git", ".ssh", ".aws", ".azure", ".kube", ".codex", ".devflow"})
_SECRET_NAMES = frozenset({"apikey.txt", "credentials", "credentials.json", "secrets.json", "id_rsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc"})


def _wire(record: ArtifactRecord) -> WireRef:
    return cast(WireRef, asdict(record.reference))


def _permitted(path: str) -> bool:
    parts = validate_relative_path(path, directory=True)
    for part in parts:
        name = part.casefold()
        if (name in _FORBIDDEN_PARTS or name in _SECRET_NAMES or name == ".env" or name.startswith(".env.")
                or name.endswith((".pem", ".p12", ".pfx", ".key", ".keystore"))):
            return False
    return True


@dataclass(frozen=True, slots=True)
class NativeReadBinding:
    """Composition-owned binding; exact definitions, never inferred from tool names."""

    tool: bytes
    operation: ReadOperation
    handler_key: str
    implementation_digest: str

    def __post_init__(self) -> None:
        validate_harness("ToolRef", loads(self.tool))
        if self.operation not in ("list_files", "read_file", "search_text"):
            raise ValueError("Only native read observations are supported")
        validate("common.schema.json", self.implementation_digest, "Hash", version=2)


@dataclass(frozen=True, slots=True)
class PreparedToolCall:
    document: bytes
    proof: bytes = field(repr=False)


class NotStartedResult(TypedDict):
    """A-owned disposition, distinct from a validated C adapter output."""

    kind: Literal["not_started"]
    call_id: str
    tool: ToolRef
    status: Literal["denied", "cancelled"]
    reason_code: str
    evidence_ref: WireRef


class InputSupersededResult(TypedDict):
    """Never-started cancellation proved by the atomic input invalidation ledger."""

    kind: Literal["input_superseded"]
    call_id: str
    input_id: str
    reason_code: Literal["superseded_by_input"]


CallResult = AdapterResult | NotStartedResult | InputSupersededResult


@dataclass(slots=True)
class _Dispatch:
    planned: bool = False
    reservation_id: str | None = None
    handler_entered: bool = False


@dataclass(frozen=True, slots=True)
class ToolCallResult:
    call_id: str
    status: str
    result: CallResult
    adopted: bool
    projection_ref: str | None
    observation_id: str | None


class ReadOnlyToolGateway:
    """Only trusted runtime code may construct or invoke this capability.

    Unknown calls retain the active slot. Restart must reconcile them; it never
    repeats their observations. Writes require an explicitly bound patch journal
    and the original approval's confirmed graph consumption.
    """

    def __init__(self, scheduler: RunScheduler, runs: RunService, metadata: SqliteToolMetadata,
                 store: LocalArtifactStore, *, bindings: tuple[NativeReadBinding, ...],
                 hooks: tuple[tuple[str, ToolHookPort], ...] = (),
                 workspace_factory: Callable[[str], WindowsWorkspace] = WindowsWorkspace,
                 patch: PatchJournal | None = None,
                 process: ProcessJournal | None = None,
                 call_check: Callable[[SqliteUnitOfWork, dict[str, Any], bool], None] | None = None,
                 observations: ObservationGateway | None = None) -> None:
        self._scheduler, self._runs, self._metadata, self._store = scheduler, runs, metadata, store
        self._db: SqliteDatabase = scheduler.database
        self._artifacts = SqliteArtifactRegistry(self._db)
        self._key = secrets.token_bytes(32)
        self._bindings = {canonical_bytes(loads(binding.tool)): binding for binding in bindings}
        if len(self._bindings) != len(bindings) or len(bindings) > 128:
            raise ValueError("Duplicate or excessive native bindings")
        if len(hooks) > 16 or len({name for name, _ in hooks}) != len(hooks):
            raise ValueError("Hooks require unique bounded identities")
        for name, _ in hooks:
            validate("common.schema.json", name, "Id", version=2)
        self._hooks, self._workspace_factory = hooks, workspace_factory
        self._tasks: set[asyncio.Task[Any]] = set()
        self._stops: dict[str, threading.Event] = {}
        self._active_request_hashes: dict[str, str] = {}
        self._ownership_lock = threading.RLock()
        self._task_owners: dict[asyncio.Task[Any], GraphIdentity] = {}
        self._call_owners: dict[str, GraphIdentity] = {}
        self._owned_calls: dict[GraphIdentity, set[str]] = {}
        self._dispositions: dict[str, asyncio.Task[ToolCallResult]] = {}
        self._cleanup_pending: set[str] = set()
        self._validation_pending: dict[str, tuple[dict[str, Any], AdapterResult, list[tuple[ArtifactRecord, str]]]] = {}
        self._stopped: set[GraphIdentity] = set()
        self._drained: set[GraphIdentity] = set()
        self._native: dict[tuple[str, str], ReadOnlyTools] = {}
        self._patch = patch
        self._process = process
        self._call_check = call_check
        if observations is not None:
            if (observations.scheduler is not scheduler or observations.runs is not runs
                    or observations.metadata is not metadata or observations.store is not store
                    or observations._workspace_factory is not workspace_factory):
                raise ValueError("Observations require the original Gateway dependencies")
            if (any(observations.accepts(loads(key)) for key in self._bindings)
                    or patch is not None and any(observations.accepts(loads(item.tool)) for item in patch.bindings)
                    or process is not None and observations.accepts(loads(process.binding.tool))):
                raise ValueError("Observation bindings must be distinct")
        self._observations = observations
        if patch is not None and any(patch.accepts(loads(key)) for key in self._bindings):
            raise ValueError("Read and patch bindings must be distinct")
        if process is not None and (any(process.accepts(loads(key)) for key in self._bindings)
                or patch is not None and any(process.accepts(loads(item.tool)) for item in patch.bindings)):
            raise ValueError("Process bindings must be distinct")
        self._closed = False
        scheduler.health.lifecycle.register_execution_owner(self)
        scheduler.health.register_fault_handler(self.stop_all)

    def capture_idle(self) -> None:
        with self._ownership_lock:
            if (any(not task.done() for task in self._tasks) or self._cleanup_pending
                    or self._validation_pending or self._call_owners):
                raise AdmissionDenied("CAPTURE_TOOL_BUSY")

    def _proof(self, document: bytes) -> bytes:
        return hmac.digest(self._key, document, "sha256")

    def _document(self, prepared: PreparedToolCall) -> dict[str, Any]:
        if not isinstance(prepared, PreparedToolCall) or not hmac.compare_digest(self._proof(prepared.document), prepared.proof):
            raise AdmissionDenied("TOOL_PREFLIGHT_REQUIRED")
        return cast(dict[str, Any], loads(prepared.document))

    def prepare(self, identity: GraphIdentity, call_id: str, tool: ToolRef, arguments: dict[str, Any], *,
                based_input_seq: int, context_revision: int, source_ref: WireRef) -> PreparedToolCall:
        """Perform bounded file/schema work before any call reservation transaction."""
        self._require_open(identity)
        validate("common.schema.json", call_id, "Id", version=2)
        validate_harness("ToolRef", tool)
        validate_harness("ArtifactRef", source_ref)
        for value in (based_input_seq, context_revision):
            if type(value) is not int or value < 0:
                raise ValueError("Current input and context counters are required")
        if self._patch is not None and self._patch.accepts(tool):
            document = canonical_bytes(self._patch.prepare(identity, call_id, tool, arguments,
                based_input_seq=based_input_seq, context_revision=context_revision, source_ref=source_ref))
            return PreparedToolCall(document, self._proof(document))
        if self._process is not None and self._process.accepts(tool):
            document = canonical_bytes(self._process.prepare(identity, call_id, tool, arguments,
                based_input_seq=based_input_seq, context_revision=context_revision, source_ref=source_ref))
            return PreparedToolCall(document, self._proof(document))
        if self._observations is not None and self._observations.accepts(tool):
            document = canonical_bytes(self._observations.prepare(identity, call_id, tool, arguments,
                based_input_seq=based_input_seq, context_revision=context_revision, source_ref=source_ref))
            with self._ownership_lock:
                self._require_open(identity)
                self._observations._reserve_capacity(identity, tool)
            return PreparedToolCall(document, self._proof(document))
        binding = self._bindings.get(canonical_bytes(tool))
        if binding is None:
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        config = self._runs.configuration(identity.run_id)
        if config["permission_preset"] != "ask" or config["execution_policy"]["rule_version"] not in {"readonly-v1", "approved-patch-v1", "approved-process-v1"}:
            raise AdmissionDenied("POLICY_CHANGED")
        registry = ToolRegistry(self._metadata.read_artifact, self._metadata.availability)
        registry.register(tool)
        definition = registry.resolve(config["catalog"], tool)
        if (definition["recovery_class"] != "read_only" or definition["origin"] != {
                "kind": "native", "handler_key": binding.handler_key, "implementation_digest": binding.implementation_digest}
                or definition["cancellation"] != "cooperative"):
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        validate_tool_arguments(binding.operation, 1, arguments)
        registry.schemas.validate(definition["input_schema"], arguments, definition["limits"]["max_argument_bytes"])
        # C's frozen native validators also require real Python counters.
        for name in ("start_line", "max_lines", "max_entries", "max_matches"):
            if name in arguments and type(arguments[name]) is not int:
                raise ContractError("Native counters must be integers")
        if any(arguments.get(name, 0) > definition["limits"]["max_items"] for name in ("max_lines", "max_entries", "max_matches")):
            raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
        if not _permitted(arguments["path"]):
            raise AdmissionDenied("FILE_ACCESS_DENIED")
        root = PureWindowsPath(config["canonical_root"])
        data = PureWindowsPath(self._db.path.parent)
        if root == data or root in data.parents or data in root.parents:
            raise AdmissionDenied("CONTROL_DATA_WORKSPACE_OVERLAP")
        workspace = self._workspace_factory(config["canonical_root"])
        if f"{workspace.root_identity.volume}:{workspace.root_identity.file_id}" != config["root_identity"]:
            raise AdmissionDenied("WORKSPACE_IDENTITY_CHANGED")
        self._store.read_internal(ArtifactRef(**source_ref), run_id=identity.run_id)
        if source_ref["classification"] != "restricted_raw":
            raise AdmissionDenied("TOOL_SOURCE_INVALID")
        if definition["limits"]["max_result_bytes"] < 4096:
            raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
        request = {"identity": asdict(identity), "call_id": call_id, "tool": tool, "arguments": arguments,
                   "operation": binding.operation, "based_input_seq": based_input_seq,
                   "context_revision": context_revision, "source_ref": source_ref}
        document = canonical_bytes({"request": request, "definition": definition, "config": config})
        return PreparedToolCall(document, self._proof(document))

    def prepare_validation(self, identity: GraphIdentity, call_id: str, tool: ToolRef,
                           validation: ValidationRequest, *, based_input_seq: int,
                           context_revision: int, source_ref: WireRef,
                           bind_child_environment: bool = False,
                           check_stop: Callable[[], None] | None = None) -> PreparedToolCall:
        """Trusted producer only: fix report identity and argv before approval."""
        self._require_open(identity)
        if self._process is None or self._process.validation is None or not self._process.accepts(tool):
            raise AdmissionDenied("VALIDATION_CAPABILITY_UNAVAILABLE")
        for value in (based_input_seq, context_revision):
            if type(value) is not int or value < 0:
                raise ValueError("Current input and context counters are required")

        def checkpoint() -> None:
            self._require_open(identity)
            if check_stop is not None:
                check_stop()

        arguments, validation_request = self._process.validation.prepare_request(identity, call_id, validation,
            self._runs.configuration(identity.run_id), source_ref, based_input_seq=based_input_seq,
            context_revision=context_revision, bind_child_environment=bind_child_environment,
            check_stop=checkpoint)
        document = canonical_bytes(self._process.prepare(identity, call_id, tool, arguments,
            based_input_seq=based_input_seq, context_revision=context_revision, source_ref=source_ref,
            validation_request=validation_request))
        return PreparedToolCall(document, self._proof(document))

    async def prepare_validation_async(self, identity: GraphIdentity, call_id: str, tool: ToolRef,
                                       validation: ValidationRequest, *, based_input_seq: int,
                                       context_revision: int, source_ref: WireRef) -> PreparedToolCall:
        """Retain preparation and its probe until cancellation has joined cleanup."""
        stop = threading.Event()
        prepared: PreparedToolCall | None = None

        def checkpoint() -> None:
            self._require_open(identity)
            if stop.is_set():
                raise AdmissionDenied("TOOL_LOCAL_STOPPING")

        def work() -> None:
            nonlocal prepared
            checkpoint()
            prepared = self.prepare_validation(identity, call_id, tool, validation,
                based_input_seq=based_input_seq, context_revision=context_revision,
                source_ref=source_ref, bind_child_environment=True, check_stop=checkpoint)
            try:
                checkpoint()
            except BaseException:
                self._discard_unpublished_process(self._document(prepared))
                prepared = None
                raise

        with self._ownership_lock:
            self._require_open(identity)
            task = asyncio.create_task(self._join_validation_worker(work, stop))
            self._tasks.add(task)
            self._task_owners[task] = identity
            self._drained.discard(identity)
        cancelled = False
        cleanup: asyncio.Task[None] | None = None
        try:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    cancelled = True
                    stop.set()
                except Exception:
                    if not cancelled:
                        raise
            if cancelled:
                # A cancellation may arrive just after the worker returned.
                if prepared is not None:
                    cleanup = asyncio.create_task(self._join_validation_worker(
                        lambda: self._discard_unpublished_process(self._document(prepared)), stop))
                    with self._ownership_lock:
                        self._tasks.add(cleanup)
                        self._task_owners[cleanup] = identity
                    while not cleanup.done():
                        try:
                            await asyncio.shield(cleanup)
                        except asyncio.CancelledError:
                            stop.set()
                    cleanup.result()
                failure = task.exception()
                if isinstance(failure, (StorageError, sqlite3.DatabaseError, ArtifactError)):
                    raise failure
                raise asyncio.CancelledError
            task.result()
            assert prepared is not None
            return prepared
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            if self._scheduler.health.snapshot().status != "storage_fault":
                self._scheduler.health.storage_fault("TOOL_STORAGE_UNAVAILABLE")
            self.stop_all()
            raise
        finally:
            with self._ownership_lock:
                self._tasks.discard(task)
                self._task_owners.pop(task, None)
                if cleanup is not None:
                    self._tasks.discard(cleanup)
                    self._task_owners.pop(cleanup, None)

    def _basis(self, tx: SqliteUnitOfWork, doc: dict[str, Any], *, reserved: bool = False) -> sqlite3.Row:
        request, config = doc["request"], doc["config"]
        identity = GraphIdentity(**request["identity"])
        self._require_open(identity)
        if reserved:
            self._scheduler.lease.require_held()
            self._scheduler._authorize_run(tx, identity.run_id)
            if self._scheduler.health.snapshot().status != "healthy":
                raise AdmissionDenied("BACKEND_NOT_READY")
        else:
            self._scheduler._ready()
            self._scheduler._admit(tx, identity)
        row = tx.execute("SELECT * FROM runs WHERE id=?", (identity.run_id,)).fetchone()
        if row is None:
            raise AdmissionDenied("RUN_NOT_READY")
        if reserved:
            claim = tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                               (identity.run_id, config["workspace_id"])).fetchone()
            if (row["execution_epoch"] != identity.execution_epoch or row["worker_id"] != self._scheduler.worker_id
                    or row["graph_thread_id"] != identity.graph_thread_id or claim is None):
                raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
            if row["cancel_requested_at"] is not None or row["stop_reason"] is not None or row["status"] != "running":
                raise AdmissionDenied("RUN_STOPPING")
            self._run_limits(tx, identity.run_id).require_time(self._scheduler.clock())
        if not reserved and (row["received_input_seq"] != row["applied_input_seq"] or row["applied_input_seq"] != request["based_input_seq"]
                or row["context_revision"] != request["context_revision"]
                or row["blocking_approval_id"] is not None or row["blocking_question_id"] is not None):
            raise AdmissionDenied("CONTEXT_SUPERSEDED")
        current = tx.execute("SELECT config_hash,execution_policy_digest FROM run_configurations WHERE run_id=?", (identity.run_id,)).fetchone()
        if current is None or current["config_hash"] != digest(config) or current["execution_policy_digest"] != config["execution_policy_digest"]:
            raise AdmissionDenied("POLICY_CHANGED")
        source = request["source_ref"]
        found = tx.execute("SELECT content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                           (source["artifact_id"], identity.run_id)).fetchone()
        if found is None or tuple(found) != (source["sha256"], source["size_bytes"], source["classification"]):
            raise AdmissionDenied("TOOL_SOURCE_INVALID")
        tool = request["tool"]
        entry = next((item for item in config["tools"] if item["tool"] == tool), None)
        available = tx.execute("SELECT d.tool_ref,a.status,a.revision FROM tool_definitions d JOIN tool_availability a "
                               "USING(tool_id,version,owner_id) WHERE d.tool_id=? AND d.version=? AND d.owner_id=?",
                               (tool["tool_id"], tool["version"], config["catalog_owner_id"])).fetchone()
        if (entry is None or available is None or loads(available["tool_ref"]) != tool
                or available["status"] != "enabled" or available["revision"] != entry["availability_revision"]):
            raise AdmissionDenied("TOOL_AVAILABILITY_CHANGED")
        if self._call_check is not None:
            self._call_check(tx, doc, reserved)
        activity = self._scheduler._activity_for(tx, identity)
        if activity is not None:
            activity.ledger.require_available(tx, identity)
        return cast(sqlite3.Row, row)

    def _run_limits(self, reader: LimitsReader, run_id: str) -> RunLimits:
        try:
            return read_run_limits(reader, run_id)
        except (StorageError, sqlite3.DatabaseError):
            self._scheduler.health.storage_fault("TOOL_STORAGE_UNAVAILABLE")
            self.stop_all()
            raise

    def _register(self, tx: SqliteUnitOfWork, records: list[tuple[ArtifactRecord, str]]) -> None:
        for record, kind in records:
            self._artifacts.register(tx, record, kind=kind, created_at=_stamp(self._scheduler.clock()))

    def _known(self, call_id: str, request_hash: str) -> ToolCallResult | None:
        with self._db.snapshot() as connection:
            row = connection.execute("SELECT * FROM tool_calls WHERE id=?", (call_id,)).fetchone()
            observation = connection.execute("SELECT id FROM tool_observations WHERE call_id=?", (call_id,)).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise IdempotencyConflict("Tool call is bound to another request")
        if row["status"] in _TERMINAL:
            return ToolCallResult(call_id, row["status"], loads(row["result"]), bool(row["adopted"]), row["result_projection_id"],
                                  None if observation is None else observation["id"])
        if row["status"] == "started":
            raise AdmissionDenied("TOOL_CALL_UNSETTLED")
        return None

    def result(self, identity: GraphIdentity, call_id: str) -> ToolCallResult | None:
        """Read durable facts without preparing a new execution or rechecking defaults."""
        validate("common.schema.json", call_id, "Id", version=2)
        with self._db.snapshot() as connection:
            row = connection.execute("SELECT request,request_hash FROM tool_calls WHERE id=?", (call_id,)).fetchone()
        if row is None:
            return None
        if loads(row["request"])["identity"] != asdict(identity):
            raise AdmissionDenied("TOOL_CALL_CONFLICT")
        return self._known(call_id, row["request_hash"])

    async def execute(self, prepared: PreparedToolCall) -> ToolCallResult:
        doc = self._document(prepared)
        request = doc["request"]
        request_hash = digest(request)
        try:
            known = self._known(request["call_id"], request_hash)
        except BaseException:
            self._discard_unpublished_process(doc)
            raise
        if known is not None:
            return known
        identity = GraphIdentity(**request["identity"])
        stop = threading.Event()
        call_id = request["call_id"]
        with self._ownership_lock:
            try:
                self._require_open(identity)
            except AdmissionDenied:
                self._discard_unpublished_process(doc)
                raise
            if call_id in self._stops:
                if self._active_request_hashes[call_id] != request_hash:
                    self._discard_unpublished_process(doc)
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            self._stops[call_id] = stop
            self._call_owners[call_id] = identity
            self._active_request_hashes[call_id] = request_hash
            self._owned_calls.setdefault(identity, set()).add(call_id)
            self._drained.discard(identity)
            task = asyncio.create_task(self._execute(doc, stop))
            self._tasks.add(task)
            self._task_owners[task] = identity
        cancelled = False
        try:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    cancelled = True
                    stop.set()
            result = task.result()
            if cancelled:
                raise asyncio.CancelledError
            return result
        except (sqlite3.DatabaseError, ArtifactError):
            self._scheduler.health.storage_fault("TOOL_STORAGE_UNAVAILABLE")
            self.stop_all()
            raise
        finally:
            with self._ownership_lock:
                self._tasks.discard(task)
                self._task_owners.pop(task, None)
                self._stops.pop(call_id, None)
                self._call_owners.pop(call_id, None)
                self._active_request_hashes.pop(call_id, None)

    def _require_open(self, identity: GraphIdentity) -> None:
        with self._ownership_lock:
            if self._closed or identity in self._stopped:
                raise AdmissionDenied("TOOL_LOCAL_STOPPING")

    def signal_stop(self, identity: GraphIdentity) -> None:
        """Permanently fence new calls and signal only this identity's actual work."""
        with self._ownership_lock:
            self._stopped.add(identity)
            for call_id, owner in self._call_owners.items():
                if owner == identity:
                    self._stops[call_id].set()

    async def drain_run(self, identity: GraphIdentity, timeout: float = 5.0) -> bool:
        return await self._wait_run(identity, timeout, quiescent=False)

    async def wait_quiescent(self, identity: GraphIdentity, timeout: float = 5.0) -> bool:
        return await self._wait_run(identity, timeout, quiescent=True)

    async def _wait_run(self, identity: GraphIdentity, timeout: float, *, quiescent: bool) -> bool:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Invalid tool drain timeout")
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            with self._ownership_lock:
                if (identity in self._stopped) == quiescent:
                    return False
                pending = {task for task, owner in self._task_owners.items() if owner == identity and not task.done()}
            if not pending:
                break
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return False
            await asyncio.wait(pending, timeout=remaining)
        if not quiescent:
            with self._ownership_lock:
                self._drained.add(identity)
        try:
            with self._db.snapshot() as connection:
                self._retirement_facts(connection, identity, quiescent=quiescent)
        except AdmissionDenied:
            with self._ownership_lock:
                self._drained.discard(identity)
            return False
        if not quiescent and self._observations is not None:
            self._observations._retire(identity)
        return True

    def retirement_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        """Inspect this owner's closed gate and original terminal call evidence."""
        return self._retirement_facts(tx, identity)

    def quiescence_check(self, tx: SqliteUnitOfWork | sqlite3.Connection, identity: GraphIdentity) -> dict[str, Any]:
        return self._retirement_facts(tx, identity, quiescent=True)

    def _retirement_facts(self, tx: SqliteUnitOfWork | sqlite3.Connection,
                          identity: GraphIdentity, *, quiescent: bool = False) -> dict[str, Any]:
        self._scheduler.lease.require_held()
        with self._ownership_lock:
            if ((quiescent and (self._closed or identity in self._stopped))
                    or (not quiescent and (identity not in self._stopped or identity not in self._drained))
                    or any(owner == identity and not task.done() for task, owner in self._task_owners.items())):
                raise AdmissionDenied("TOOL_RETIREMENT_UNVERIFIED")
            owned = frozenset(self._owned_calls.get(identity, ()))
            if owned & self._cleanup_pending:
                raise AdmissionDenied("TOOL_RETIREMENT_UNVERIFIED")
        run = tx.execute("SELECT r.graph_thread_id,r.execution_epoch,r.worker_id,c.graph_version,c.state_schema_version "
                         "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if run is None or tuple(run) != (identity.graph_thread_id, identity.execution_epoch, self._scheduler.worker_id,
                                        identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
        rows = tx.execute("SELECT id,execution_epoch,worker_id,request_hash,reservation_id,status,result,result_projection_id,"
                          "adopted,finished_at FROM tool_calls WHERE run_id=? ORDER BY id", (identity.run_id,)).fetchall()
        for row in rows:
            if (quiescent and row["id"] in owned and row["execution_epoch"] == identity.execution_epoch
                    and row["worker_id"] == self._scheduler.worker_id and row["status"] == "planned"
                    and row["reservation_id"] is None and row["result"] is None and row["finished_at"] is None):
                continue
            if (row["id"] not in owned or row["execution_epoch"] != identity.execution_epoch
                    or row["worker_id"] != self._scheduler.worker_id or row["status"] not in _TERMINAL - {"unknown"}
                    or row["result"] is None or row["finished_at"] is None):
                raise AdmissionDenied("TOOL_RETIREMENT_UNVERIFIED")
        return {"identity": asdict(identity), "worker_id": self._scheduler.worker_id,
                "calls": [{**dict(row), "result": None if row["result"] is None else digest(loads(row["result"]))} for row in rows]}

    async def cancel_planned(self, identity: GraphIdentity, call_id: str) -> ToolCallResult:
        """Dispose an owned, unreserved original call without entering its adapter."""
        validate("common.schema.json", call_id, "Id", version=2)
        with self._ownership_lock:
            if identity not in self._stopped or call_id not in self._owned_calls.get(identity, ()):
                raise AdmissionDenied("TOOL_NOT_STARTED_UNVERIFIED")
            if call_id in self._call_owners:
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            task = self._dispositions.get(call_id)
            if task is None:
                task = asyncio.create_task(self._cancel_planned(identity, call_id))
                self._dispositions[call_id] = task
                self._tasks.add(task)
                self._task_owners[task] = identity
                self._drained.discard(identity)

                def done(completed: asyncio.Task[ToolCallResult]) -> None:
                    with self._ownership_lock:
                        self._dispositions.pop(call_id, None)
                        self._task_owners.pop(completed, None)
                        self._tasks.discard(completed)
                    if not completed.cancelled():
                        completed.exception()

                task.add_done_callback(done)
        return await asyncio.shield(task)

    async def _cancel_planned(self, identity: GraphIdentity, call_id: str) -> ToolCallResult:
        self._scheduler.lease.require_held()
        with self._db.snapshot() as connection:
            row = connection.execute("SELECT c.*,k.config_snapshot,r.worker_id AS current_worker,"
                "r.execution_epoch AS current_epoch FROM tool_calls c JOIN runs r ON r.id=c.run_id "
                "JOIN run_configurations k ON k.run_id=c.run_id WHERE c.id=?", (call_id,)).fetchone()
        if (row is None or loads(row["request"])["identity"] != asdict(identity)
                or row["current_worker"] != self._scheduler.worker_id or row["worker_id"] != self._scheduler.worker_id
                or row["current_epoch"] != identity.execution_epoch or row["reservation_id"] is not None
                or row["status"] not in {"planned", "cancelled", "denied"}):
            raise AdmissionDenied("TOOL_NOT_STARTED_UNVERIFIED")
        doc = {"request": loads(row["request"]), "config": loads(row["config_snapshot"])}
        known = self._known(call_id, row["request_hash"])
        if row["operation"] == "execute_process":
            if self._process is None:
                raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
            with self._ownership_lock:
                self._cleanup_pending.add(call_id)
        if known is None:
            evidence = await asyncio.to_thread(self._store.publish_raw, identity.run_id, canonical_bytes({
                "call_id": call_id, "request_hash": row["request_hash"], "reservation_id": None,
                "handler_entered": False, "reason_code": "RUN_STOPPING"}))
            result: NotStartedResult = {"kind": "not_started", "call_id": call_id, "tool": doc["request"]["tool"],
                "status": "cancelled", "reason_code": "RUN_STOPPING", "evidence_ref": _wire(evidence)}
            known = await self._finish(doc, result, [(evidence, "tool_not_started")], not_started=_Dispatch(planned=True))
        if row["operation"] == "execute_process":
            assert self._process is not None
            await asyncio.to_thread(self._process.release_unstarted, identity, call_id)
            with self._ownership_lock:
                self._cleanup_pending.discard(call_id)
        return known

    def stop_all(self) -> None:
        with self._ownership_lock:
            self._closed = True
            self._stopped.update(self._owned_calls)
            self._stopped.update(self._task_owners.values())
            for signal in self._stops.values():
                signal.set()

    async def drain(self) -> bool:
        await asyncio.gather(*(asyncio.shield(task) for task in tuple(self._tasks)), return_exceptions=True)
        return all(task.done() for task in self._tasks)

    def plan(self, prepared: PreparedToolCall) -> ArtifactRecord:
        """Persist a verified proposal before the human wait is prepared."""
        return self._plan(self._document(prepared))

    def _plan(self, doc: dict[str, Any]) -> ArtifactRecord:
        if doc["request"]["operation"] == "execute_process" and self._process is not None:
            with self._process.planning(doc):
                return self._plan_document(doc)
        return self._plan_document(doc)

    def _discard_unpublished_process(self, doc: dict[str, Any]) -> None:
        if doc["request"]["operation"] == "execute_process" and self._process is not None:
            self._process.discard_unpublished(doc)

    def _plan_document(self, doc: dict[str, Any]) -> ArtifactRecord:
        request = doc["request"]
        raw = self._store.publish_raw(request["identity"]["run_id"], canonical_bytes(request["arguments"]))
        now = _stamp(self._scheduler.clock())
        with self._db.transaction() as tx:
            existing = tx.execute("SELECT * FROM tool_calls WHERE id=?", (request["call_id"],)).fetchone()
            if existing is not None:
                if existing["request_hash"] != digest(request):
                    raise IdempotencyConflict("Tool call is bound to another request")
                if existing["status"] != "planned":
                    raise AdmissionDenied("TOOL_CALL_UNSETTLED")
                raw_id = existing["arguments_artifact_id"]
            else:
                self._basis(tx, doc)
                self._register(tx, [(raw, "tool_arguments")])
                tx.execute("INSERT INTO tool_calls (id,run_id,execution_epoch,worker_id,request_hash,request,tool_id,tool_version,tool_ref,"
                           "operation,based_input_seq,context_revision,arguments_artifact_id,source_artifact_id,status,created_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'planned',?)", (
                               request["call_id"], request["identity"]["run_id"], request["identity"]["execution_epoch"], self._scheduler.worker_id,
                               digest(request), canonical_bytes(request).decode(), request["tool"]["tool_id"], request["tool"]["version"],
                               canonical_bytes(request["tool"]).decode(), request["operation"], request["based_input_seq"], request["context_revision"],
                               raw.reference.artifact_id, request["source_ref"]["artifact_id"], now))
                tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (raw.run_id,))
                _event(tx, raw.run_id, "tool.planned", {"call_id": request["call_id"], "tool_name": request["tool"]["tool_id"], "tool_version": request["tool"]["version"],
                       "arguments_hash": raw.reference.sha256, "context_revision": request["context_revision"], "based_input_seq": request["based_input_seq"]}, now)
                raw_id = raw.reference.artifact_id
            if request["operation"] == "apply_patch":
                if self._patch is None or not self._patch.accepts(request["tool"]):
                    raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
                self._patch.register_plan(tx, doc)
            if request["operation"] == "execute_process":
                if self._process is None or not self._process.accepts(request["tool"]):
                    raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
                self._process.register_plan(tx, doc)
            self._require_open(GraphIdentity(**request["identity"]))
            tx.commit()
            with self._ownership_lock:
                self._owned_calls.setdefault(GraphIdentity(**request["identity"]), set()).add(request["call_id"])
        record = self._artifacts.get_artifact(raw_id)
        assert record is not None
        return record

    def _projection(self, source: ArtifactRecord, value: dict[str, Any]) -> ArtifactRecord:
        return self._store.publish_projection(source.run_id, canonical_bytes(value), projection_rule_version=1,
                                               source_artifact_id=source.reference.artifact_id)

    def _audit(self, tx: SqliteUnitOfWork, call_id: str, name: str, phase: str, outcome: str,
               reason: str | None = None, evidence: WireRef | None = None) -> None:
        tx.execute("INSERT INTO tool_hook_audit (call_id,hook_id,phase,outcome,reason_code,evidence_ref,occurred_at) VALUES (?,?,?,?,?,?,?)",
                   (call_id, name, phase, outcome, reason, None if evidence is None else canonical_bytes(evidence).decode(), _stamp(self._scheduler.clock())))

    async def _execute(self, doc: dict[str, Any], stop: threading.Event) -> ToolCallResult:
        dispatch = _Dispatch()
        try:
            return await self._execute_call(doc, stop, dispatch)
        except (AdmissionDenied, WorkspaceError, ContractError) as error:
            validation_call = "validation_request_hash" in doc["request"]
            if validation_call and dispatch.handler_entered:
                raise
            if validation_call and dispatch.reservation_id is not None:
                return await self._not_started(doc, dispatch, error.code)
            known = self._known(doc["request"]["call_id"], digest(doc["request"]))
            if known is not None:
                return known
            if not dispatch.planned or dispatch.handler_entered:
                raise
            return await self._not_started(doc, dispatch, error.code)

    async def _not_started(self, doc: dict[str, Any], dispatch: _Dispatch, code: str) -> ToolCallResult:
        request = doc["request"]
        if request["operation"] == "execute_process" and self._process is not None:
            await asyncio.to_thread(self._process.abandon_preparation, doc)
        status: Literal["denied", "cancelled"] = "cancelled" if dispatch.reservation_id is not None or code in {"TOOL_CANCELLED", "TOOL_LOCAL_STOPPING", "RUN_STOPPING"} else "denied"
        evidence = await asyncio.to_thread(self._store.publish_raw, request["identity"]["run_id"], canonical_bytes({
            "call_id": request["call_id"], "request_hash": digest(request), "reservation_id": dispatch.reservation_id,
            "handler_entered": False, "reason_code": code}))
        result: NotStartedResult = {"kind": "not_started", "call_id": request["call_id"], "tool": request["tool"],
                                   "status": status, "reason_code": code, "evidence_ref": _wire(evidence)}
        finished = await self._finish(doc, result, [(evidence, "tool_not_started")], not_started=dispatch)
        if request["operation"] == "execute_process" and self._process is not None and self._process.validation is not None:
            self._process.validation.discard_unstarted(request["call_id"])
        return finished

    async def _execute_call(self, doc: dict[str, Any], stop: threading.Event, dispatch: _Dispatch) -> ToolCallResult:
        request, config, definition = doc["request"], doc["config"], doc["definition"]
        call_id, run_id = request["call_id"], request["identity"]["run_id"]
        raw = await asyncio.to_thread(self._plan, doc)
        dispatch.planned = True
        projection = await asyncio.to_thread(self._projection, raw, {"call_id": call_id, "operation": request["operation"], "arguments_sha256": raw.reference.sha256})
        with self._db.transaction() as tx:
            row = tx.execute("SELECT arguments_projection_id,status FROM tool_calls WHERE id=?", (call_id,)).fetchone()
            if row is None or row["status"] != "planned":
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            if row[0] is None:
                self._register(tx, [(projection, "tool_arguments_projection")])
                tx.execute("UPDATE tool_calls SET arguments_projection_id=? WHERE id=?", (projection.reference.artifact_id, call_id))
            else:
                existing = self._artifacts.get_artifact(row[0])
                assert existing is not None
                projection = existing
            tx.commit()
        view: HookView = {"run_id": run_id, "call_id": call_id, "tool": request["tool"],
                          "arguments_projection_ref": _wire(projection), "execution_policy_digest": config["execution_policy_digest"]}
        veto: str | None = None
        for name, hook in self._hooks:
            reason: str | None
            evidence: WireRef | None
            try:
                async with asyncio.timeout(5):
                    decision = await hook.before_call(cast(HookView, loads(canonical_bytes(view))))
                validate_harness("HookDecision", decision)
                evidence = decision["evidence_ref"] if decision["kind"] == "veto" else None
                if evidence is not None:
                    await asyncio.to_thread(self._store.read_internal, ArtifactRef(**evidence), run_id=run_id)
                reason = decision["reason_code"] if decision["kind"] == "veto" else None
                outcome: str = decision["kind"]
            except Exception:
                outcome, reason, evidence = "veto", "TOOL_HOOK_FAILED", None
            with self._db.transaction() as tx:
                self._audit(tx, call_id, name, "before", outcome, reason, evidence)
                tx.commit()
            if outcome == "veto":
                veto = reason or "TOOL_HOOK_VETO"
                break
        if veto is not None:
            return await self._not_started(doc, dispatch, veto)
        workspace = await asyncio.to_thread(self._workspace_factory, config["canonical_root"])
        if f"{workspace.root_identity.volume}:{workspace.root_identity.file_id}" != config["root_identity"]:
            raise AdmissionDenied("WORKSPACE_IDENTITY_CHANGED")
        workspace_record = await asyncio.to_thread(self._store.publish_raw, run_id, canonical_bytes({
            "workspace_id": config["workspace_id"], "root_identity": config["root_identity"], "execution_policy_digest": config["execution_policy_digest"]}))
        reservation_id = (doc["process_manifest"]["spec"]["reservation_id"] if request["operation"] == "execute_process"
                          else "reservation_" + uuid4().hex)
        reservation_record = await asyncio.to_thread(self._store.publish_raw, run_id, canonical_bytes({
            "reservation_id": reservation_id, "call_id": call_id, "request_hash": digest(request), "identity": request["identity"]}))
        with self._db.snapshot() as connection:
            deadline = self._run_limits(connection, run_id).invocation_deadline(
                now=self._scheduler.clock(), timeout_ms=definition["limits"]["timeout_ms"])
        invocation: ReservedInvocation = {"run_id": run_id, "workspace_id": config["workspace_id"], "execution_epoch": request["identity"]["execution_epoch"],
            "call_id": call_id, "tool": request["tool"], "arguments_ref": _wire(raw), "arguments_hash": raw.reference.sha256,
            "execution_policy_digest": config["execution_policy_digest"], "execution_workspace_ref": _wire(workspace_record),
            "reservation_ref": _wire(reservation_record), "deadline_at": deadline, "limits": definition["limits"]}
        validate_harness("ReservedInvocation", invocation)
        with self._db.transaction() as tx:
            self._basis(tx, doc)
            if request["operation"] == "apply_patch":
                if self._patch is None:
                    raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
                self._patch.require_approval(tx, doc)
            if request["operation"] == "execute_process":
                if self._process is None:
                    raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
                self._process.require_approval(tx, doc)
            if stop.is_set():
                raise AdmissionDenied("TOOL_CANCELLED")
            if tx.execute("SELECT 1 FROM tool_calls WHERE run_id=? AND status IN ('started','unknown')", (run_id,)).fetchone():
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            activity = self._scheduler._activity_for(tx, GraphIdentity(**request["identity"]))
            if activity is not None:
                activity.before_reservation(tx, GraphIdentity(**request["identity"]))
            self._register(tx, [(workspace_record, "tool_workspace"), (reservation_record, "tool_reservation")])
            changed = tx.execute("UPDATE tool_calls SET status='started',reservation_id=?,invocation=?,started_at=? WHERE id=? AND status='planned'",
                                 (reservation_id, canonical_bytes(invocation).decode(), _stamp(self._scheduler.clock()), call_id))
            if changed.rowcount != 1:
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (run_id,))
            _event(tx, run_id, "tool.started", {"call_id": call_id, "execution_epoch": invocation["execution_epoch"]}, _stamp(self._scheduler.clock()))
            self._require_open(GraphIdentity(**request["identity"]))
            tx.commit()
        dispatch.reservation_id = reservation_id
        if request["operation"] == "execute_process" and self._process is not None and self._process.validation is not None:
            from devflow.runtime.ports.validation_facts import ValidationFactsError

            validation = self._process.validation
            backend = self._process.backend

            def before_capture(tx: SqliteUnitOfWork) -> None:
                self._basis(tx, doc, reserved=True)

            def check_capture_stop() -> None:
                if stop.is_set():
                    raise AdmissionDenied("TOOL_CANCELLED")

            try:
                await self._join_validation_worker(lambda: validation.capture_before(
                    doc, backend.capabilities(), before_capture, check_capture_stop), stop)
            except ValidationFactsError as error:
                raise AdmissionDenied(error.code) from error
        pending: dict[str, tuple[ArtifactRecord, bytes, str]] = {}

        def put(content: bytes, kind: str) -> WireRef:
            if len(content) > definition["limits"]["max_artifact_bytes"]:
                raise ContractError("Tool evidence exceeds its byte limit", "TOOL_PAYLOAD_TOO_LARGE")
            record = self._store.publish_raw(run_id, content)
            pending[record.reference.artifact_id] = (record, content, kind)
            return _wire(record)

        def read(ref: WireRef, maximum: int) -> bytes:
            staged = pending.get(ref["artifact_id"])
            if staged is not None:
                if _wire(staged[0]) != ref or len(staged[1]) > maximum:
                    raise ContractError("Staged artifact binding mismatch")
                return staged[1]
            return self._store.read_internal(ArtifactRef(**ref), run_id=run_id)

        gateway = self

        class Gate:
            claimed = False

            def claim(self, candidate: ReservedInvocation) -> bool:
                if self.claimed or candidate != invocation or self.stopped(candidate):
                    return False
                with gateway._db.transaction() as tx:
                    gateway._basis(tx, doc, reserved=True)
                    row = tx.execute("SELECT invocation,status FROM tool_calls WHERE id=?", (call_id,)).fetchone()
                    valid = row is not None and row["status"] == "started" and loads(row["invocation"]) == candidate
                self.claimed = valid
                return valid

            def stopped(self, candidate: ReservedInvocation) -> bool:
                if stop.is_set():
                    return True
                try:
                    gateway._scheduler.lease.require_held()
                    if gateway._scheduler.health.snapshot().status != "healthy":
                        return True
                    with gateway._db.snapshot() as connection:
                        row = connection.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
                    return row is None or row["execution_epoch"] != invocation["execution_epoch"] or row["worker_id"] != gateway._scheduler.worker_id or row["cancel_requested_at"] is not None or row["status"] != "running" or row["stop_reason"] is not None
                except Exception:
                    return True

        def observe(control: ExecutionControl) -> NativeObservation:
            if request["operation"] == "observe":
                if self._observations is None:
                    raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
                return self._observations.observe(doc, workspace, control)
            scope = request["arguments"]["path"]

            def guard(path: str, operation: Literal["list", "read"]) -> bool:
                control.check()
                if not _permitted(path):
                    return False
                if request["operation"] == "read_file":
                    return path == scope and operation == "read"
                return scope == "." or path == scope or path.startswith(scope + "/")

            key = (run_id, request["operation"])
            native = self._native.get(key)
            if native is None:
                if len(self._native) >= 1024:
                    raise AdmissionDenied("EXECUTION_CAPACITY")
                native = ReadOnlyTools(workspace, access_guard=guard, checkpoint=control.check,
                                       limits=ReadOnlyLimits(max_result_bytes=min(220000, definition["limits"]["max_result_bytes"])))
                self._native[key] = native
            else:
                # A single durable active-call slot serializes this Run's access.
                # Retain C's cursor key while replacing per-invocation authority.
                native.workspace, native.access_guard, native.checkpoint = workspace, guard, control.check
            return cast(NativeObservation, getattr(native, request["operation"])(request["arguments"]))

        async def handler(invocation: ReservedInvocation, arguments: Any, control: ExecutionControl) -> AdapterResult:
            dispatch.handler_entered = True
            if request["operation"] == "execute_process":
                if self._process is None or not self._process.accepts(request["tool"]):
                    raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
                def check_process(tx: SqliteUnitOfWork) -> None:
                    self._basis(tx, doc, reserved=True)

                return await self._process.execute(doc, control, put, check_process)
            if request["operation"] == "apply_patch":
                if self._patch is None or not self._patch.accepts(request["tool"]):
                    raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
                patch_work = asyncio.create_task(asyncio.to_thread(self._patch.execute, doc, control, put))
                while not patch_work.done():
                    try:
                        await asyncio.shield(patch_work)
                    except asyncio.CancelledError:
                        stop.set()
                return patch_work.result()
            if (request["operation"] == "observe" and self._observations is not None
                    and self._observations._binding(request["tool"]).async_dispatch):
                def authorize_observation() -> None:
                    with self._db.transaction() as tx:
                        self._basis(tx, doc, reserved=True)

                work = asyncio.create_task(self._observations.observe_async(doc, workspace, control,
                    authorize=authorize_observation, invocation=invocation))
            else:
                work = asyncio.create_task(asyncio.to_thread(observe, control))
            cancelled = False
            while not work.done():
                try:
                    await asyncio.shield(work)
                except asyncio.CancelledError:
                    cancelled = True
                    stop.set()
                except (WorkspaceError, ContractError):
                    break
            try:
                observation = work.result()
            except (WorkspaceError, ContractError) as error:
                return self._failure(request, "cancelled" if error.code == "TOOL_CANCELLED" else "failed", error.code, put=put)
            if cancelled:
                return self._failure(request, "cancelled", "TOOL_CANCELLED", put=put)
            if type(observation.data) is not dict:
                raise ContractError("Successful native observation requires data")
            native_schema = {"list_files": "ListFilesData", "read_file": "ReadFileData", "search_text": "SearchTextData"}
            if request["operation"] == "observe":
                if self._observations is None:
                    raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
                self._observations.validate_result(doc, observation)
            else:
                validate("tools.schema.json", observation.data, native_schema[request["operation"]])
            data = await asyncio.to_thread(put, canonical_bytes({"data": observation.data, "error_code": None}), "tool_data")
            evidence = await asyncio.to_thread(put, canonical_bytes(observation.evidence), "tool_evidence")
            return {"kind": "completed", "call_id": call_id, "tool": request["tool"], "outcome": "succeeded",
                    "data_ref": data, "evidence_ref": evidence, "error_code": None, "truncated": observation.truncated}

        registry = ToolRegistry(self._metadata.read_artifact, self._metadata.availability)
        await asyncio.to_thread(registry.register, request["tool"])
        executor = ToolExecutor(registry, read, Gate(), lambda candidate, reason, value: put(canonical_bytes({"call_id": call_id, "reason_code": reason}), "tool_unknown"),
                                execution_mode="controlled_local", capabilities=frozenset(config["capabilities"]))
        executor.register_handler(definition["origin"]["handler_key"], definition["origin"]["implementation_digest"], handler)
        try:
            # C performs synchronous schema/artifact reads before the handler.
            # Keep that entire adapter invocation off the application's loop.
            result = await asyncio.to_thread(lambda: asyncio.run(executor.execute(cast(ToolCatalogSnapshot, config["catalog"]), invocation)))
        except (sqlite3.DatabaseError, ArtifactError):
            raise
        except Exception as error:
            if not dispatch.handler_entered:
                code = error.code if isinstance(error, (AdmissionDenied, WorkspaceError, ContractError)) else "TOOL_DISPATCH_REJECTED"
                return await self._not_started(doc, dispatch, code)
            evidence = await asyncio.to_thread(put, canonical_bytes({"call_id": call_id, "reason_code": "TOOL_DISPATCH_UNVERIFIED"}), "tool_unknown")
            result = {"kind": "unknown", "call_id": call_id, "tool": request["tool"], "evidence_ref": evidence, "reason_code": "TOOL_DISPATCH_UNVERIFIED"}
        records = [(item[0], item[2]) for item in pending.values()]
        if request.get("validation_request_hash") is not None:
            with self._ownership_lock:
                self._validation_pending[call_id] = (doc, result, records)
            finished = await self._settle_validation(doc, result, records, stop)
        else:
            finished = await self._finish(doc, result, records)
        assert finished.projection_ref is not None
        projection_record = self._artifacts.get_artifact(finished.projection_ref)
        assert projection_record is not None
        for name, hook in self._hooks:
            try:
                async with asyncio.timeout(5):
                    await hook.after_call(cast(HookView, loads(canonical_bytes(view))), _wire(projection_record))
                outcome, reason = "completed", None
            except Exception:
                outcome, reason = "failed", "TOOL_AFTER_HOOK_FAILED"
            with self._db.transaction() as tx:
                self._audit(tx, call_id, name, "after", outcome, reason)
                tx.commit()
        return finished

    @staticmethod
    async def _join_validation_worker(work: Callable[[], None], stop: threading.Event) -> None:
        worker = asyncio.create_task(asyncio.to_thread(work))
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                stop.set()
        worker.result()

    async def _settle_validation(self, doc: dict[str, Any], result: AdapterResult,
                                 records: list[tuple[ArtifactRecord, str]], stop: threading.Event) -> ToolCallResult:
        process = self._process
        if process is None or process.validation is None:
            raise AdmissionDenied("VALIDATION_OWNER_REQUIRED")
        validation = process.validation
        try:
            known = self._known(doc["request"]["call_id"], digest(doc["request"]))
        except AdmissionDenied as error:
            if error.code != "TOOL_CALL_UNSETTLED":
                raise
            known = None
        if known is not None:
            validation.settled(doc["request"]["call_id"])
            with self._ownership_lock:
                self._validation_pending.pop(doc["request"]["call_id"], None)
            return known
        await self._join_validation_worker(lambda: validation.collect_after(doc, result), stop)
        finished = await self._finish(doc, result, records)
        validation.settled(doc["request"]["call_id"])
        with self._ownership_lock:
            self._validation_pending.pop(doc["request"]["call_id"], None)
        return finished

    async def retry_validation_settlement(self, identity: GraphIdentity, call_id: str) -> ToolCallResult:
        """Retry only the original owner's cached post-execution publication."""
        self._scheduler.lease.require_held()
        with self._db.snapshot() as connection:
            current = connection.execute("SELECT graph_thread_id,execution_epoch,worker_id FROM runs WHERE id=?", (identity.run_id,)).fetchone()
        if current is None or tuple(current) != (identity.graph_thread_id, identity.execution_epoch, self._scheduler.worker_id):
            raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
        with self._ownership_lock:
            if call_id in self._stops:
                raise AdmissionDenied("TOOL_CALL_UNSETTLED")
            pending = self._validation_pending.get(call_id)
            if pending is None:
                if call_id not in self._owned_calls.get(identity, set()):
                    raise AdmissionDenied("VALIDATION_OWNER_REQUIRED")
                known = self.result(identity, call_id)
                if known is None:
                    raise AdmissionDenied("VALIDATION_OWNER_REQUIRED")
                return known
            doc, result, records = pending
            if doc["request"]["identity"] != asdict(identity):
                raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
            stop = threading.Event()
            self._stops[call_id] = stop
            self._call_owners[call_id] = identity
            self._active_request_hashes[call_id] = digest(doc["request"])
            task = asyncio.create_task(self._settle_validation(doc, result, records, stop))
            self._tasks.add(task)
            self._task_owners[task] = identity
            self._drained.discard(identity)
        cancelled = False
        try:
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    cancelled = True
                    stop.set()
            value = task.result()
            if cancelled:
                raise asyncio.CancelledError
            return value
        except (sqlite3.DatabaseError, ArtifactError):
            self._scheduler.health.storage_fault("TOOL_STORAGE_UNAVAILABLE")
            self.stop_all()
            raise
        finally:
            with self._ownership_lock:
                self._tasks.discard(task)
                self._task_owners.pop(task, None)
                self._stops.pop(call_id, None)
                self._call_owners.pop(call_id, None)
                self._active_request_hashes.pop(call_id, None)

    def _failure(self, request: dict[str, Any], outcome: str, code: str, *,
                 put: Callable[[bytes, str], WireRef]) -> AdapterResult:
        evidence = put(canonical_bytes({"call_id": request["call_id"], "error_code": code, "read_only": True}), "tool_evidence")
        data = put(canonical_bytes({"data": None, "error_code": code}), "tool_data")
        return cast(AdapterResult, {"kind": "completed", "call_id": request["call_id"], "tool": request["tool"],
                    "outcome": outcome, "data_ref": data, "evidence_ref": evidence, "error_code": code, "truncated": False})

    async def _finish(self, doc: dict[str, Any], result: AdapterResult | NotStartedResult,
                      records: list[tuple[ArtifactRecord, str]], *, not_started: _Dispatch | None = None) -> ToolCallResult:
        request = doc["request"]
        run_id, call_id = request["identity"]["run_id"], request["call_id"]
        if result["kind"] != "not_started":
            validate_harness("AdapterResult", result)
        # The projection deliberately carries no argument/result body or paths.
        raw_result = cast(ArtifactRecord | None, doc.get("_validation_raw_result"))
        if raw_result is None:
            raw_result = await asyncio.to_thread(self._store.publish_raw, run_id, canonical_bytes(result))
            if "validation_request_hash" in request:
                doc["_validation_raw_result"] = raw_result
        assert raw_result is not None
        with self._db.transaction() as tx:
            # Only the projection's immutable source is staged here. Result data,
            # evidence, call outcome and event become visible in the final UoW.
            self._register(tx, [(raw_result, "tool_result")])
            tx.commit()
        projection = cast(ArtifactRecord | None, doc.get("_validation_result_projection"))
        if projection is None:
            projection = await asyncio.to_thread(self._projection, raw_result, {"call_id": call_id, "kind": result["kind"],
                                                 "outcome": result["status"] if result["kind"] == "not_started" else result.get("outcome", "unknown"),
                                                 "error_code": result.get("error_code", result.get("reason_code"))})
            if "validation_request_hash" in request:
                doc["_validation_result_projection"] = projection
        assert projection is not None
        now = _stamp(self._scheduler.clock())
        observation_id: str | None = None
        try:
            self._scheduler.lease.require_held()
            lease_held = True
        except StorageError:
            lease_held = False
        with self._db.transaction() as tx:
            row = tx.execute("SELECT * FROM tool_calls WHERE id=?", (call_id,)).fetchone()
            if (not_started is not None and not_started.reservation_id is None and row is not None
                    and row["request_hash"] == digest(request) and row["status"] == "cancelled"
                    and loads(row["result"]).get("kind") == "input_superseded"):
                return ToolCallResult(call_id, "cancelled", loads(row["result"]), False, None, None)
            if row is None or row["request_hash"] != digest(request) or row["status"] not in ("planned", "started"):
                raise AdmissionDenied("TOOL_CALL_CONFLICT")
            if not_started is not None and (
                row["status"] != ("planned" if not_started.reservation_id is None else "started")
                or row["reservation_id"] != not_started.reservation_id
            ):
                raise AdmissionDenied("TOOL_CALL_CONFLICT")
            current = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            adopted = (result["kind"] == "completed" and result["outcome"] == "succeeded" and current["status"] == "running"
                       and current["execution_epoch"] == request["identity"]["execution_epoch"]
                       and current["worker_id"] == self._scheduler.worker_id and current["cancel_requested_at"] is None
                       and current["stop_reason"] is None and current["received_input_seq"] == current["applied_input_seq"] == request["based_input_seq"]
                       and current["context_revision"] == request["context_revision"]
                       and current["blocking_approval_id"] is None and current["blocking_question_id"] is None)
            health = self._scheduler.health.snapshot()
            limits = self._run_limits(tx, run_id)
            adopted = bool(adopted and lease_held and health.status == "healthy"
                           and not limits.deadline_exceeded(self._scheduler.clock()))
            availability = tx.execute("SELECT status,revision FROM tool_availability WHERE tool_id=? AND version=?",
                                      (request["tool"]["tool_id"], request["tool"]["version"])).fetchone()
            original = next(entry for entry in doc["config"]["tools"] if entry["tool"] == request["tool"])
            claim = tx.execute("SELECT 1 FROM workspace_claims WHERE workspace_id=? AND run_id=?",
                               (doc["config"]["workspace_id"], run_id)).fetchone()
            adopted = bool(adopted and availability is not None and availability["status"] == "enabled"
                           and availability["revision"] == original["availability_revision"] and claim is not None)
            with self._ownership_lock:
                adopted = adopted and not self._closed and GraphIdentity(**request["identity"]) not in self._stopped
            identity = GraphIdentity(**request["identity"])
            if adopted:
                try:
                    self._scheduler._authorize_run(tx, identity.run_id)
                except AdmissionDenied:
                    adopted = False
            activity = self._scheduler._activity_for(tx, identity)
            if activity is not None:
                activity.checkpoint_in(tx, identity)
                if adopted:
                    try:
                        activity.ledger.require_available(tx, identity)
                    except AdmissionDenied:
                        adopted = False
            if adopted and self._call_check is not None:
                try:
                    self._call_check(tx, doc, False)
                except AdmissionDenied:
                    adopted = False
            status = result["status"] if result["kind"] == "not_started" else cast(str, result.get("outcome", "unknown"))
            self._register(tx, [*records, (projection, "tool_result_projection")])
            if adopted and request["operation"] == "observe" and self._observations is not None:
                def recheck_observation(current_tx: SqliteUnitOfWork) -> None:
                    self._basis(current_tx, doc, reserved=True)

                try:
                    self._observations.settle_in(tx, doc,
                        recheck=recheck_observation, created_at=now)
                except AdmissionDenied as refusal:
                    if refusal.code not in {"INDEX_CONFIGURATION_CHANGED", "RUN_PAUSED", "RUN_PAUSE_REQUESTED"}:
                        raise
                    adopted = False
            if request["operation"] == "execute_process" and self._process is not None:
                self._process.finish(tx, doc)
                if self._process.validation is not None:
                    self._process.validation.settle_in(tx, doc, adopted=adopted)
            tx.execute("UPDATE tool_calls SET status=?,result=?,result_projection_id=?,adopted=?,finished_at=? WHERE id=?",
                       (status, canonical_bytes(result).decode(), projection.reference.artifact_id, int(adopted), now, call_id))
            if request["operation"] == "apply_patch" and result["kind"] == "not_started":
                from devflow.runtime.patches import retire_patch_plan

                retire_patch_plan(tx, call_id, now=now)
            if result["kind"] == "completed" and result["outcome"] == "succeeded":
                observation_id = "observation_" + uuid4().hex
                tx.execute("INSERT INTO tool_observations VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                    observation_id, call_id, run_id, request["identity"]["execution_epoch"], request["based_input_seq"],
                    request["context_revision"], result["data_ref"]["artifact_id"], result["evidence_ref"]["artifact_id"],
                    int(result["truncated"]), int(adopted), now))
            tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (run_id,))
            payload = {"call_id": call_id, "status": status, "result_ref": projection.reference.artifact_id}
            error = result.get("error_code", result.get("reason_code"))
            if error is not None:
                payload["error_code"] = error
            _event(tx, run_id, "tool.completed", payload, now)
            tx.commit()
        return ToolCallResult(call_id, status, result, adopted, projection.reference.artifact_id, observation_id)
