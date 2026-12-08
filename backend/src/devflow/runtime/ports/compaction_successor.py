"""Original pending successor facts; neither a logical step nor send authority."""

from dataclasses import dataclass

from .agent import ModelRoleRequest
from .artifacts import ArtifactRef
from .compaction_request import CompactionRequest
from .context import InputMeasurement, SourceGuard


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
