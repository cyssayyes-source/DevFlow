"""Pure compactor input candidates, without source or publication authority."""

from dataclasses import dataclass

from .artifacts import ArtifactRef
from .compaction_response import CompactionAttemptProtocol


@dataclass(frozen=True, slots=True)
class PreparedCompactionData:
    """One bounded data message, never a trusted instruction or adopted memory."""

    content: bytes
    sha256: str
    context_sha256: str
    material_sha256: str
    facts_sha256: str


@dataclass(frozen=True, slots=True)
class ParsedCompactionInput:
    """Exact loaded data containment in an original request's input artifact.

    Runtime still owns selection, instructions, original artifact access and
    actual dispatch. A parsed input is not a prepared model or summary receipt.
    """

    protocol: CompactionAttemptProtocol
    request_sha256: str
    input_ref: ArtifactRef
    data: PreparedCompactionData
    message_index: int
    sha256: str
