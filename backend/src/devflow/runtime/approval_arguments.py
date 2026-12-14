"""Validate an approval against its durable call and immutable catalog schema."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import sqlite3
from typing import Any, cast

from contracts.tools import validate_tool_arguments
from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.tools import ArtifactRef as WireRef, ToolRef
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes, digest


_CALL = ("id", "run_id", "execution_epoch", "worker_id", "request_hash", "request", "tool_id", "tool_version",
         "tool_ref", "operation", "based_input_seq", "context_revision", "arguments_artifact_id", "source_artifact_id")


@dataclass(frozen=True, slots=True)
class ApprovalArguments:
    call_id: str
    config: bytes
    call: bytes | None
    definition: bytes | None

    @classmethod
    def prepare(cls, database: SqliteDatabase, store: LocalArtifactStore, identity: GraphIdentity, *,
                worker_id: str, call_id: str, arguments_ref: ArtifactRef, arguments: Any,
                review: dict[str, Any], based_input_seq: int, context_revision: int) -> ApprovalArguments:
        with database.snapshot() as connection:
            configuration = connection.execute("SELECT config_snapshot FROM run_configurations WHERE run_id=?",
                                               (identity.run_id,)).fetchone()
            call = connection.execute("SELECT * FROM tool_calls WHERE id=?", (call_id,)).fetchone()
        if configuration is None:
            raise AdmissionDenied("EXECUTION_IDENTITY_CONFLICT")
        config = loads(configuration["config_snapshot"])
        encoded_config = canonical_bytes(config)
        if call is None:
            # Historical review-only callers have no executable tools in their Run.
            if config["tools"]:
                raise AdmissionDenied("APPROVAL_CALL_REQUIRED")
            validate_tool_arguments(review["tool_name"], review["tool_version"], arguments)
            return cls(call_id, encoded_config, None, None)
        request = loads(call["request"])
        tool = cast(ToolRef, loads(call["tool_ref"]))
        if (call["status"] != "planned" or call["reservation_id"] is not None
                or call["run_id"] != identity.run_id or call["execution_epoch"] != identity.execution_epoch
                or call["worker_id"] != worker_id or request["identity"] != asdict(identity)
                or request["call_id"] != call_id or request["tool"] != tool
                or request["operation"] != call["operation"]
                or (call["tool_id"], call["tool_version"]) != (tool["tool_id"], tool["version"])
                or call["request_hash"] != digest(request)
                or call["arguments_artifact_id"] != arguments_ref.artifact_id
                or canonical_bytes(request["arguments"]) != canonical_bytes(arguments)
                or (call["based_input_seq"], call["context_revision"], request["based_input_seq"], request["context_revision"])
                    != (based_input_seq, context_revision, based_input_seq, context_revision)):
            raise AdmissionDenied("APPROVAL_CALL_MISMATCH")
        # The generic patch gateway predates named native tools.  Its durable
        # Run allowlist binds the exact ToolRef, while the request keeps the
        # historical apply_patch operation.  Preserve that explicit alias only
        # for this old request shape; named text writes remain exact.
        configured = any(item["tool"] == tool for item in config["tools"])
        short_name = tool["tool_id"].removeprefix("native.")
        legacy = tool["tool_id"] in {"native.apply_patch", "native.execute_process"}
        historical_patch = (configured and request["operation"] == "apply_patch"
                            and "patch_operation" not in request
                            and review["tool_name"] == "apply_patch"
                            and review["tool_version"] == 1)
        if not configured or ((review["tool_name"], review["tool_version"]) not in {
                (tool["tool_id"], tool["version"]), (short_name, 1 if legacy else tool["version"])}
                and not historical_patch):
            raise AdmissionDenied("APPROVAL_REVIEW_MISMATCH")

        def reader(reference: WireRef, maximum: int) -> bytes:
            if reference["size_bytes"] > maximum:
                raise AdmissionDenied("APPROVAL_ARGUMENTS_TOO_LARGE")
            return store.read_catalog(ArtifactRef(**reference), owner_id=config["catalog_owner_id"])

        metadata = SqliteToolMetadata(database, owner_id=config["catalog_owner_id"], reader=reader)
        registry = ToolRegistry(metadata.read_artifact, metadata.availability)
        registry.register(tool)
        definition = registry.resolve(config["catalog"], tool)
        registry.schemas.validate(definition["input_schema"], arguments, definition["limits"]["max_argument_bytes"])
        source = ArtifactRef(**request["source_ref"])
        if source.classification != "restricted_raw" or source.artifact_id != call["source_artifact_id"]:
            raise AdmissionDenied("TOOL_SOURCE_INVALID")
        store.read_internal(source, run_id=identity.run_id)
        return cls(call_id, encoded_config, canonical_bytes({key: call[key] for key in _CALL}), canonical_bytes(definition))

    def recheck(self, tx: SqliteUnitOfWork, run: sqlite3.Row) -> None:
        if canonical_bytes(loads(run["config_snapshot"])) != self.config:
            raise AdmissionDenied("POLICY_CHANGED")
        call = tx.execute("SELECT * FROM tool_calls WHERE id=?", (self.call_id,)).fetchone()
        if self.call is None:
            if call is not None:
                raise AdmissionDenied("APPROVAL_CALL_MISMATCH")
            return
        if (call is None or call["status"] != "planned" or call["reservation_id"] is not None
                or canonical_bytes({key: call[key] for key in _CALL}) != self.call):
            raise AdmissionDenied("APPROVAL_CALL_MISMATCH")
        config = loads(self.config)
        tool = loads(call["tool_ref"])
        entry = next((item for item in config["tools"] if item["tool"] == tool), None)
        available = tx.execute("SELECT d.tool_ref,d.definition,a.status,a.revision FROM tool_definitions d "
            "JOIN tool_availability a USING(tool_id,version,owner_id) WHERE d.tool_id=? AND d.version=? AND d.owner_id=?",
            (tool["tool_id"], tool["version"], config["catalog_owner_id"])).fetchone()
        if (entry is None or available is None or loads(available["tool_ref"]) != tool
                or canonical_bytes(loads(available["definition"])) != self.definition
                or available["status"] != "enabled" or available["revision"] != entry["availability_revision"]):
            raise AdmissionDenied("TOOL_AVAILABILITY_CHANGED")
        request = loads(call["request"])
        source = request["source_ref"]
        committed = tx.execute("SELECT content_hash,size,classification FROM artifacts WHERE id=? AND run_id=?",
            (source["artifact_id"], run["id"])).fetchone()
        if committed is None or tuple(committed) != (source["sha256"], source["size_bytes"], source["classification"]):
            raise AdmissionDenied("TOOL_SOURCE_INVALID")
