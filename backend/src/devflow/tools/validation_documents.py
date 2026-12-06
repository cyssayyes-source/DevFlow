"""Bounded canonical documents for internal validation facts."""

from typing import Any

from contracts.validation import loads
from devflow.runtime.ports.validation_facts import EvidenceDocument, ValidationFactsError
from .validation import canonical_bytes


def canonical_document(value: Any, *, maximum: int = 4 * 1024 * 1024) -> EvidenceDocument:
    return EvidenceDocument(canonical_bytes(value, maximum))


def read_document(document: EvidenceDocument, *, maximum: int = 4 * 1024 * 1024) -> dict[str, Any]:
    if len(document.content) > maximum:
        raise ValidationFactsError("EVIDENCE_DOCUMENT_LIMIT")
    value = loads(document.content)
    if not isinstance(value, dict):
        raise ValidationFactsError("EVIDENCE_DOCUMENT_INVALID")
    if canonical_document(value, maximum=maximum) != document:
        raise ValidationFactsError("EVIDENCE_DOCUMENT_NONCANONICAL")
    return value
