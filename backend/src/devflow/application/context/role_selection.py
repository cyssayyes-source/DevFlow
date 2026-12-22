"""Deterministic preselection of complete interactions before loading their bodies."""

from dataclasses import dataclass, field
import re

from devflow.application.common.errors import AdmissionDenied


@dataclass(frozen=True, slots=True)
class Candidate:
    """One frozen history turn or one indivisible call/result/continuation group.

    The owner supplies a read key only for a complete, repeatable single-file read,
    including the file identity, content version and range. Text is a ranking hint.
    """

    group_id: str
    kind: str
    ordinal: int
    source_ids: tuple[str, ...]
    size_bytes: int
    message_count: int
    mandatory: bool = False
    text: str = field(default="", repr=False)
    step_id: str | None = None
    failed: bool = False
    read_key: tuple[str, ...] | None = field(default=None, repr=False)
    constrained: bool = False
    fits_message: bool = True


@dataclass(frozen=True, slots=True)
class Decision:
    group_id: str
    selected: bool
    priority: int
    reason: str


# Highest retention first. Lower priorities 0..9 belong to other optional units.
_PREFERENCES = {
    "planner": ("constraint", "current_step", "dependency", "reference", "failed", "recent", "relevant", "history", "replay"),
    "actor": ("current_step", "dependency", "failed", "reference", "constraint", "recent", "relevant", "replay", "history"),
    "evaluator": ("failed", "current_step", "dependency", "constraint", "reference", "recent", "relevant", "replay", "history"),
    "reporter": ("constraint", "failed", "current_step", "dependency", "reference", "recent", "relevant", "history", "replay"),
}
_RECENT_TURNS = 4
_CONSTRAINT = re.compile(r"禁止|不要|不得|必须|不允许|保持兼容|保留|\b(?:must|never|do not|don't|required)\b", re.I)
_TERM = re.compile(
    r"(?:[a-zA-Z_][a-zA-Z0-9_-]*|[\u3400-\u9fff]+)"
    r"(?:/[a-zA-Z0-9_\u3400-\u9fff-]+|\.(?:[a-zA-Z0-9_-]+|[\u3400-\u9fff]+))*"
)


def _terms(text: str) -> tuple[set[str], set[str]]:
    """Separate paths and code symbols from softer word and Chinese bigram matches."""
    text = text.replace("\\", "/")
    references: set[str] = set()
    words: set[str] = set()
    for match in _TERM.finditer(text):
        token = match.group()
        if not token.isascii() and "." not in token and "/" not in token:
            words.update(token[i:i + 2] for i in range(len(token) - 1))
            continue
        word = token.casefold()
        if ("." in token or "/" in token or "_" in token or not token.islower()
                or text.startswith("(", match.end()) or text.startswith("`", match.end())):
            references.add(word)
        if len(word) > 2:
            words.add(word)
    return references, words


def _signals(
    item: Candidate, recent: set[str], query: tuple[set[str], set[str]],
    step_id: str | None, dependencies: tuple[str, ...],
) -> set[str]:
    signals = {item.kind}
    if item.kind == "history":
        if item.group_id in recent:
            signals.add("recent")
        if item.constrained or _CONSTRAINT.search(item.text):
            signals.add("constraint")
    else:
        if item.failed:
            signals.add("failed")
        if item.step_id is not None:
            if item.step_id == step_id:
                signals.add("current_step")
            elif item.step_id in dependencies:
                signals.add("dependency")
    references, words = query
    if references or words:
        names, terms = _terms(item.text)
        if not references.isdisjoint(names) or not references.isdisjoint(terms):
            signals.add("reference")
        elif not words.isdisjoint(terms):
            signals.add("relevant")
    return signals


def select_groups(
    candidates: tuple[Candidate, ...], *, role: str, query: str, step_id: str | None,
    dependencies: tuple[str, ...], source_limit: int, byte_limit: int, message_limit: int,
) -> tuple[Decision, ...]:
    """Spend the remaining candidate budget in priority order and return in input order.

    The caller reserves all fixed units first. The provider still verifies the final
    request, including any expansion of these groups, against its own capacity.
    """
    if role not in _PREFERENCES or len({item.group_id for item in candidates}) != len(candidates):
        raise AdmissionDenied("AGENT_CONTEXT_SELECTION_INVALID")
    for item in candidates:
        if (not item.group_id or item.kind not in {"history", "replay"} or not item.source_ids
                or item.ordinal < 0 or item.size_bytes < 0 or item.message_count < 1):
            raise AdmissionDenied("AGENT_CONTEXT_SELECTION_INVALID")
    history = sorted((item for item in candidates if item.kind == "history"),
                     key=lambda item: (-item.ordinal, item.group_id))
    recent = {item.group_id for item in history[:_RECENT_TURNS]}
    priorities = {name: rank for rank, name in enumerate(reversed(("mandatory", *_PREFERENCES[role])), 10)}
    query_terms = _terms(query)
    reasons = {
        item.group_id: "mandatory" if item.mandatory else max(
            _signals(item, recent, query_terms, step_id, dependencies), key=priorities.__getitem__
        )
        for item in candidates
    }
    ordered = sorted(candidates, key=lambda item: (-priorities[reasons[item.group_id]], -item.ordinal, item.group_id))
    decisions: dict[str, Decision] = {}
    reads: set[tuple[str, ...]] = set()
    for item in ordered:
        reason = reasons[item.group_id]
        priority = priorities[reason]
        key = item.read_key if item.kind == "replay" and not item.failed else None
        omitted = None
        if not item.mandatory and key and key in reads:
            omitted = "duplicate_read"
        elif len(item.source_ids) > source_limit:
            omitted = "source_limit"
        elif not item.fits_message or item.size_bytes > byte_limit:
            omitted = "byte_limit"
        elif item.message_count > message_limit:
            omitted = "message_limit"
        if omitted is not None:
            if item.mandatory:
                raise AdmissionDenied("AGENT_CONTEXT_" + omitted.upper())
            decisions[item.group_id] = Decision(item.group_id, False, priority, omitted)
            continue
        source_limit -= len(item.source_ids)
        byte_limit -= item.size_bytes
        message_limit -= item.message_count
        if key:
            reads.add(key)
        decisions[item.group_id] = Decision(item.group_id, True, priority, reason)
    return tuple(decisions[item.group_id] for item in candidates)
