"""Internal validation observations; runtime owns provenance and applicability."""

from dataclasses import dataclass
import hashlib
from typing import Literal

from devflow.application.tool_execution.backend_process import BackendProcessIdentity
from devflow.workspaces.models import FileIdentity


SELECTION_VERSION = "validation-selection.v1"
CANONICAL_VERSION = "validation-canonical-json.v1"
REPORT_PROFILE = "unittest-json.v1"


class ValidationFactsError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class EvidenceDocument:
    """Restricted candidate bytes; a caller cannot supply a separate naked hash."""

    content: bytes

    def __post_init__(self) -> None:
        if type(self.content) is not bytes or len(self.content) > 16 * 1024 * 1024:
            raise ValidationFactsError("EVIDENCE_DOCUMENT_LIMIT")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


@dataclass(frozen=True, slots=True)
class ValidationLimits:
    max_entries: int = 2000
    max_depth: int = 32
    max_file_bytes: int = 8 * 1024 * 1024
    max_total_bytes: int = 64 * 1024 * 1024
    max_document_bytes: int = 4 * 1024 * 1024
    max_cases: int = 2000
    max_distributions: int = 128

    def __post_init__(self) -> None:
        for value, maximum in ((self.max_entries, 10000), (self.max_depth, 64),
                               (self.max_file_bytes, 64 * 1024 * 1024),
                               (self.max_total_bytes, 256 * 1024 * 1024),
                               (self.max_document_bytes, 16 * 1024 * 1024),
                               (self.max_cases, 10000), (self.max_distributions, 512)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValidationFactsError("INVALID_VALIDATION_LIMIT")


@dataclass(frozen=True, slots=True)
class ManifestSelection:
    scope_id: str
    roots: tuple[str, ...]
    required_files: tuple[str, ...] = ()
    excluded_roots: tuple[str, ...] = ()
    version: str = SELECTION_VERSION


@dataclass(frozen=True, slots=True)
class ManifestEntry:
    path: str
    state: Literal["present", "absent", "unknown"]
    sha256: str | None
    size_bytes: int | None
    identity: FileIdentity | None
    modified_ns: int | None


@dataclass(frozen=True, slots=True)
class InputManifest:
    selection: ManifestSelection
    root_identity: FileIdentity
    entries: tuple[ManifestEntry, ...]
    coverage: Literal["complete", "incomplete"]
    uncertainty_reasons: tuple[str, ...]
    observed_changes: tuple[str, ...]
    document: EvidenceDocument
    input_fingerprint: EvidenceDocument


@dataclass(frozen=True, slots=True)
class EnvironmentSelection:
    distributions: tuple[str, ...] = ()
    environment_names: tuple[str, ...] = ()
    configuration: tuple[tuple[str, str], ...] = ()
    version: str = SELECTION_VERSION


@dataclass(frozen=True, slots=True)
class EnvironmentFacts:
    process: BackendProcessIdentity | None
    executable: str
    executable_sha256: str | None
    version: str
    selection: EnvironmentSelection
    uncertainty_reasons: tuple[str, ...]
    document: EvidenceDocument
    fingerprint: EvidenceDocument


TestOutcome = Literal["success", "failure", "error", "skipped", "expected_failure", "unexpected_success"]


@dataclass(frozen=True, slots=True)
class TestCaseFact:
    ordinal: int
    case_id: str
    execution: int
    outcomes: tuple[TestOutcome, ...]


@dataclass(frozen=True, slots=True)
class UnittestReport:
    nonce: str
    call_id: str
    runner_path: str
    runner_sha256: str
    started_ns: int
    finished_ns: int
    argv: tuple[str, ...]
    cwd: str
    before_environment: EnvironmentFacts
    after_environment: EnvironmentFacts
    cases: tuple[TestCaseFact, ...]
    tests: int
    failures: int
    errors: int
    skipped: int
    expected_failures: int
    unexpected_successes: int
    raw: EvidenceDocument


@dataclass(frozen=True, slots=True)
class ValidationEvidence:
    """No passed/failed applicability decision is represented by this DTO."""

    pre_manifest: InputManifest
    post_manifest: InputManifest
    report: UnittestReport | None
    report_document: EvidenceDocument | None
    uncertainty_reasons: tuple[str, ...]
    observed_changes: tuple[str, ...]
    document: EvidenceDocument
