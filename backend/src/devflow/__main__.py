"""Owned desktop child; startup authentication arrives through its private pipe."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import sys

from devflow.api.pipe import read_startup_pipe
from devflow.api.owner import OwnerWatch


def main() -> int:
    parser = argparse.ArgumentParser(description="DevFlow owned desktop backend")
    parser.add_argument("--desktop", action="store_true", required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--owner-fd", type=int, choices=(3,))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--desktop-readonly-agent", action="store_true",
        help="Enable the fixed read-only Agent and native-confirmation configuration APIs")
    mode.add_argument("--desktop-logical-agent", action="store_true",
        help="Enable the logical-loop read-only Agent and main-owned send APIs")
    mode.add_argument("--desktop-logical-tools-agent", action="store_true",
        help="Enable the reviewed logical Agent with original per-call tool approval")
    mode.add_argument("--desktop-compaction-agent", action="store_true",
        help="Enable the versioned logical Agent with automatic formal-history compaction")
    arguments = parser.parse_args()
    owner: OwnerWatch | None = None
    try:
        if not arguments.data_dir.is_absolute():
            raise ValueError("Data directory must be absolute")
        if (arguments.desktop_readonly_agent or arguments.desktop_logical_agent
                or arguments.desktop_logical_tools_agent or arguments.desktop_compaction_agent) and arguments.owner_fd != 3:
            raise ValueError("Agent mode requires the original desktop owner pipe")
        if arguments.owner_fd is not None:
            owner = OwnerWatch(arguments.owner_fd)
        document = read_startup_pipe(sys.stdin.buffer, protocol_version=2 if owner is not None else 1)
        # Load optional runtime dependencies only after the private pipe validates.
        from devflow.bootstrap import run_desktop
        from devflow.application.runs.history import ACTIVE_SELECTION, SHADOW_SELECTION
        selection = ACTIVE_SELECTION if arguments.desktop_compaction_agent else None
        if arguments.desktop_logical_tools_agent or arguments.desktop_logical_agent:
            modes = {"legacy": None, "shadow": SHADOW_SELECTION, "active": ACTIVE_SELECTION}
            selection = modes.get(os.environ.get("DEVFLOW_CONTEXT_SELECTION", "shadow"), SHADOW_SELECTION)
        asyncio.run(run_desktop(arguments.data_dir, document, owner_watch=owner,
            readonly_agent=arguments.desktop_readonly_agent, logical_agent=arguments.desktop_logical_agent,
            logical_tools_agent=arguments.desktop_logical_tools_agent, compaction_agent=arguments.desktop_compaction_agent,
            context_selection=selection, memory_recall=os.environ.get("DEVFLOW_MEMORY_RECALL") == "1"))
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception:
        # Raw exceptions may contain workspace paths or inherited configuration.
        sys.stderr.write("DEVFLOW_BACKEND_STARTUP_OR_RUNTIME_FAILED\n")
        return 1
    finally:
        if owner is not None:
            owner.close()


if __name__ == "__main__":
    raise SystemExit(main())
