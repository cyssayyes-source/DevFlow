"""Original historical-source observations, without summary or removal authority."""

from dataclasses import dataclass

from devflow.agent.decisions import DecisionBasis

from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.context.compaction_source_ports import CompactionLeafSource, PreparedCompactionSources
from devflow.context.compaction_fact_ports import LoadedCompactionFact
from devflow.context.compaction_contracts import PreparedCompactionData
from devflow.context.ports import SourceVersion
from devflow.agent.state.ports import GraphIdentity


@dataclass(frozen=True, slots=True)
class SelectedFormalResult:
    unit_id: str
    ordinal: int
    unit_sha256: str
    source: SourceVersion
    origin_run_id: str
    origin_status: str
    message_id: str
    message_version: int
    size_bytes: int
    original_ref: ArtifactRef | None


@dataclass(frozen=True, slots=True)
class SelectedHistoricalUser(SelectedFormalResult):
    """A trigger or applied input sharing the terminal Run of its closing result."""

    input_entry_id: str | None
    validation_status: str | None = None


@dataclass(frozen=True, slots=True)
class CompactionSourceSelection:
    """An immutable selection receipt, not permission to replace its input.

    Formal result text remains a historical claim. Its original terminal status
    is retained separately and does not establish execution/validation success.
    """

    selection_id: str
    policy_id: str
    identity: GraphIdentity
    requested_role: ModelRoleRequest
    workspace_id: str
    session_id: str
    config_hash: str
    basis: DecisionBasis
    input_ref: ArtifactRef
    manifest_ref: ArtifactRef
    assembly_ref: ArtifactRef
    exposure_ref: ArtifactRef
    units: tuple[SelectedFormalResult, ...]


@dataclass(frozen=True, slots=True)
class LoadedCompactionSelection:
    selection: CompactionSourceSelection
    sha256: str
    originals: tuple[CompactionLeafSource, ...]


@dataclass(frozen=True, slots=True)
class PreparedCompactionSelection:
    """Original whole-source material and facts, without summary/send authority."""

    original: CompactionSourceSelection
    selection_sha256: str
    material: PreparedCompactionSources
    facts: tuple[LoadedCompactionFact, ...]
    data: PreparedCompactionData
    sha256: str
