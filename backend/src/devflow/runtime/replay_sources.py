"""Authorized atomic model/tool history and bounded original protocol material."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime
from hashlib import sha256
import json
import sqlite3
from threading import RLock, get_ident
from types import MappingProxyType
from typing import Any, TYPE_CHECKING, cast

from contracts.validation import ContractError, loads
from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import DecisionBasis, DecisionSource
from devflow.context.tool_result_projection import MAX_INLINE_BYTES, result_preview
from devflow.infrastructure.models.documents_v2 import validate_model_document
from devflow.infrastructure.models.attempt_documents import validate_attempt_output
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.context import ContextUnit, SourceVersion
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.sources import RegisteredContext, _Fact, _time
from devflow.runtime.run_limits import read_run_limits
from devflow.tools.validation import canonical_bytes, validate_harness

if TYPE_CHECKING:
    from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
    from devflow.runtime.sources_v2 import GenericContextSourceService


_MAX_GROUP_BYTES = 1_048_576
_MAX_ARTIFACT_BYTES = 8 * 1024 * 1024
_MAX_MATERIAL_BYTES = 32 * 1024 * 1024
_MAX_MATERIALIZED_DOCUMENTS = 64
_MAX_MATERIALIZED_BYTES = 16 * 1024 * 1024
_MATERIALIZATION_VERSION = "replay-materialization.v2"
_LEGACY_REPLAY_FORMAT = "devflow.model-replay.v1"
_REPLAY_FORMAT = "devflow.model-replay.v2"


def _hash(value: Any) -> str:
    return sha256(canonical_bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class AcquiredReplay:
    run_id: str
    response_ref: str
    messages: bytes
    sources: tuple[SourceVersion, ...]

    def unit(self, *, unit_id: str, ordinal: int, mandatory: bool = False, priority: int = 0) -> ContextUnit:
        return ContextUnit(unit_id, ordinal, tuple(loads(self.messages)),
                           tuple(source.source_id for source in self.sources), mandatory, priority)


@dataclass(frozen=True, slots=True)
class ReplayMaterial:
    tool_artifacts: Mapping[str, bytes]
    artifacts: Mapping[str, bytes]


@dataclass(slots=True)
class _Traversal:
    transaction: SqliteUnitOfWork
    now: datetime | None
    revision: tuple[int, int, int]
    thread_id: int
    documents: dict[tuple[tuple[Any, ...], str], dict[str, Any] | None]
    active: set[tuple[tuple[Any, ...], str]]
    assemblies: dict[tuple[bytes, bool], tuple[RegisteredContext, dict[str, Any], FrozenModelDispatchSpec]] = field(default_factory=dict)
    active_assemblies: set[tuple[bytes, bool]] = field(default_factory=set)
    lineages: set[tuple[bytes, bool]] = field(default_factory=set)
    active_lineages: set[tuple[bytes, bool]] = field(default_factory=set)
    replay_source_ids: dict[str, frozenset[str]] = field(default_factory=dict)


class ReplaySourceService:
    """Owned by one generic source service; no caller-supplied replay authority.

    The registered response and complete group result are source versions in the
    existing source ledger. Their original dependencies remain independently
    revocable. Earlier watermarks are historical provenance, not fresh authority.
    """

    def __init__(self, sources: GenericContextSourceService) -> None:
        self.sources, self.database = sources, sources.database
        self._traversal: ContextVar[_Traversal | None] = ContextVar("replay_source_traversal", default=None)
        self._materialized: OrderedDict[tuple[Any, ...], tuple[dict[str, Any], int]] = OrderedDict()
        self._materialized_bytes = 0
        self._materialized_lock = RLock()

    def release_run(self, run_id: str) -> None:
        """Drop retained immutable replay material after its active Run is released."""
        with self._materialized_lock:
            for key in tuple(self._materialized):
                if key[1] == run_id:
                    _, size = self._materialized.pop(key)
                    self._materialized_bytes -= size

    def _materialized_document(self, run_id: str, row: sqlite3.Row) -> dict[str, Any]:
        raw = row["document"].encode("utf-8")
        key = (_MATERIALIZATION_VERSION, run_id, row["response_ref"], row["attempt_id"],
               row["group_ref"], row["result_ref"], row["binding_hash"], sha256(raw).digest())
        with self._materialized_lock:
            cached = self._materialized.get(key)
            if cached is not None:
                self._materialized.move_to_end(key)
                return deepcopy(cached[0])

        document = cast(dict[str, Any], loads(raw))
        self._materialize_stored(row, document)
        size = len(raw)
        if size <= _MAX_MATERIALIZED_BYTES:
            with self._materialized_lock:
                prior = self._materialized.get(key)
                if prior is not None:
                    self._materialized.move_to_end(key)
                    return deepcopy(prior[0])
                self._materialized[key] = (deepcopy(document), size)
                self._materialized_bytes += size
                while (len(self._materialized) > _MAX_MATERIALIZED_DOCUMENTS
                       or self._materialized_bytes > _MAX_MATERIALIZED_BYTES):
                    _, (_, evicted_size) = self._materialized.popitem(last=False)
                    self._materialized_bytes -= evicted_size
        return document

    @staticmethod
    def _reference(tx: SqliteUnitOfWork, run_id: str, reference: dict[str, Any]) -> ArtifactRef:
        validate_harness("ArtifactRef", reference)
        row = tx.execute("SELECT * FROM artifacts WHERE id=? AND run_id=?", (reference["artifact_id"], run_id)).fetchone()
        if (row is None or reference != {"artifact_id": row["id"], "sha256": row["content_hash"],
                "size_bytes": row["size"], "classification": row["classification"]}
                or reference["classification"] != "restricted_raw" or reference["size_bytes"] > _MAX_ARTIFACT_BYTES):
            raise AdmissionDenied("CONTEXT_REPLAY_ARTIFACT_MISMATCH")
        return ArtifactRef(**reference)

    @staticmethod
    def _by_id(tx: SqliteUnitOfWork, run_id: str, identifier: str) -> ArtifactRef:
        row = tx.execute("SELECT id,content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                         (identifier, run_id)).fetchone()
        if row is None:
            raise AdmissionDenied("CONTEXT_REPLAY_ARTIFACT_MISMATCH")
        return ReplaySourceService._reference(tx, run_id, dict(zip(
            ("artifact_id", "sha256", "size_bytes", "classification"), row, strict=True)))

    @staticmethod
    def _validate_attempt(request: dict[str, Any], result: dict[str, Any]) -> None:
        if request.get("contract_version") == "model-attempt.v1":
            validate_attempt_request(request)
            validate_attempt_result(result, request=request)
        else:
            validate_model_document("ModelAttemptRequest", request)
            validate_model_document("ModelAttemptResult", result, request=request)

    def _binding(self, tx: SqliteUnitOfWork, run: sqlite3.Row, step_id: str, now: datetime | None, *,
                 materialized: dict[str, Any] | None = None) -> dict[str, Any]:
        row = tx.execute("SELECT s.*,a.request AS attempt_request,a.result AS attempt_result,"
            "a.attempt_no AS attempt_no,a.request_id AS attempt_request_id,"
            "a.status AS attempt_status,a.response_ref AS attempt_response,a.execution_epoch AS attempt_epoch,"
            "a.worker_id AS attempt_worker,a.local_finished_at,r.id AS retirement_id,r.execution_epoch AS retirement_epoch,"
            "r.worker_id AS retirement_worker,r.request_task_done,r.provider_closed FROM model_steps s "
            "JOIN model_attempts a ON a.id=s.accepted_attempt_id "
            "LEFT JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id "
            "WHERE s.id=? AND s.run_id=?", (step_id, run["id"])).fetchone()
        if (row is None or row["status"] != "completed" or row["attempt_status"] != "completed"
                or row["response_ref"] != row["attempt_response"] or row["retirement_id"] is None
                or row["local_finished_at"] is None or row["request_task_done"] != 1 or row["provider_closed"] != 1
                or row["attempt_epoch"] != run["execution_epoch"]
                or (row["attempt_epoch"], row["attempt_worker"]) != (row["retirement_epoch"], row["retirement_worker"])):
            raise AdmissionDenied("CONTEXT_REPLAY_ADOPTION_REQUIRED")
        if materialized is None:
            request, result = loads(row["attempt_request"]), loads(row["attempt_result"])
            self._validate_attempt(request, result)
        else:
            request, result = materialized["request"], materialized["result"]
            # Both persisted envelopes use the model ledger's canonical JSON encoding.
            # Exact bytes distinguish JSON booleans, integers and floats.
            for field, document in (("attempt_request", request), ("attempt_result", result)):
                if row[field] != json.dumps(document, sort_keys=True, separators=(",", ":"),
                                             ensure_ascii=False, allow_nan=False):
                    raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
        step = loads(row["request"])
        attempt_protocol = request.get("contract_version") == "model-attempt.v1"
        if (read_run_limits(tx, run["id"]).mode == "loop_only.v1") != attempt_protocol:
            raise AdmissionDenied("CONTEXT_REPLAY_PROTOCOL_MISMATCH")
        step["expected_step_version"] = request["step"]["expected_step_version"]
        if (step != request["step"] or result["status"] != "completed" or not result["response_complete"]
                or request["attempt_id"] != row["accepted_attempt_id"]
                or request["attempt_no"] != row["attempt_no"] or request["request_id"] != row["attempt_request_id"]
                or request["execution_epoch"] != row["attempt_epoch"]
                or result["response_ref"]["artifact_id"] != row["response_ref"]):
            raise AdmissionDenied("CONTEXT_REPLAY_ADOPTION_MISMATCH")
        basis = cast(DecisionBasis, decode_agent_document(row["basis"].encode(), expected_type=DecisionBasis))
        if basis.run_id != run["id"] or basis.execution_epoch != run["execution_epoch"]:
            raise AdmissionDenied("CONTEXT_REPLAY_IDENTITY_MISMATCH")
        # Check original source validity without treating its old plan/input head
        # as permission to act in the new model step.
        if now is not None:
            self.sources.replay_source_check(tx, basis, now)
        response = self._reference(tx, run["id"], result["response_ref"])
        group = tx.execute("SELECT * FROM role_tool_groups WHERE model_step_id=? AND run_id=?",
                           (step_id, run["id"])).fetchone()
        group_facts: dict[str, Any] | None = None
        if group is not None:
            mappings = tx.execute("SELECT * FROM role_tool_mappings WHERE group_ref=? ORDER BY ordinal",
                                  (group["group_ref"],)).fetchall()
            group_result = tx.execute("SELECT * FROM tool_group_results WHERE group_ref=? AND run_id=?",
                                     (group["group_ref"], run["id"])).fetchone()
            if group_result is None:
                raise AdmissionDenied("CONTEXT_REPLAY_GROUP_INCOMPLETE")
            original = loads(group["document"])
            expected_source = DecisionSource(basis, step_id, row["accepted_attempt_id"], row["response_ref"])
            scope = {key: result[key] for key in ("context", "model_profile", "model_step_id",
                                                "attempt_id", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest")}
            # Native mappings describe the unchanged output artifact, not its outer attempt envelope.
            scope["contract_version"] = request["step"]["contract_version"]
            if (group["attempt_id"] != row["accepted_attempt_id"] or not mappings
                    or len(mappings) != len(original["calls"]) or len(mappings) > 128
                    or original["source"] != loads(encode_agent_document(expected_source)) or original["scope"] != scope):
                raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
            results = []
            for ordinal, (mapping, call) in enumerate(zip(mappings, original["calls"], strict=True)):
                if (loads(mapping["document"]) != call or mapping["ordinal"] != ordinal
                        or (mapping["run_id"], mapping["model_step_id"], mapping["attempt_id"], mapping["call_id"],
                            mapping["provider_call_id"], mapping["provider_name"]) != (run["id"], step_id,
                            row["accepted_attempt_id"], call["call_id"], call["provider_call_id"], call["provider_name"])):
                    raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
                closure = tx.execute("SELECT * FROM tool_group_closures WHERE call_id=?", (mapping["call_id"],)).fetchone()
                physical = tx.execute("SELECT status,result,adopted,request,reservation_id FROM tool_calls WHERE id=? AND run_id=?",
                                      (mapping["call_id"], run["id"])).fetchone()
                if physical is not None and physical["status"] in {"started", "unknown"}:
                    raise AdmissionDenied("CONTEXT_REPLAY_GROUP_INCOMPLETE")
                if physical is not None:
                    invocation = loads(physical["request"])
                    if (invocation["tool"] != call["invocation"]["tool"]
                            or invocation["source_ref"]["artifact_id"] != group["group_ref"]
                            or invocation["identity"]["run_id"] != run["id"]
                            or invocation["identity"]["execution_epoch"] != basis.execution_epoch
                            or invocation["based_input_seq"] != basis.applied_input_seq
                            or invocation["context_revision"] != basis.context_revision):
                        raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
                    if "validation_request_hash" in invocation:
                        from devflow.runtime.validation_tool_calls import verify_validation_mapping

                        validation = tx.execute(
                            "SELECT v.document,v.request_ref,v.request_hash FROM validation_requests v "
                            "JOIN artifacts a ON a.id=v.request_ref AND a.run_id=v.run_id AND a.kind='validation_request' "
                            "WHERE v.call_id=? AND v.run_id=?", (mapping["call_id"], run["id"])).fetchone()
                        if validation is None:
                            raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
                        binding = self._by_id(tx, run["id"], validation["request_ref"])
                        if binding.sha256 != validation["request_hash"] or binding.sha256 != invocation["validation_request_hash"]:
                            raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
                        raw = self.sources.artifacts.read_internal(binding, run_id=run["id"])
                        if raw != validation["document"].encode():
                            raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
                        verify_validation_mapping(tx, invocation, loads(raw), mapping["call_id"], call["invocation"])
                    elif invocation["arguments"] != call["invocation"]["arguments"]:
                        raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
                if closure is not None:
                    if closure["run_id"] != run["id"] or closure["group_ref"] != group["group_ref"]:
                        raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
                    if physical is not None and (physical["reservation_id"] is not None
                            or physical["status"] not in {"planned", "denied", "cancelled"}):
                        raise AdmissionDenied("CONTEXT_REPLAY_RESULT_MISMATCH")
                    self._by_id(tx, run["id"], closure["evidence_ref"])
                    value = {"kind": "not_executed", "reason": closure["reason"], "evidence_ref": closure["evidence_ref"]}
                elif physical is None or physical["status"] == "planned" or physical["result"] is None:
                    raise AdmissionDenied("CONTEXT_REPLAY_GROUP_INCOMPLETE")
                else:
                    value = {"kind": "result", "status": physical["status"], "adopted": bool(physical["adopted"]),
                             "result": loads(physical["result"])}
                    result_facts = value["result"]
                    if result_facts["kind"] == "completed":
                        validate_harness("AdapterResult", result_facts)
                        if result_facts["outcome"] != physical["status"] or result_facts["call_id"] != mapping["call_id"]:
                            raise AdmissionDenied("CONTEXT_REPLAY_RESULT_MISMATCH")
                        for name in ("data_ref", "evidence_ref"):
                            self._reference(tx, run["id"], result_facts[name])
                results.append({"call_id": mapping["call_id"], "provider_call_id": mapping["provider_call_id"],
                                "ordinal": ordinal, "value": value})
            expected = {"format": "devflow.tool-group-results.v1", "group_ref": group["group_ref"],
                        "run_id": run["id"], "calls": results}
            reference = self._by_id(tx, run["id"], group_result["evidence_ref"])
            if (loads(group_result["document"]) != expected or reference.sha256 != _hash(expected)
                    or self._by_id(tx, run["id"], group["group_ref"]).sha256 != _hash(original)):
                raise AdmissionDenied("CONTEXT_REPLAY_GROUP_MISMATCH")
            group_facts = {"mapping": original, "results": expected, "result_ref": asdict(reference)}
        return {"request": request, "result": result, "response_ref": asdict(response), "basis": loads(row["basis"]),
                "retirement_id": row["retirement_id"], "group": group_facts}

    def _read(self, run_id: str, reference: dict[str, Any]) -> bytes:
        with self.database.transaction() as tx:
            verified = self._reference(tx, run_id, reference)
        return self.sources.artifacts.read_internal(verified, run_id=run_id)

    def _document(self, run_id: str, binding: dict[str, Any]) -> dict[str, Any]:
        output_bytes = self._read(run_id, binding["response_ref"])
        output = loads(output_bytes)
        self._output(output, binding)
        assistant = output["message"]
        if assistant["continuation_ref"] != binding["result"]["continuation_ref"]:
            raise AdmissionDenied("CONTEXT_REPLAY_CONTINUATION_MISMATCH")
        continuation = assistant["continuation_ref"]
        continuation_bytes = self._read(run_id, continuation["artifact"])
        envelope = loads(continuation_bytes)
        if envelope.get("source") != {key: value for key, value in continuation.items() if key != "artifact"}:
            raise AdmissionDenied("CONTEXT_REPLAY_CONTINUATION_MISMATCH")
        material_refs = [continuation["artifact"]]
        if "transport" in envelope:
            raw = envelope["transport"].get("raw_ref")
            self._read(run_id, raw)
            material_refs.append(raw)
        data_contents: dict[str, Any] = {}
        calls, group = assistant["message"]["tool_calls"], binding["group"]
        if bool(calls) != (group is not None):
            raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_REQUIRED")
        if group is not None:
            originals = group["mapping"]["calls"]
            if len(calls) != len(originals) or any(call != {key: value for key, value in mapped.items()
                    if key not in {"call_id", "ordinal"}} for call, mapped in zip(calls, originals, strict=True)):
                raise AdmissionDenied("CONTEXT_REPLAY_MAPPING_MISMATCH")
            data_references = {}
            for call in group["results"]["calls"]:
                value = call["value"]
                if value["kind"] == "result" and value["result"]["kind"] == "completed":
                    reference = value["result"]["data_ref"]
                    data_references[reference["artifact_id"]] = reference
            if sum(ref["size_bytes"] for ref in data_references.values()) > _MAX_GROUP_BYTES:
                raise AdmissionDenied("CONTEXT_REPLAY_GROUP_TOO_LARGE")
            data_contents = {identifier: loads(self._read(run_id, reference))
                             for identifier, reference in data_references.items()}
        messages, data_refs = self._messages(binding, output, data_contents, replay_format=_REPLAY_FORMAT)
        source_ids = [binding["response_ref"]["artifact_id"]]
        if group is not None:
            source_ids.append(group["result_ref"]["artifact_id"])
        document = {"format": _REPLAY_FORMAT, "binding": binding, "output": output,
            "messages": messages, "source_ids": source_ids, "material_refs": material_refs, "data_refs": data_refs,
            "data_contents": data_contents, "continuation_document": envelope,
            "output_bytes": output_bytes.decode(), "continuation_bytes": continuation_bytes.decode()}
        if len(canonical_bytes(document)) > _MAX_GROUP_BYTES:
            raise AdmissionDenied("CONTEXT_REPLAY_GROUP_TOO_LARGE")
        return document

    @staticmethod
    def _output(output: dict[str, Any], binding: dict[str, Any]) -> None:
        if binding["request"]["contract_version"] == "model-attempt.v1":
            validate_attempt_output(output, request=binding["request"])
        else:
            validate_model_document("ModelOutput", output, request=binding["request"])

    @staticmethod
    def _messages(binding: dict[str, Any], output: dict[str, Any], data_contents: dict[str, Any], *,
                  replay_format: str) -> tuple[list[Any], list[Any]]:
        messages, data_refs = [output["message"]], []
        group = binding["group"]
        if group is not None:
            for call, mapping in zip(group["results"]["calls"], group["mapping"]["calls"], strict=True):
                value = call["value"]
                if value["kind"] == "not_executed":
                    outcome, details = "not_executed", value
                else:
                    result = value["result"]
                    if result["kind"] == "completed":
                        reference = result["data_ref"]
                        data = data_contents[reference["artifact_id"]]
                        raw = canonical_bytes(data)
                        if sha256(raw).hexdigest() != reference["sha256"] or len(raw) != reference["size_bytes"]:
                            raise AdmissionDenied("CONTEXT_REPLAY_ARTIFACT_MISMATCH")
                        data_refs.append(reference)
                        details = {**value, "data": data, "coverage": "complete_result_data",
                                   "referenced_bodies_included": False, "truncated": result["truncated"]}
                        if replay_format == _REPLAY_FORMAT and len(raw) > MAX_INLINE_BYTES:
                            tool_id = mapping["invocation"]["tool"]["tool_id"]
                            details = {**details, "tool_id": tool_id, "coverage": "result_data_excerpt",
                                       "data": result_preview(data, raw, tool_id), "truncated": True}
                        outcome = value["status"]
                    elif result["kind"] in {"not_started", "input_superseded"}:
                        if value["status"] not in {"denied", "cancelled"}:
                            raise AdmissionDenied("CONTEXT_REPLAY_RESULT_MISMATCH")
                        outcome, details = "not_executed", value
                    else:
                        raise AdmissionDenied("CONTEXT_REPLAY_GROUP_INCOMPLETE")
                content = canonical_bytes({"format": "devflow.tool-history.v1", "call_id": call["call_id"],
                    "provider_call_id": call["provider_call_id"], "historical": True, "facts": details}).decode()
                if len(content) > 65536:
                    raise AdmissionDenied("CONTEXT_REPLAY_MESSAGE_TOO_LARGE")
                provenance = {"source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                    "based_input_seq": output["context"]["based_input_seq"], "context_revision": output["context"]["context_revision"],
                    "usage_class": "process", "superseded_reason": None}
                messages.append({"message": {"role": "tool", "content": content, "tool_calls": [],
                    "tool_call_id": call["provider_call_id"], "tool_outcome": outcome},
                    "provenance": provenance, "continuation_ref": None})
        return messages, data_refs

    def acquire(self, identity: GraphIdentity, model_step_id: str, *, server_now: datetime) -> AcquiredReplay:
        # Registered history needs current authorization, not another registration cycle.
        with self.database.transaction() as tx, self.verification(tx, server_now):
            run = self.sources._run(tx, identity.run_id)
            self.sources._identity(run, identity)
            prior = tx.execute("SELECT response_ref FROM model_replay_sources WHERE run_id=? AND model_step_id=?",
                               (identity.run_id, model_step_id)).fetchone()
            if prior is not None:
                document = self._stored(tx, run, prior["response_ref"], server_now)
                assert document is not None
                identifiers = tuple(document["source_ids"])
                if all(self.sources._head(tx, identity.run_id, identifier) is not None for identifier in identifiers):
                    sources = self.sources._current_many(tx, run, identifiers, server_now)
                    return AcquiredReplay(identity.run_id, prior["response_ref"],
                                          canonical_bytes(document["messages"]), sources)
        with self.database.transaction() as tx:
            run = self.sources._run(tx, identity.run_id)
            self.sources._identity(run, identity)
            binding = self._binding(tx, run, model_step_id, server_now)
            prior = tx.execute("SELECT document,binding_hash FROM model_replay_sources WHERE model_step_id=?",
                               (model_step_id,)).fetchone()
        document = loads(prior["document"]) if prior is not None else self._document(identity.run_id, binding)
        if document["binding"] != binding or prior is not None and prior["binding_hash"] != _hash(binding):
            raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
        group = binding["group"]
        response_id = binding["response_ref"]["artifact_id"]
        with self.database.transaction() as tx:
            run = self.sources._run(tx, identity.run_id)
            self.sources._identity(run, identity)
            if self._binding(tx, run, model_step_id, server_now) != binding:
                raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
            prior = tx.execute("SELECT document FROM model_replay_sources WHERE response_ref=?", (response_id,)).fetchone()
            content = canonical_bytes(document).decode()
            if prior is not None and prior[0] != content:
                raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
            if prior is None:
                tx.execute("INSERT INTO model_replay_sources VALUES (?,?,?,?,?,?,?,?,?)", (
                    response_id, identity.run_id, model_step_id, binding["request"]["attempt_id"],
                    None if group is None else group["results"]["group_ref"],
                    None if group is None else group["result_ref"]["artifact_id"], content, _hash(binding), _time(server_now)))
            tx.commit()
        sources = tuple(self.sources.acquire(identity.run_id, identifier, kind="artifact", server_now=server_now).source
                        for identifier in document["source_ids"])
        return AcquiredReplay(identity.run_id, response_id, canonical_bytes(document["messages"]), sources)

    def _stored(self, tx: SqliteUnitOfWork, run: sqlite3.Row, source_id: str,
                now: datetime | None) -> dict[str, Any] | None:
        with self.verification(tx, now):
            return self._verified_document(tx, run, source_id)

    @staticmethod
    def _revision(tx: SqliteUnitOfWork) -> tuple[int, int, int]:
        return tx.validation_revision()

    @contextmanager
    def verification(self, tx: SqliteUnitOfWork, now: datetime | None) -> Iterator[_Traversal]:
        """Reuse verified SQL facts only during one unchanged synchronous check."""
        revision = self._revision(tx)
        scope = self._traversal.get()
        if (scope is not None and scope.transaction is tx and scope.thread_id == get_ident()
                and (scope.now == now or now is None) and scope.revision == revision):
            yield scope
            return
        if (scope is not None and scope.transaction is tx
                and (scope.active or scope.active_assemblies or scope.active_lineages)
                and scope.revision != revision):
            raise AdmissionDenied("CONTEXT_REPLAY_VALIDATION_CHANGED")
        token = self._traversal.set(_Traversal(tx, now, revision, get_ident(), {}, set()))
        try:
            current = self._traversal.get()
            assert current is not None
            yield current
        finally:
            self._traversal.reset(token)

    def _verified_document(self, tx: SqliteUnitOfWork, run: sqlite3.Row,
                           source_id: str) -> dict[str, Any] | None:
        scope = self._traversal.get()
        assert scope is not None
        key = (tuple(run), source_id)
        if key in scope.documents:
            return scope.documents[key]
        if key in scope.active or len(scope.active) >= 128 or len(scope.documents) >= 1024:
            raise AdmissionDenied("CONTEXT_REPLAY_LINEAGE_INVALID")
        scope.active.add(key)
        try:
            document = self._load_stored(tx, run, source_id, scope.now)
            if self._revision(tx) != scope.revision:
                raise AdmissionDenied("CONTEXT_REPLAY_VALIDATION_CHANGED")
            scope.documents[key] = document
            if document is not None:
                for identifier in document["source_ids"]:
                    scope.documents[(tuple(run), identifier)] = document
            return document
        finally:
            scope.active.remove(key)

    def _load_stored(self, tx: SqliteUnitOfWork, run: sqlite3.Row, source_id: str,
                     now: datetime | None) -> dict[str, Any] | None:
        row = tx.execute("SELECT * FROM model_replay_sources WHERE run_id=? AND (response_ref=? OR result_ref=?)",
                         (run["id"], source_id, source_id)).fetchone()
        if row is None:
            return None
        document = self._materialized_document(run["id"], row)
        binding = self._binding(tx, run, row["model_step_id"], now, materialized=document["binding"])
        if document["binding"] != binding:
            raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
        for reference in (*document["material_refs"], *document["data_refs"]):
            self._reference(tx, run["id"], reference)
        return document

    def _materialize_stored(self, row: sqlite3.Row, document: dict[str, Any]) -> None:
        """Check immutable embedded content separately from current SQL authority."""
        binding = document["binding"]
        group = binding["group"]
        expected_sources = [binding["response_ref"]["artifact_id"]]
        if group is not None:
            expected_sources.append(group["result_ref"]["artifact_id"])
        if (row["binding_hash"] != _hash(binding)
                or document["source_ids"] != expected_sources or document["source_ids"][0] != row["response_ref"]
                or row["attempt_id"] != binding["request"]["attempt_id"]
                or row["group_ref"] != (None if group is None else group["results"]["group_ref"])
                or row["result_ref"] != (None if group is None else group["result_ref"]["artifact_id"])
                or sha256(document["output_bytes"].encode()).hexdigest() != binding["response_ref"]["sha256"]
                or loads(document["output_bytes"]) != document["output"]):
            raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
        try:
            self._validate_attempt(binding["request"], binding["result"])
        except ContractError as error:
            raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH") from error
        self._output(document["output"], binding)
        continuation = document["output"]["message"]["continuation_ref"]
        envelope = document["continuation_document"]
        references = [continuation["artifact"]]
        if "transport" in envelope:
            references.append(envelope["transport"]["raw_ref"])
        if (document["material_refs"] != references
                or sha256(document["continuation_bytes"].encode()).hexdigest() != continuation["artifact"]["sha256"]
                or loads(document["continuation_bytes"]) != envelope
                or envelope["source"] != {key: value for key, value in continuation.items() if key != "artifact"}):
            raise AdmissionDenied("CONTEXT_REPLAY_CONTINUATION_MISMATCH")
        replay_format = document["format"]
        if replay_format not in {_LEGACY_REPLAY_FORMAT, _REPLAY_FORMAT}:
            raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
        messages, data_refs = self._messages(binding, document["output"], document["data_contents"],
                                             replay_format=replay_format)
        if (document["messages"] != messages or document["data_refs"] != data_refs
                or set(document["data_contents"]) != {reference["artifact_id"] for reference in data_refs}):
            raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")

    def _replay_source_ids(self, tx: SqliteUnitOfWork, run_id: str) -> frozenset[str]:
        scope = self._traversal.get()
        assert scope is not None
        identifiers = scope.replay_source_ids.get(run_id)
        if identifiers is None:
            rows = tx.execute("SELECT response_ref,result_ref FROM model_replay_sources WHERE run_id=?", (run_id,)).fetchall()
            identifiers = frozenset(identifier for row in rows for identifier in row if identifier is not None)
            scope.replay_source_ids[run_id] = identifiers
        return identifiers

    def fact(self, tx: SqliteUnitOfWork, run: sqlite3.Row, source_id: str, now: datetime | None = None) -> _Fact | None:
        with self.verification(tx, now):
            if source_id not in self._replay_source_ids(tx, run["id"]):
                return None
            document = self._stored(tx, run, source_id, now)
            if document is None:
                raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
            reference = self._by_id(tx, run["id"], source_id)
            raw = (document["output_bytes"].encode() if source_id == document["source_ids"][0]
                   else canonical_bytes(document["binding"]["group"]["results"]))
            if sha256(raw).hexdigest() != reference.sha256:
                raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
            facts = {"kind": "artifact", "artifact_kind": "adopted_model_replay", "run_id": run["id"],
                     "response_ref": document["source_ids"][0], "reference": asdict(reference),
                     "binding_hash": _hash(document["binding"])}
            return _Fact(1, reference.sha256, canonical_bytes(facts).decode(), raw, reference, run["id"])

    def expected(self, tx: SqliteUnitOfWork, run: sqlite3.Row, source_ids: list[str], now: datetime) -> tuple[dict[str, Any], ...] | None:
        document = self._stored(tx, run, source_ids[0], now) if source_ids else None
        if document is None:
            return None
        if source_ids != document["source_ids"]:
            raise AdmissionDenied("CONTEXT_REPLAY_GROUP_SPLIT")
        return tuple(document["messages"])

    def partition_units(self, tx: SqliteUnitOfWork, run: sqlite3.Row, manifest: dict[str, Any],
                        bundle: dict[str, Any], now: datetime) -> Iterator[tuple[dict[str, Any], list[dict[str, Any]]]]:
        """Slice only registered complete groups; ordinary sources remain single messages."""
        offset = 0
        for unit in manifest["units"]:
            if not unit["selected"]:
                continue
            expected = self.expected(tx, run, unit["source_ids"], now)
            count = 1 if expected is None else len(expected)
            messages = bundle["messages"][offset:offset + count]
            if (len(messages) != count or _hash(messages) != unit["unit_sha256"]
                    or expected is not None and messages != list(expected)):
                raise AdmissionDenied("CONTEXT_REPLAY_GROUP_MISMATCH")
            offset += count
            yield unit, messages
        if offset != len(bundle["messages"]):
            raise AdmissionDenied("CONTEXT_REPLAY_GROUP_SPLIT")

    def material(self, run_id: str, response_refs: tuple[str, ...] | None = None, *, server_now: datetime,
                 bundle: dict[str, Any] | None = None,
                 verified_documents: tuple[dict[str, Any], ...] | None = None) -> ReplayMaterial:
        if (response_refs is None) == (bundle is None) or (verified_documents is not None and bundle is None):
            raise ValueError("Replay material requires either response references or a bundle")
        documents = []
        with self.database.transaction() as tx, self.verification(tx, server_now):
            run = self.sources._run(tx, run_id)
            if verified_documents is not None:
                documents = list(verified_documents)
                if len(documents) > 128 or len({doc["source_ids"][0] for doc in documents}) != len(documents):
                    raise AdmissionDenied("CONTEXT_REPLAY_MATERIAL_TOO_LARGE")
            else:
                if bundle is not None:
                    documents = list(self._bundle_documents(tx, run, bundle, server_now))
                    response_refs = tuple(document["source_ids"][0] for document in documents)
                assert response_refs is not None
                if len(response_refs) > 128 or len(set(response_refs)) != len(response_refs):
                    raise AdmissionDenied("CONTEXT_REPLAY_MATERIAL_TOO_LARGE")
                if bundle is None:
                    for identifier in response_refs:
                        document = self._stored(tx, run, identifier, server_now)
                        if document is None or document["source_ids"][0] != identifier:
                            raise AdmissionDenied("CONTEXT_REPLAY_NOT_REGISTERED")
                        documents.append(document)
            for document in documents:
                for source in document["source_ids"]:
                    self.sources._current(tx, run, source, server_now)
        references = {ref["artifact_id"]: ref for doc in documents for ref in doc["material_refs"]}
        if len(references) > 512 or sum(ref["size_bytes"] for ref in references.values()) > _MAX_MATERIAL_BYTES:
            raise AdmissionDenied("CONTEXT_REPLAY_MATERIAL_TOO_LARGE")
        artifacts = {identifier: self._read(run_id, ref) for identifier, ref in references.items()}
        tools: dict[str, bytes] = {}
        for document in documents:
            ref = ArtifactRef(**document["output"]["tool_exposure_ref"])
            for identifier, content in self.sources.load_tool_material(run_id, ref).items():
                if identifier in tools and tools[identifier] != content:
                    raise AdmissionDenied("CONTEXT_REPLAY_ARTIFACT_MISMATCH")
                tools[identifier] = content
            if len(tools) > 4096 or sum(map(len, tools.values())) > _MAX_MATERIAL_BYTES:
                raise AdmissionDenied("CONTEXT_TOOL_MATERIAL_TOO_LARGE")
        with self.database.transaction() as tx, self.verification(tx, server_now):
            run = self.sources._run(tx, run_id)
            for document in documents:
                stored = self._stored(tx, run, document["source_ids"][0], server_now)
                if stored is None or stored != document:
                    raise AdmissionDenied("CONTEXT_REPLAY_BINDING_MISMATCH")
                for identifier in document["source_ids"]:
                    self.sources._current(tx, run, identifier, server_now)
        return ReplayMaterial(MappingProxyType(tools), MappingProxyType(artifacts))

    def bundle_sources(self, run_id: str, bundle: dict[str, Any], *, server_now: datetime) -> tuple[str, ...]:
        with self.database.transaction() as tx, self.verification(tx, server_now):
            run = self.sources._run(tx, run_id)
            return self._bundle_sources(tx, run, bundle, server_now)

    def _bundle_sources(self, tx: SqliteUnitOfWork, run: sqlite3.Row, bundle: dict[str, Any],
                        server_now: datetime) -> tuple[str, ...]:
        return tuple(document["source_ids"][0]
                     for document in self._bundle_documents(tx, run, bundle, server_now))

    def _bundle_documents(self, tx: SqliteUnitOfWork, run: sqlite3.Row, bundle: dict[str, Any],
                          server_now: datetime) -> tuple[dict[str, Any], ...]:
        documents = []
        messages, offset = bundle["messages"], 0
        while offset < len(messages):
            wrapper = messages[offset]
            role = wrapper["message"]["role"]
            if role == "tool":
                raise AdmissionDenied("CONTEXT_REPLAY_GROUP_SPLIT")
            if role != "assistant":
                offset += 1
                continue
            step_id = wrapper["provenance"]["source_model_step_id"]
            row = tx.execute("SELECT response_ref FROM model_replay_sources WHERE run_id=? AND model_step_id=?",
                             (run["id"], step_id)).fetchone()
            if row is None:
                raise AdmissionDenied("CONTEXT_REPLAY_NOT_REGISTERED")
            document = self._stored(tx, run, row[0], server_now)
            assert document is not None
            expected = document["messages"]
            if messages[offset:offset + len(expected)] != expected:
                raise AdmissionDenied("CONTEXT_REPLAY_GROUP_MISMATCH")
            documents.append(document)
            offset += len(expected)
        return tuple(documents)
