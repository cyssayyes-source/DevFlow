"""Fixed compaction instruction and loaded input correspondence, without I/O."""

from dataclasses import dataclass

from devflow.context.compaction_contracts import ParsedCompactionInput


@dataclass(frozen=True, slots=True)
class CompactionInstruction:
    """Code-owned candidate bytes, never instructions supplied by source text."""

    version: str
    schema_bytes: bytes
    content: bytes
    sha256: str


@dataclass(frozen=True, slots=True)
class ParsedInstructedCompactionInput:
    """Exact instruction/data in one original input, not dispatch authority.

    Runtime still owns instruction registration, authorized selection, current
    sources, model admission and summary publication. No role is enabled here.
    """

    input: ParsedCompactionInput
    instruction: CompactionInstruction
    sha256: str
