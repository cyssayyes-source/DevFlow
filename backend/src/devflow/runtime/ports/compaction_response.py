"""Original model-response bindings; neither adoption nor summary publication."""

from dataclasses import dataclass
from typing import Literal

from .artifacts import ArtifactRef
from .compaction_facts import ParsedFactualCompactionSummary


CompactionAttemptProtocol = Literal["model.v2", "model-attempt.v1"]


@dataclass(frozen=True, slots=True)
class ParsedCompactionResponse:
    """Pure candidate retaining complete envelope digests and original raw ref.

    Runtime must supply the original request/result, prove accepted retirement,
    and bind the selected material to the actual input. This value grants none
    of those facts and cannot be consumed as a ready/adopted summary.
    """

    protocol: CompactionAttemptProtocol
    request_sha256: str
    result_sha256: str
    response_ref: ArtifactRef
    summary: ParsedFactualCompactionSummary
    sha256: str
