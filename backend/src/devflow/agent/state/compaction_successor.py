"""Original pending successor facts; neither a logical step nor send authority."""

from dataclasses import dataclass

from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.agent.state.compaction_request import CompactionRequest
from devflow.context.ports import InputMeasurement, SourceGuard


@dataclass(frozen=True, slots=True)
class CompactionSuccessor:
    compaction: CompactionRequest
    request: ModelRoleRequest
    ready_ref: str
    candidate_ref: ArtifactRef
    history_ref: ArtifactRef
    evaluation_ref: ArtifactRef
    input_ref: ArtifactRef
    manifest_ref: ArtifactRef
    assembly_ref: ArtifactRef
    exposure_ref: ArtifactRef
    original_snapshot_ref: ArtifactRef
    source_guard: SourceGuard
    measurement: InputMeasurement
    dispatch_sha256: str
    binding_sha256: str
    receipt_ref: str
