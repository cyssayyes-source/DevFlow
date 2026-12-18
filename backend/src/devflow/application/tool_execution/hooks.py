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
AfterHookAuditSink = Callable[[str, str, str | None], None]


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


async def run_after_hooks(
    hooks: tuple[HookBinding, ...],
    view: HookView,
    projection_ref: WireRef,
    *,
    audit_sink: AfterHookAuditSink,
    encode_view: HookViewEncoder,
) -> None:
    """Run bounded after-call hooks without changing the completed result."""
    for name, hook in hooks:
        try:
            async with asyncio.timeout(5):
                await hook.after_call(encode_view(view), projection_ref)
            outcome, reason = "completed", None
        except Exception:
            outcome, reason = "failed", "TOOL_AFTER_HOOK_FAILED"
        audit_sink(name, outcome, reason)


def encode_hook_view(view: HookView) -> HookView:
    """Make a detached validated payload before crossing into hook code."""
    return cast(HookView, loads(canonical_bytes(view)))
