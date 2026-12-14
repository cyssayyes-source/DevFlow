"""Database-only verification of an original compaction preparation chain.

These records describe committed inputs. They do not prove graph ownership,
freshness, admission, or permission to send a model request.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import sqlite3
from typing import Any, Literal, TypeVar, cast

from contracts.validation import loads, validate
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import DecisionBasis
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_instruction import compaction_instruction
from devflow.context.compaction_formal import FORMAT as FORMAL_FACT_FORMAT
from devflow.context.documents import decode_context_document as decode_context_v1
from devflow.context.documents_v2 import decode_context_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.compaction_selection import CompactionSourceSelection, SelectedFormalResult
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.context import SourceGuard, SourceVersion
from devflow.runtime.ports.context_v2 import HistoricalRunResult
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.role_preparation import StoppedRolePreparation
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.sources import RegisteredContext


_CORRUPT = "COMPACTION_MODEL_REQUEST_CORRUPT"
_POLICY = "formal-history-source-selection.v1"
_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class CompactionRecord:
    request: CompactionRequest
    basis: DecisionBasis
    original_basis: DecisionBasis
    context: RegisteredContext
    dispatch: FrozenModelDispatchSpec
    boundary: StoppedRolePreparation
    request_sha256: str
    selection: CompactionSourceSelection
    selection_sha256: str


def _require(condition: bool) -> None:
    if not condition:
        raise StorageError(_CORRUPT)


def _same(left: Any, right: Any) -> None:
    _require(canonical_bytes(left) == canonical_bytes(right))


def _agent(kind: type[_T], value: Any) -> _T:
    return cast(_T, decode_agent_document(canonical_bytes(
        {"schema_version": 1, "type": kind.__name__, "value": value}), expected_type=kind))


def _graph(kind: type[_T], value: Any) -> _T:
    return cast(_T, decode_graph_document(canonical_bytes(
        {"schema_version": 1, "type": kind.__name__, "value": value}), expected_type=kind))


def _object(content: str, digest: str | None = None) -> dict[str, Any]:
    _require(type(content) is str)
    value = loads(content)
    _require(type(value) is dict)
    encoded = canonical_bytes(value)
    _require(encoded == content.encode())
    if digest is not None:
        _require(sha256(encoded).hexdigest() == digest)
    return cast(dict[str, Any], value)


def _receipt(tx: SqliteUnitOfWork, scope: str, key: str, command: dict[str, Any]) -> dict[str, Any]:
    try:
        prior = tx.find_receipt(scope, key, command)
    except IdempotencyConflict as error:
        raise StorageError(_CORRUPT) from error
    _require(prior is not None)
    assert prior is not None
    _require(prior.response_status == 201 and type(prior.response_body) is dict)
    return cast(dict[str, Any], prior.response_body)


def _original_dispatch(content: str) -> FrozenModelDispatchSpec:
    try:
        result = FrozenModelDispatchSpec(content.encode())
        result.document()
        return result
    except AdmissionDenied as error:
        raise StorageError(_CORRUPT) from error


def _summary_dispatch(original: FrozenModelDispatchSpec, exposure: ArtifactRef) -> FrozenModelDispatchSpec:
    try:
        return FrozenModelDispatchSpec.create_compaction(original, exposure_ref=asdict(exposure))
    except AdmissionDenied as error:
        raise StorageError(_CORRUPT) from error


def _reference(tx: SqliteUnitOfWork, run_id: str, value: Any) -> ArtifactRef:
    ref = ArtifactRef(**value)
    row = tx.execute("SELECT id,content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                     (ref.artifact_id, run_id)).fetchone()
    _require(row is not None)
    assert row is not None
    _same(list(row), [ref.artifact_id, ref.sha256, ref.size_bytes, ref.classification])
    return ref


def _registered(tx: SqliteUnitOfWork, row: sqlite3.Row) -> RegisteredContext:
    refs = []
    for key in ("input", "manifest", "assembly", "exposure"):
        artifact = tx.execute("SELECT id,content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
                              (row[key + "_ref"], row["run_id"])).fetchone()
        _require(artifact is not None)
        assert artifact is not None
        ref = ArtifactRef(*artifact)
        _require(ref.classification == "restricted_raw" and ref.sha256 == row[key + "_hash"])
        refs.append(ref)
    guard = cast(SourceGuard, decode_context_v1("SourceGuard", row["source_guard"].encode()))
    _require(guard.assembly_id == row["assembly_id"] and guard.manifest_sha256 == refs[1].sha256
             and sha256(row["manifest"].encode()).hexdigest() == refs[1].sha256
             and len(row["manifest"].encode()) == refs[1].size_bytes)
    manifest = decode_context_document("ContextManifest", row["manifest"].encode())
    _same([manifest["assembly_id"], manifest["input_sha256"], manifest["assembly_sha256"],
           manifest["tool_exposure_sha256"], manifest["source_validity_digest"], manifest["sources"]],
          [guard.assembly_id, refs[0].sha256, refs[2].sha256, refs[3].sha256,
           guard.source_validity_digest, [asdict(source) for source in guard.sources]])
    _require(sha256(canonical_bytes(manifest["context"])).hexdigest() == guard.context_sha256)
    return RegisteredContext(row["run_id"], guard, *refs)


def _selection(value: Any) -> CompactionSourceSelection:
    _require(type(value) is dict)
    basis = _agent(DecisionBasis, value["basis"])
    units = []
    _require(type(value["units"]) is list and 1 <= len(value["units"]) <= 128)
    for item in value["units"]:
        source = next((source for source in basis.sources.sources
                       if canonical_bytes(asdict(source)) == canonical_bytes(item["source"])), None)
        _require(source is not None)
        assert source is not None
        for name in ("unit_id", "origin_run_id", "message_id"):
            validate("common.schema.json", item[name], "Id", version=2)
        for name, minimum in (("ordinal", 0), ("message_version", 1), ("size_bytes", 1)):
            _require(type(item[name]) is int and minimum <= item[name] <= 9007199254740991)
        _require(item["origin_status"] in {"succeeded", "failed", "cancelled"})
        validate("common.schema.json", item["unit_sha256"], "Hash", version=2)
        unit = SelectedFormalResult(item["unit_id"], item["ordinal"], item["unit_sha256"], source,
            item["origin_run_id"], item["origin_status"], item["message_id"], item["message_version"],
            item["size_bytes"], None if item["original_ref"] is None else ArtifactRef(**item["original_ref"]))
        _same(asdict(unit), item)
        units.append(unit)
    result = CompactionSourceSelection(value["selection_id"], value["policy_id"],
        _graph(GraphIdentity, value["identity"]), _agent(ModelRoleRequest, value["requested_role"]),
        value["workspace_id"], value["session_id"], value["config_hash"], basis,
        ArtifactRef(**value["input_ref"]), ArtifactRef(**value["manifest_ref"]),
        ArtifactRef(**value["assembly_ref"]), ArtifactRef(**value["exposure_ref"]),
        tuple(units))
    _same(asdict(result), value)
    _require(len({unit.unit_id for unit in units}) == len(units)
             and len({unit.source.source_id for unit in units}) == len(units)
             and sum(unit.size_bytes for unit in units) <= 512 * 1024)
    return result


def _boundary(value: Any) -> StoppedRolePreparation:
    result = StoppedRolePreparation(_graph(GraphPosition, value["position"]),
        _graph(GraphPosition, value["origin"]), _agent(ModelRoleRequest, value["request"]),
        value["trigger_ref"], value["step_id"], value["applied_input_seq"], value["context_revision"])
    for count in (result.applied_input_seq, result.context_revision):
        _require(type(count) is int and 0 <= count <= 9007199254740991)
    _same(asdict(result), value)
    return result


def _material(tx: SqliteUnitOfWork, selection: CompactionSourceSelection,
              context: dict[str, Any], selection_sha256: str) -> str:
    command = {"selection_id": selection.selection_id, "selection_sha256": selection_sha256,
               "format": "devflow.compaction-material-binding.v1"}
    response = _receipt(tx, "compaction_material:" + selection.identity.run_id,
                        selection.requested_role.request_id, command)
    _require(set(response) == {"sha256", "format", "selection_sha256", "material_sha256", "data", "facts"})
    binding = {key: value for key, value in response.items() if key != "sha256"}
    digest = sha256(canonical_bytes(binding)).hexdigest()
    _require(response["sha256"] == digest and context["material_sha256"] == digest)
    _require(response["format"] == command["format"] and response["selection_sha256"] == selection_sha256)
    data = response["data"]
    _require(set(data) == {"sha256", "size_bytes", "context_sha256", "material_sha256", "facts_sha256"})
    _require(type(data["size_bytes"]) is int and 0 < data["size_bytes"] <= 64 * 1024)
    for digest_value in (response["material_sha256"], data["sha256"], data["facts_sha256"]):
        validate("common.schema.json", digest_value, "Hash", version=2)
    _same(data["context_sha256"], selection.basis.sources.context_sha256)
    _same(data["material_sha256"], response["material_sha256"])
    _same([data["sha256"], data["facts_sha256"]], [context["data_sha256"], context["facts_sha256"]])
    _require(type(response["facts"]) is list and len(response["facts"]) == len(selection.units))
    factual = []
    for unit, fact in zip(selection.units, response["facts"], strict=True):
        _require(set(fact) == {"source_id", "kind", "reference", "size_bytes"})
        reference = fact["reference"]
        _require(set(reference) == {"fact_id", "category", "excerpt_ids", "projection_sha256"})
        validate("common.schema.json", reference["projection_sha256"], "Hash", version=2)
        _same([fact["source_id"], fact["kind"], reference["fact_id"], reference["category"], reference["excerpt_ids"]],
              [unit.source.source_id, "FormalResultMetadata", "formal_result_" + reference["projection_sha256"], "execution", [unit.unit_id]])
        _require(type(fact["size_bytes"]) is int and 0 < fact["size_bytes"] <= 1_048_576)
        metadata = asdict(HistoricalRunResult(unit.origin_run_id, cast(Literal["succeeded", "failed", "cancelled"], unit.origin_status),
            unit.message_id, unit.message_id, unit.message_version, unit.source.sha256,
            selection.session_id, selection.workspace_id, unit.source, ""))
        metadata.pop("content")
        content = canonical_bytes({"format": FORMAL_FACT_FORMAT, "result": metadata,
                                   "source_size_bytes": unit.size_bytes})
        _same([sha256(content).hexdigest(), len(content)], [reference["projection_sha256"], fact["size_bytes"]])
        factual.append({"reference": reference, "source_id": unit.source.source_id,
                        "kind": fact["kind"], "content": content.decode()})
    _require(sha256(canonical_bytes(factual)).hexdigest() == data["facts_sha256"])
    return digest


def _original_selection(tx: SqliteUnitOfWork, selection: CompactionSourceSelection,
                        assembly: sqlite3.Row) -> None:
    run = tx.execute("SELECT r.workspace_id,r.session_id,c.config_hash,c.config_snapshot "
        "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
        (selection.identity.run_id,)).fetchone()
    _require(run is not None)
    assert run is not None
    _same(list(run)[:3], [selection.workspace_id, selection.session_id, selection.config_hash])
    _require(sha256(run["config_snapshot"].encode()).hexdigest() == selection.config_hash)
    manifest = decode_context_document("ContextManifest", assembly["manifest"].encode())
    _require(manifest["role"] == selection.requested_role.role)
    selected_ids = {unit.unit_id for unit in selection.units}
    indices = [index for index, unit in enumerate(manifest["units"]) if unit["unit_id"] in selected_ids]
    _require(len(indices) == len(selection.units) and indices == list(range(indices[0], indices[0] + len(indices))))
    for unit, index in zip(selection.units, indices, strict=True):
        item = manifest["units"][index]
        _same([item["unit_id"], item["ordinal"], item["unit_sha256"], item["source_ids"], item["selected"], item["mandatory"]],
              [unit.unit_id, unit.ordinal, unit.unit_sha256, [unit.source.source_id], True, False])
        _require(unit.origin_run_id != selection.identity.run_id and unit.message_id == unit.source.source_id)
        if unit.original_ref is not None:
            _reference(tx, unit.origin_run_id, asdict(unit.original_ref))


def _load(tx: SqliteUnitOfWork, identity: GraphIdentity, original: ModelRoleRequest,
          row: sqlite3.Row) -> CompactionRecord:
    binding = _object(row["binding"], row["binding_hash"])
    context_row = tx.execute("SELECT * FROM compaction_contexts WHERE assembly_id=? AND run_id=?",
                             (row["id"], identity.run_id)).fetchone()
    role = tx.execute("SELECT * FROM agent_role_requests WHERE id=? AND run_id=?",
                      (original.request_id, identity.run_id)).fetchone()
    _require(context_row is not None and role is not None)
    assert context_row is not None and role is not None
    context_binding = _object(context_row["binding"], context_row["binding_hash"])
    selection = _selection(context_binding["original"])
    _same(asdict(selection.identity), asdict(identity))
    _same(asdict(selection.requested_role), asdict(original))
    _require(original.role in {"planner", "actor", "evaluator", "reporter"}
             and selection.basis.sources.assembly_id == original.request_id
             and selection.basis.run_id == identity.run_id
             and selection.basis.execution_epoch == identity.execution_epoch
             and row["id"] != original.request_id)
    _require(tx.execute("SELECT 1 FROM compaction_contexts WHERE assembly_id=?",
                        (original.request_id,)).fetchone() is None)
    original_assembly = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
                                   (original.request_id, identity.run_id)).fetchone()
    original_basis = tx.execute("SELECT basis FROM agent_context_bindings WHERE assembly_id=? AND run_id=?",
                               (original.request_id, identity.run_id)).fetchone()
    assembly = tx.execute("SELECT * FROM generic_context_assemblies WHERE assembly_id=? AND run_id=?",
                          (row["id"], identity.run_id)).fetchone()
    _require(original_assembly is not None and original_basis is not None and assembly is not None)
    assert original_assembly is not None and original_basis is not None and assembly is not None
    _require(original_basis[0] == encode_agent_document(selection.basis).decode())
    registered_original, registered = _registered(tx, original_assembly), _registered(tx, assembly)
    _original_selection(tx, selection, original_assembly)
    _same(asdict(registered_original), {"run_id": identity.run_id, "guard": asdict(selection.basis.sources),
        **{key: asdict(getattr(selection, key)) for key in ("input_ref", "manifest_ref", "assembly_ref", "exposure_ref")}})
    command = {"identity": asdict(identity), "request": asdict(original),
               "unit_ids": [unit.unit_id for unit in selection.units], "policy_id": _POLICY}
    _require(selection.policy_id == _POLICY and selection.selection_id == "selection_" + sha256(canonical_bytes(command)).hexdigest())
    selected = {"format": "devflow.compaction-source-selection.v1", "selection": asdict(selection)}
    selection_hash = sha256(canonical_bytes(selected)).hexdigest()
    _same(_receipt(tx, "compaction_selection:" + identity.run_id, original.request_id, command),
          {"sha256": selection_hash, **selected})
    _require(context_binding["selection_sha256"] == selection_hash)
    material_hash = _material(tx, selection, context_binding, selection_hash)
    _require(row["id"] == "compaction_" + sha256(canonical_bytes([asdict(identity), asdict(original), material_hash])).hexdigest())
    original_dispatch = _original_dispatch(original_assembly["dispatch_spec"])
    _require(original_dispatch.sha256 == original_assembly["dispatch_hash"])
    seed = _receipt(tx, "compaction_context_seed:" + identity.run_id, original.request_id,
        {"material_sha256": material_hash, "original_dispatch_sha256": original_dispatch.sha256,
         "instruction": FrozenModelDispatchSpec._compaction_instruction()})
    _require(set(seed) == {"instruction_ref", "exposure_ref"})
    instruction = _reference(tx, identity.run_id, seed["instruction_ref"])
    exposure = _reference(tx, identity.run_id, seed["exposure_ref"])
    exposure_row = tx.execute("SELECT * FROM context_tool_exposures WHERE exposure_id=? AND run_id=?",
                              (exposure.artifact_id, identity.run_id)).fetchone()
    _require(exposure_row is not None)
    assert exposure_row is not None
    exposure_document = decode_context_v1("ModelToolExposure", exposure_row["exposure"].encode())
    _require(sha256(exposure_row["exposure"].encode()).hexdigest() == exposure.sha256
             and len(exposure_row["exposure"].encode()) == exposure.size_bytes
             and exposure_row["exposure_hash"] == exposure.sha256
             and exposure_row["config_hash"] == selection.config_hash
             and exposure_document["role"] == "compactor" and exposure_document["entries"] == [])
    _same(loads(exposure_row["profile"]), original_dispatch.document()["model_binding"]["profile"])
    fixed_instruction = compaction_instruction()
    _require(instruction.classification == "restricted_raw" and instruction.sha256 == fixed_instruction.sha256
             and instruction.size_bytes == len(fixed_instruction.content))
    dispatch = _summary_dispatch(original_dispatch, exposure)
    _require(assembly["dispatch_spec"].encode() == dispatch.content and assembly["dispatch_hash"] == dispatch.sha256)
    expected_context = {"format": "devflow.compaction-context.v1", "original": asdict(selection),
        "selection_sha256": selection_hash, "material_sha256": material_hash,
        "data_sha256": context_binding["data_sha256"], "facts_sha256": context_binding["facts_sha256"],
        "instruction": dispatch.document()["instruction_binding"], "instruction_ref": asdict(instruction),
        "context": asdict(registered), "dispatch_sha256": dispatch.sha256}
    _same(context_binding, expected_context)
    _same([context_row["task_request_id"], context_row["task_context_id"], context_row["instruction_ref"]],
          [original.request_id, original.request_id, instruction.artifact_id])
    scope = {"run_id": identity.run_id, "workspace_id": selection.workspace_id,
             "execution_epoch": identity.execution_epoch, "based_input_seq": selection.basis.applied_input_seq,
             "context_revision": selection.basis.context_revision}
    for current in (assembly, original_assembly):
        _require(current["identity"] == canonical_bytes(asdict(identity)).decode())
        _same(_object(current["context"]), scope)
    manifest = decode_context_document("ContextManifest", assembly["manifest"].encode())
    _same(manifest["context"], scope)
    _require(manifest["role"] == "compactor" and len(manifest["units"]) == 2)
    _same([unit["source_ids"] for unit in manifest["units"]],
          [[instruction.artifact_id], [unit.source.source_id for unit in selection.units]])
    _same([(unit["unit_id"], unit["ordinal"], unit["mandatory"], unit["selected"]) for unit in manifest["units"]],
          [("instruction", 0, True, True), ("data", 1, True, True)])
    _same(asdict(registered.exposure_ref), asdict(exposure))
    expected_sources = [SourceVersion(instruction.artifact_id, selection.workspace_id, 1, 1,
                                     instruction.sha256), *(unit.source for unit in selection.units)]
    _same([asdict(source) for source in registered.guard.sources],
          [asdict(source) for source in sorted(expected_sources, key=lambda value: value.source_id)])
    _require(registered.guard.context_sha256 == selection.basis.sources.context_sha256)
    _same(manifest["capacity"], dispatch.document()["capacity"])
    _same(manifest["tool_exposure_ref"], asdict(exposure))
    _require(manifest["model_profile_sha256"] == sha256(canonical_bytes(
        dispatch.document()["model_binding"]["profile"])).hexdigest())
    boundary = _boundary(binding["boundary"])
    _same(asdict(boundary.request), asdict(original))
    _same(asdict(boundary.position.identity), asdict(identity))
    _same(asdict(boundary.origin.identity), asdict(identity))
    _same([boundary.applied_input_seq, boundary.context_revision],
          [selection.basis.applied_input_seq, selection.basis.context_revision])
    _same([role["role"], role["purpose_ref"], role["plan_step_id"], role["based_input_seq"], role["context_revision"]],
          [original.role, boundary.trigger_ref, boundary.step_id, boundary.applied_input_seq, boundary.context_revision])
    _require(original.purpose_ref == boundary.trigger_ref and role["origin"] == encode_graph_document(boundary.origin).decode()
             and role["identity"] == canonical_bytes(asdict(identity)).decode())
    summary = ModelRoleRequest(row["id"], "compactor", selection.selection_id)
    expected = {"format": "devflow.compaction-model-request.v1", "boundary": asdict(boundary),
        "summary_request": asdict(summary), "context_id": row["id"], "context_binding_sha256": context_row["binding_hash"],
        "context_ref": asdict(registered.input_ref), "dispatch_sha256": dispatch.sha256,
        "task_request_sha256": sha256(canonical_bytes(dict(role))).hexdigest(), "limits_ref": selection.config_hash}
    _same(binding, expected)
    _require(row["identity"] == canonical_bytes(asdict(identity)).decode()
             and row["origin"] == encode_graph_document(boundary.position).decode()
             and row["request"] == encode_agent_document(summary).decode())
    request = CompactionRequest(identity, original, summary, registered.input_ref, context_row["binding_hash"],
                                "compaction_request_" + row["binding_hash"])
    return CompactionRecord(request, replace(selection.basis, sources=registered.guard), selection.basis,
                            registered, dispatch, boundary, row["binding_hash"], selection, selection_hash)


def load_compaction_record(tx: SqliteUnitOfWork, identity: GraphIdentity,
                           original_request: ModelRoleRequest) -> CompactionRecord | None:
    """Read a registered original task, or None when it has no summary request."""
    try:
        encode_graph_document(identity)
        encode_agent_document(original_request)
        _require(original_request.role in {"planner", "actor", "evaluator", "reporter"})
        row = tx.execute("SELECT * FROM compaction_model_requests WHERE run_id=? AND task_request_id=?",
                         (identity.run_id, original_request.request_id)).fetchone()
        return None if row is None else _load(tx, identity, original_request, row)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(_CORRUPT) from error


def require_compaction_record(tx: SqliteUnitOfWork, identity: GraphIdentity,
                              summary_request: ModelRoleRequest) -> CompactionRecord:
    """Require the complete original summary binding; absence is corruption."""
    try:
        encode_graph_document(identity)
        encode_agent_document(summary_request)
        _require(summary_request.role == "compactor")
        row = tx.execute("SELECT * FROM compaction_model_requests WHERE id=? AND run_id=?",
                         (summary_request.request_id, identity.run_id)).fetchone()
        _require(row is not None)
        assert row is not None
        role = tx.execute("SELECT role,purpose_ref FROM agent_role_requests WHERE id=? AND run_id=?",
                          (row["task_request_id"], identity.run_id)).fetchone()
        _require(role is not None)
        assert role is not None
        record = _load(tx, identity, ModelRoleRequest(row["task_request_id"], role["role"], role["purpose_ref"]), row)
        _same(asdict(summary_request), asdict(record.request.summary_request))
        return record
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(_CORRUPT) from error
