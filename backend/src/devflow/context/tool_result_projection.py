"""Bounded model-facing excerpts of verified tool result data."""

from __future__ import annotations

from typing import Any

from devflow.tools.validation import canonical_bytes


MAX_INLINE_BYTES = 16 * 1024
_PREVIEW_BYTES = 8 * 1024


def result_preview(data: Any, raw: bytes, tool_id: str) -> dict[str, Any]:
    """Preserve workspace read coordinates, or return a labeled JSON prefix."""
    payload = data.get("data", data) if isinstance(data, dict) else data
    if tool_id == "native.read_file" and isinstance(payload, dict) and isinstance(payload.get("lines"), list):
        lines = []
        remaining = _PREVIEW_BYTES
        for line in payload["lines"]:
            remaining -= len(canonical_bytes(line)) + 1
            if remaining < 0:
                break
            lines.append(line)
        if lines:
            start = payload["start_line"]
            projected = {"data": {key: payload[key] for key in ("path", "start_line", "sha256", "encoding")} |
                                 {"lines": lines}, "projected_line_count": len(lines),
                         "result_line_count": len(payload["lines"])}
            omitted = len(payload["lines"]) - len(lines)
            if omitted:
                projected["reread"] = {"path": payload["path"], "expected_sha256": payload["sha256"],
                                       "start_line": start + len(lines), "max_lines": min(20, omitted)}
            return projected
    preview: dict[str, Any] = {"json_prefix": raw[:_PREVIEW_BYTES].decode("utf-8", errors="ignore")}
    if isinstance(payload, dict) and type(payload.get("exit_code")) is int:
        preview["exit_code"] = payload["exit_code"]
    return preview
