"""The owned desktop child entry point; secrets arrive only through stdin."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import sys

from devflow.api.pipe import read_startup_pipe
from devflow.api.owner import OwnerWatch


def main() -> int:
    parser = argparse.ArgumentParser(description="DevFlow owned desktop backend")
    parser.add_argument("--desktop", action="store_true", required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--owner-fd", type=int, choices=(3,))
    arguments = parser.parse_args()
    owner: OwnerWatch | None = None
    try:
        if not arguments.data_dir.is_absolute():
            raise ValueError("Data directory must be absolute")
        if arguments.owner_fd is not None:
            owner = OwnerWatch(arguments.owner_fd)
        document = read_startup_pipe(sys.stdin.buffer, protocol_version=2 if owner is not None else 1)
        # Load optional runtime dependencies only after the private pipe validates.
        from devflow.bootstrap import run_desktop
        asyncio.run(run_desktop(arguments.data_dir, document, owner_watch=owner))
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
