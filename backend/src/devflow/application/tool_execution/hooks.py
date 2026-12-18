"""Application lifecycle for native tool hooks."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import cast

from contracts.validation import loads
from devflow.tools.types import ArtifactRef as WireRef, HookDecision, HookView, ToolHookPort
from devflow.tools.validation import canonical_bytes, validate_harness


HookBinding = tuple[str, ToolHookPort]
HookViewEncoder = Callable[[HookView], HookView]
HookEvidenceReader = Callable[[WireRef, str], Awaitable[None]]
HookAuditSink = Callable[[str, str, str | None, WireRef | None], None]


async def run_before_hooks(
    hooks: tuple[HookBinding, ...],
    view: HookView,
    *,
    run_id: str,
    evidence_reader: HookEvidenceReader,
    audit_sink: HookAuditSink,
    encode_view: HookViewEncoder,
) -> str | None:
    """Run bounded before-call hooks and return their first veto reason."""
    for name, hook in hooks:
        try:
            async with asyncio.timeout(5):
                decision: HookDecision = await hook.before_call(encode_view(view))
            validate_harness("HookDecision", decision)
            evidence = decision["evidence_ref"] if decision["kind"] == "veto" else None
            if evidence is not None:
                await evidence_reader(evidence, run_id)
            reason = decision["reason_code"] if decision["kind"] == "veto" else None
            outcome = decision["kind"]
        except Exception:
            outcome, reason, evidence = "veto", "TOOL_HOOK_FAILED", None

        audit_sink(name, outcome, reason, evidence)
        if outcome == "veto":
            return reason or "TOOL_HOOK_VETO"
    return None


def encode_hook_view(view: HookView) -> HookView:
    """Make a detached validated payload before crossing into hook code."""
    return cast(HookView, loads(canonical_bytes(view)))
