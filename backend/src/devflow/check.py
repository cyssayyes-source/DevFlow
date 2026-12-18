"""Run explicit repository suites without silently missing namespace directories."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


SUITES = (
    "unit/application", "runtime", "storage", "integration", "api", "agent", "context", "models",
    "memory", "skills", "telemetry", "integrations/telemetry",
    "checkpoints", "tools", "execution", "workspace", "adapter_contracts", "architecture",
)
CORE_SUITES = ("unit/application", "runtime", "storage", "integration", "api")
# Keep this list deliberately small.  It protects the boundaries that are most
# likely to regress during a refactor without importing the full runtime or
# starting process/model fixtures.
SMOKE_TESTS = (
    "tests/architecture/test_application_layering.py",
    "tests/api/test_pipe.py",
    "tests/api/test_server.py",
    "tests/api/test_router.py",
    "tests/unit/application/test_tool_execution.py",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--suite", action="append", choices=SUITES)
    selection.add_argument("--all", action="store_true", help="Run all backend suites")
    selection.add_argument("--core", action="store_true", help="Run application units, runtime, storage, integration and API")
    selection.add_argument("--quick", action="store_true", help="Run only architecture guards")
    selection.add_argument("--smoke", action="store_true", help="Run architecture and HTTP smoke tests (default)")
    parser.add_argument("--durations", type=int, metavar="N", help="Report the N slowest tests per suite")
    parser.add_argument(
        "--workers", type=int, metavar="N",
        default=2,
        help="Run tests in N isolated pytest workers (default: 2, requires pytest-xdist; use 1 for serial)",
    )
    arguments = parser.parse_args()
    timing = []
    if arguments.durations is not None:
        if arguments.durations < 1:
            parser.error("--durations requires a positive count")
        timing = ["--durations", str(arguments.durations)]
    if arguments.workers is not None and arguments.workers < 1:
        parser.error("--workers requires a positive count")
    parallel = ["-n", str(arguments.workers)] if arguments.workers and arguments.workers > 1 else []
    root = Path.cwd()
    if not (root / "tests").is_dir() or not (root / "contracts").is_dir():
        parser.error("Run this command from the DevFlow repository root")
    if not (arguments.core or arguments.all or arguments.suite or arguments.quick):
        command = [sys.executable, "-m", "pytest", *SMOKE_TESTS, "-q", *parallel, *timing]
        print("Running smoke tests (--core for core regression, --all for all suites)", flush=True)
        return subprocess.run(command, cwd=root, check=False).returncode
    suites = ("architecture",) if arguments.quick else (
        arguments.suite or (SUITES if arguments.all else CORE_SUITES)
    )
    commands = []
    for name in suites:
        directory = root / "tests" / name
        if not directory.is_dir() or not list(directory.glob("test_*.py")):
            parser.error(f"Suite has no tests: {name}")
        commands.append([sys.executable, "-m", "pytest", str(directory), "-q", *parallel, *timing])
    if not commands:
        parser.error("No tests found")
    for command in commands:
        print("Running " + " ".join(command), flush=True)
        result = subprocess.run(command, cwd=root, check=False)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
