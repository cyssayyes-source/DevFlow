"""Run explicit repository suites without silently missing namespace directories."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


SUITES = (
    "runtime", "storage", "integration", "api", "agent", "context", "models",
    "checkpoints", "tools", "execution", "workspace", "adapter_contracts", "architecture",
)
QUICK_SUITES = ("architecture",)
# Keep this list deliberately small.  It protects the boundaries that are most
# likely to regress during a refactor without importing the full runtime or
# starting process/model fixtures.
SMOKE_TESTS = (
    "tests.architecture.test_application_layering",
    "tests.api.test_pipe",
    "tests.api.test_server",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", action="append", choices=SUITES)
    parser.add_argument("--all", action="store_true", help="Include B/C component suites")
    parser.add_argument(
        "--quick", action="store_true",
        help="Run only the fast architecture guard suite",
    )
    parser.add_argument(
        "--smoke", action="store_true",
        help="Run the fast architecture and controlled HTTP smoke tests",
    )
    arguments = parser.parse_args()
    if (arguments.quick or arguments.smoke) and (arguments.suite or arguments.all):
        parser.error("--quick/--smoke cannot be combined with --suite or --all")
    if arguments.quick and arguments.smoke:
        parser.error("--quick cannot be combined with --smoke")
    root = Path.cwd()
    if not (root / "tests").is_dir() or not (root / "contracts").is_dir():
        parser.error("Run this command from the DevFlow repository root")
    if arguments.smoke:
        command = [sys.executable, "-m", "unittest", *SMOKE_TESTS, "-q"]
        print("Running " + " ".join(command), flush=True)
        return subprocess.run(command, cwd=root, check=False).returncode
    suites = QUICK_SUITES if arguments.quick else (
        arguments.suite or (SUITES if arguments.all else ("runtime", "storage", "integration", "api"))
    )
    commands = []
    for name in suites:
        directory = root / "tests" / name
        if not directory.is_dir() or not list(directory.glob("test_*.py")):
            if arguments.suite:
                parser.error(f"Suite has no tests: {name}")
            continue
        commands.append([sys.executable, "-m", "unittest", "discover", "-s", str(directory), "-p", "test_*.py", "-v"])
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
